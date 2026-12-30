import logging
import re

from flask import jsonify, redirect, render_template, request, send_file, url_for
from werkzeug.exceptions import HTTPException

from converters import (
    ConversionError,
    LayoutError,
    build_download,
    parse_layout,
    prepare_upload,
    render_original,
    render_sheet,
)
from printer import (
    PrintError,
    cancel_job,
    get_status,
    parse_options,
    print_document,
    print_duplex,
    send_pdf,
)
from scanner import ScanError, arrange_pages, edit_pages, is_scanning, scan_state, start_scan
from storage import (
    add_history,
    discard_document,
    history_with_status,
    list_scans,
    load_document,
    print_back,
)

from .config import MAX_UPLOAD_MB

log = logging.getLogger(__name__)
MAX_FILES = 50


def fail(message, status=400):
    return jsonify({"ok": False, "msg": message}), status


def register_routes(app):
    @app.route("/")
    def home():
        return render_template("index.html", max_mb=MAX_UPLOAD_MB)

    # Adresy starego interfejsu (zakładki w przeglądarkach).
    @app.route("/advanced")
    @app.route("/history")
    @app.route("/queue")
    def old_pages():
        return redirect(url_for("home"))

    @app.route("/api/files", methods=["POST"])
    def api_upload():
        upload = request.files.get("file")
        if upload is None or not upload.filename:
            return fail("Nie wybrano pliku.")
        return jsonify({"ok": True, "file": prepare_upload(upload)})

    @app.route("/api/files/<doc_id>")
    def api_file(doc_id):
        doc = load_document(doc_id)
        if doc is None:
            return fail("Tego pliku nie ma już na serwerze. Dodaj go ponownie.", 404)
        return jsonify({"ok": True, "file": doc.public()})

    @app.route("/api/files/<doc_id>/preview/<int:page>")
    def api_preview(doc_id, page):
        doc = load_document(doc_id)
        if doc is None or not 1 <= page <= doc.pages:
            return fail("Nie ma takiej strony.", 404)
        path = render_sheet([(doc, page)], parse_layout(request.args), thumb="thumb" in request.args)
        return send_file(path, mimetype="image/png", max_age=3600)

    @app.route("/api/files/<doc_id>/original/<int:page>")
    def api_original(doc_id, page):
        doc = load_document(doc_id)
        if doc is None or not 1 <= page <= doc.pages:
            return fail("Nie ma takiej strony.", 404)
        return send_file(render_original(doc, page), mimetype="image/jpeg", max_age=3600)

    @app.route("/api/sheet")
    def api_sheet():
        """Podgląd kartki z kilkoma stronami: items=<id>:<strona>,<id>:<strona>…"""
        layout = parse_layout(request.args)
        items = []
        for item in request.args.get("items", "").split(","):
            doc_id, _, page = item.partition(":")
            doc = load_document(doc_id)
            if doc is None or not re.fullmatch(r"[0-9]{1,6}", page) or not 1 <= int(page) <= doc.pages:
                return fail("Nie ma takiej strony.", 404)
            items.append((doc, int(page)))
            if len(items) > layout.per_sheet:
                return fail("Za dużo stron na jednej kartce.")
        return send_file(render_sheet(items, layout), mimetype="image/png", max_age=3600)

    @app.route("/api/files/<doc_id>/pdf")
    def api_download(doc_id):
        doc = load_document(doc_id)
        if doc is None:
            return fail("Tego pliku nie ma już na serwerze.", 404)
        name = doc.name.rsplit(".", 1)[0] + ".pdf"
        file = build_download(doc) if doc.edits else doc.pdf
        return send_file(file, mimetype="application/pdf", as_attachment=True, download_name=name, max_age=0)

    @app.route("/api/files/<doc_id>", methods=["PATCH", "DELETE"])
    def api_change_file(doc_id):
        doc = load_document(doc_id)
        if doc is None:
            return fail("Tego pliku nie ma już na serwerze.", 404)
        if is_scanning(doc):
            return fail("Poczekaj, aż skończy się skanowanie tego dokumentu.", 409)
        if request.method == "DELETE":
            discard_document(doc)
            return jsonify({"ok": True})
        data = request.get_json()
        name = data.get("name") if isinstance(data, dict) else None
        name = " ".join(name.replace("/", "-").replace("\\", "-").split()) if isinstance(name, str) else ""
        if not name or len(name) > 120:
            return fail("Nazwa musi mieć od 1 do 120 znaków.")
        doc.name = name if name.lower().endswith(".pdf") else f"{name}.pdf"
        doc.save()
        return jsonify({"ok": True, "file": doc.public()})

    @app.route("/api/files/<doc_id>/pages", methods=["PUT"])
    def api_arrange(doc_id):
        doc = load_document(doc_id)
        if doc is None or not doc.scan:
            return fail("Tego skanu nie ma już na serwerze.", 404)
        data = request.get_json()
        if not isinstance(data, dict):
            return fail("Nieprawidłowe żądanie.")
        file = arrange_pages(doc.id, data.get("order"), data.get("total"))
        return jsonify({"ok": True, "file": file})

    @app.route("/api/files/<doc_id>/edits", methods=["PUT"])
    def api_edit(doc_id):
        data = request.get_json()
        if not isinstance(data, dict):
            return fail("Nieprawidłowe żądanie.")
        return jsonify({"ok": True, "file": edit_pages(doc_id, data.get("edits"), data.get("version"))})

    @app.route("/api/scans")
    def api_scans():
        return jsonify([doc.public() for doc in list_scans()])

    @app.route("/api/scans", methods=["POST"])
    def api_scan():
        data = request.get_json()
        if not isinstance(data, dict):
            return fail("Nieprawidłowe żądanie.")
        doc = None
        if data.get("append"):
            doc = load_document(str(data["append"]))
            if doc is None or not doc.scan:
                return fail("Tego skanu nie ma już na serwerze. Zacznij nowy.", 404)
        return jsonify({"ok": True, "id": start_scan(data, doc)}), 202

    @app.route("/api/scans/<job_id>")
    def api_scan_state(job_id):
        state = scan_state(job_id)
        if state is None:
            return fail("Nie ma takiego skanu.", 404)
        return jsonify({"ok": True, **state})

    @app.route("/api/print", methods=["POST"])
    def api_print():
        data = request.get_json()
        if not isinstance(data, dict):
            return fail("Nieprawidłowe żądanie.")
        ids = data.get("ids", [data.get("id")])
        if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_FILES:
            return fail(f"Można wydrukować naraz od 1 do {MAX_FILES} plików.")
        docs = [load_document(str(doc_id)) for doc_id in ids]
        if None in docs:
            return fail("Pliku nie ma już na serwerze. Dodaj go ponownie.", 404)
        name = docs[0].name if len(docs) == 1 else f"{docs[0].name} (razem plików: {len(docs)})"

        layout, options, back = parse_layout(data), parse_options(data), None
        if data.get("duplex") is True:
            job, path = print_duplex(docs, name, layout, options)
            if path:
                back = {"file": f"{docs[0].id}/{path.name}", "color": options.color, "quality": options.quality}
        else:
            job = print_document(docs, name, layout, options)
        # Zadanie jest już w kolejce: błąd zapisu historii nie może udawać błędu druku.
        try:
            add_history(docs, name, job, back)
        except OSError:
            log.exception("Nie udało się zapisać historii dla %s", job)
        return jsonify({"ok": True, "job": job, "back": back is not None})

    @app.route("/api/jobs/<job>/back", methods=["POST"])
    def api_print_back(job):
        """Drugie strony kartek, po przełożeniu papieru."""

        def send(entry, path):
            return send_pdf(path, entry["name"], parse_options(entry["back"]), keep=True)

        back_job = print_back(job, send)
        if back_job is None:
            return fail("Drugiej strony nie można teraz wydrukować. Mogła już pójść do drukarki.", 409)
        return jsonify({"ok": True, "job": back_job})

    @app.route("/api/status")
    def api_status():
        return jsonify(get_status())

    @app.route("/api/history")
    def api_history():
        return jsonify(history_with_status())

    @app.route("/api/jobs/<job>/cancel", methods=["POST"])
    def api_cancel(job):
        cancel_job(job)
        return jsonify({"ok": True})

    @app.errorhandler(ConversionError)
    @app.errorhandler(LayoutError)
    def bad_input(error):
        return fail(str(error), 422)

    @app.errorhandler(PrintError)
    def print_failed(error):
        return fail(str(error), 502)

    @app.errorhandler(ScanError)
    def scan_failed(error):
        return fail(str(error), 409)

    @app.errorhandler(413)
    def too_large(_error):
        return fail(f"Plik jest za duży (limit {MAX_UPLOAD_MB} MB).", 413)

    @app.errorhandler(Exception)
    def unexpected(error):
        if isinstance(error, HTTPException):
            return fail(error.description, error.code)
        log.exception("Nieobsłużony błąd")
        return fail("Coś poszło nie tak po stronie serwera. Szczegóły są w logach.", 500)
