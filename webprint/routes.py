import logging

from flask import jsonify, redirect, render_template, request, send_file, url_for
from werkzeug.exceptions import HTTPException

from converters import ConversionError, LayoutError, parse_layout, prepare_upload, render_preview
from printer import PrintError, cancel_job, get_status, parse_options, print_document
from scanner import ScanError, arrange_pages, is_scanning, scan_state, start_scan
from storage import (
    add_history,
    discard_document,
    history_with_status,
    list_scans,
    load_document,
)

from .config import MAX_UPLOAD_MB

log = logging.getLogger(__name__)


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
        path = render_preview(doc, page, parse_layout(request.args), thumb="thumb" in request.args)
        return send_file(path, mimetype="image/png", max_age=3600)

    @app.route("/api/files/<doc_id>/pdf")
    def api_download(doc_id):
        doc = load_document(doc_id)
        if doc is None:
            return fail("Tego pliku nie ma już na serwerze.", 404)
        name = doc.name.rsplit(".", 1)[0] + ".pdf"
        return send_file(doc.pdf, as_attachment=True, download_name=name, max_age=0)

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
        doc = load_document(str(data.get("id", "")))
        if doc is None:
            return fail("Tego pliku nie ma już na serwerze. Dodaj go ponownie.", 404)

        job = print_document(doc, parse_layout(data), parse_options(data))
        # Zadanie jest już w kolejce: błąd zapisu historii nie może udawać błędu druku.
        try:
            add_history(doc, job)
        except OSError:
            log.exception("Nie udało się zapisać historii dla %s", job)
        return jsonify({"ok": True, "job": job})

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
