"""Testy z prawdziwą konwersją plików. Polecenia CUPS są podmienione: nic się nie drukuje."""
import io
import os
import shutil
import subprocess
import time
from types import SimpleNamespace

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter

import converters.images  # noqa: F401 - rejestruje format HEIF w Pillow
from printer import cups
from webprint import create_app

COMPLETED = """brother-1               root              4096   Wed Dec 30 08:18:05 2026
\tStatus: 
\tAlerts: job-completed-successfully
\tqueued for brother
brother-2               root              4096   Wed Dec 30 08:19:05 2026
\tAlerts: job-canceled-by-user
"""


@pytest.fixture
def client():
    return create_app().test_client()


@pytest.fixture
def fake_cups(monkeypatch, tmp_path):
    state = SimpleNamespace(commands=[], fail=False, sheets=None)

    def run(command, timeout=10):
        state.commands.append(command)
        out = ""
        if command[0] == "lp" and not state.fail:
            state.sheets = tmp_path / "printed.pdf"
            shutil.copy(command[-1], state.sheets)
            out = "request id is brother-1 (1 file(s))\n"
        elif "completed" in command:
            out = COMPLETED
        return subprocess.CompletedProcess(command, int(state.fail), out, "tajny szczegół")

    monkeypatch.setattr(cups, "_run", run)
    return state


def make_pdf(*sizes):
    writer = PdfWriter()
    for size in sizes:
        writer.add_blank_page(*size)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def make_image(size, fmt, **options):
    out = io.BytesIO()
    Image.new("RGB", size, "red").save(out, fmt, **options)
    return out.getvalue()


def upload(client, name, data):
    return client.post("/api/files", data={"file": (io.BytesIO(data), name)})


def uploaded_id(client, name, data):
    response = upload(client, name, data)
    assert response.status_code == 200, response.json
    return response.json["file"]["id"]


def test_home_and_old_addresses(client):
    assert client.get("/").status_code == 200
    for path in ("/advanced", "/history", "/queue"):
        assert client.get(path).headers["Location"] == "/"


@pytest.mark.parametrize("name, data, pages", [
    ("a.pdf", make_pdf((595, 842), (842, 595)), 2),
    ("a.jpg", make_image((400, 300), "JPEG"), 1),
    ("A.PNG", make_image((300, 400), "PNG"), 1),
    ("a.heic", make_image((64, 64), "HEIF"), 1),
    ("zażółć.txt", "Zażółć gęślą jaźń".encode("cp1250"), 1),
    ("../../x.rtf", rb"{\rtf1 Test\par}", 1),
])
def test_upload_and_preview(client, name, data, pages):
    body = upload(client, name, data).json
    assert body["ok"], body
    assert body["file"]["pages"] == pages
    assert "/" not in body["file"]["name"]
    preview = client.get(f"/api/files/{body['file']['id']}/preview/{pages}")
    assert preview.status_code == 200
    assert preview.data.startswith(b"\x89PNG")


@pytest.mark.parametrize("name, data", [
    ("a.exe", b"MZ"), ("a.pdf", b"nie pdf"), ("a.jpg", b"nie jpg"), ("a.pdf", b""),
])
def test_bad_upload(client, name, data):
    response = upload(client, name, data)
    assert response.status_code == 422
    assert response.json["msg"]


def test_password_protected_pdf(client):
    writer = PdfWriter()
    writer.add_blank_page(595, 842)
    writer.encrypt("haslo")
    out = io.BytesIO()
    writer.write(out)
    assert "hasłem" in upload(client, "a.pdf", out.getvalue()).json["msg"]


def test_print_options_reach_cups(client, fake_cups):
    doc = uploaded_id(client, "-o evil.pdf", make_pdf(*[(842, 595)] * 5))
    response = client.post("/api/print", json={
        "id": doc, "copies": "2", "color": "gray", "quality": "high", "pages": "1-2, 5",
    })
    assert response.json == {"ok": True, "job": "brother-1", "back": False}
    command = fake_cups.commands[0]
    assert command[command.index("-n") + 1] == "2"
    assert {"ColorModel=Gray", "cupsPrintQuality=High", "media=A4"} <= set(command)
    assert command[-2] == "--"
    pages = PdfReader(fake_cups.sheets).pages
    assert len(pages) == 3
    assert all(page.mediabox.height > page.mediabox.width for page in pages)

    entry = client.get("/api/history").json[0]
    assert (entry["name"], entry["status"], entry["available"]) == ("-o evil.pdf", "done", True)


def test_failed_print_is_reported(client, fake_cups):
    doc = uploaded_id(client, "a.pdf", make_pdf((595, 842)))
    before = client.get("/api/history").json
    fake_cups.fail = True
    response = client.post("/api/print", json={"id": doc})
    assert response.status_code == 502
    assert "tajny" not in response.json["msg"]
    fake_cups.fail = False
    assert client.get("/api/history").json == before


def test_history_error_does_not_fail_print(client, fake_cups, monkeypatch):
    def broken(*_args):
        raise OSError("dysk pełny")

    monkeypatch.setattr("webprint.routes.add_history", broken)
    doc = uploaded_id(client, "a.pdf", make_pdf((595, 842)))
    assert client.post("/api/print", json={"id": doc}).json["ok"]


@pytest.mark.parametrize("bad", [
    {"copies": "0"}, {"copies": "x"}, {"copies": 100}, {"color": "x"}, {"quality": "x"}, {"quality": "draft"},
    {"scale": "5"}, {"scale": "abc"}, {"orientation": "x"},
    {"pages": "2"}, {"pages": "0"}, {"pages": "a"}, {"pages": "1-"},
])
def test_invalid_settings_never_print(client, fake_cups, bad):
    doc = uploaded_id(client, "a.pdf", make_pdf((595, 842)))
    response = client.post("/api/print", json={"id": doc, **bad})
    assert response.status_code >= 400 and response.json["msg"]
    assert not any(command[0] == "lp" for command in fake_cups.commands)


def test_cancel(client, fake_cups):
    assert client.post("/api/jobs/brother-7/cancel").json["ok"]
    assert fake_cups.commands == [["cancel", "brother-7"]]
    fake_cups.fail = True
    assert client.post("/api/jobs/brother-7/cancel").status_code == 502
    fake_cups.commands.clear()
    assert client.post("/api/jobs/-a/cancel").status_code == 502
    assert fake_cups.commands == []


def test_finished_jobs(fake_cups):
    assert cups.finished_jobs() == {"brother-1": "done", "brother-2": "canceled"}


def test_missing_document(client):
    for doc in ("x", "0" * 32, "../etc"):
        assert client.post("/api/print", json={"id": doc}).status_code == 404


def test_landscape_print_matches_preview(client, fake_cups):
    """Lewy górny róg podglądu musi po obróceniu trafić w lewy dolny róg pionowej kartki."""
    image = Image.new("RGB", (400, 200), "white")
    image.paste("red", (0, 0, 100, 50))
    out = io.BytesIO()
    image.save(out, "PNG")
    doc = uploaded_id(client, "a.png", out.getvalue())
    client.post("/api/print", json={"id": doc})
    png = subprocess.run(
        ["pdftoppm", "-png", "-r", "50", str(fake_cups.sheets)], capture_output=True, check=True
    ).stdout
    preview = Image.open(io.BytesIO(client.get(f"/api/files/{doc}/preview/1").data)).convert("RGB")
    printed = Image.open(io.BytesIO(png)).convert("RGB").rotate(-90, expand=True)

    def corner(picture):
        w, h = picture.size
        return picture.getpixel((w // 10, h // 4)), picture.getpixel((w * 9 // 10, h // 4))

    for picture in (preview, printed):
        left, right = corner(picture)
        assert left[0] > 200 and left[1] < 60
        assert min(right) > 240


def test_status_names_lowest_ink(client, monkeypatch):
    ipp = """        printer-state (enum) = idle
        printer-state-reasons (keyword) = marker-supply-low-warning
        marker-colors (1setOf nameWithoutLanguage) = #FF00FF,#FFFF00
        marker-levels (1setOf integer) = 21,4
        marker-names (1setOf nameWithoutLanguage) = M,Y
"""

    def run(command, timeout=10):
        out = {"ipptool": ipp}.get(command[0], "device for brother: ipp://192.0.2.1/ipp/print\n")
        return subprocess.CompletedProcess(command, 0, out, "")

    monkeypatch.setattr(cups, "_run", run)
    monkeypatch.setitem(cups._device, "data", None)
    printer = client.get("/api/status").json["printer"]
    assert (printer["level"], printer["message"]) == ("warning", "Kończy się tusz: żółty")
    assert [ink["level"] for ink in printer["supplies"]] == [21, 4]


@pytest.fixture
def fake_scanner(monkeypatch):
    from scanner import sane

    state = SimpleNamespace(error="", commands=[])

    def run(command, **_options):
        state.commands.append(command)
        if not state.error:
            size = (2480, 3508) if "300" in command else (827, 1169)
            Image.new("RGB", size, "white").save(command[-1], "TIFF")
        return subprocess.CompletedProcess(command, int(bool(state.error)), "", state.error)

    monkeypatch.setattr(sane, "subprocess", SimpleNamespace(run=run, TimeoutExpired=subprocess.TimeoutExpired))
    return state


def scan(client, **data):
    response = client.post("/api/scans", json=data)
    assert response.status_code == 202, response.json
    for _ in range(100):
        job = client.get(f"/api/scans/{response.json['id']}").json
        if job["state"] != "scanning":
            return job
        time.sleep(0.05)
    raise AssertionError("skan się nie skończył")


def test_scan_pages_and_download(client, fake_scanner):
    first = scan(client)["file"]
    assert (first["pages"], first["scan"]) == (1, True)
    second = scan(client, append=first["id"], mode="gray", dpi=100)["file"]
    assert (second["id"], second["pages"]) == (first["id"], 2)
    response = client.get(f"/api/files/{first['id']}/pdf")
    assert "attachment" in response.headers["Content-Disposition"]
    pages = PdfReader(io.BytesIO(response.data)).pages
    assert len(pages) == 2
    assert all(abs(float(page.mediabox.width) - 595) < 2 for page in pages)


def test_scan_errors(client, fake_scanner):
    good = scan(client)["file"]
    fake_scanner.error = "scanimage: Device busy tajny szczegół"
    job = scan(client, append=good["id"])
    assert job["state"] == "failed" and "zajęta" in job["msg"] and "tajny" not in job["msg"]
    assert client.get(f"/api/files/{good['id']}").json["file"]["pages"] == 1
    fake_scanner.commands.clear()
    assert client.post("/api/scans", json={"dpi": 9999}).status_code == 409
    assert client.post("/api/scans", json={"mode": "x"}).status_code == 409
    uploaded = uploaded_id(client, "a.pdf", make_pdf((595, 842)))
    assert client.post("/api/scans", json={"append": uploaded}).status_code == 404
    assert fake_scanner.commands == []


def test_scans_are_kept_until_deleted(client, fake_scanner):
    from storage import uploads

    kept = scan(client)["file"]
    printed = uploaded_id(client, "a.pdf", make_pdf((595, 842)))
    for doc in (kept["id"], printed):
        os.utime(uploads.FILES_DIR / doc, (0, 0))
    uploads.remove_expired()
    assert client.get(f"/api/files/{printed}").status_code == 404
    assert kept["id"] in [d["id"] for d in client.get("/api/scans").json]
    assert client.delete(f"/api/files/{kept['id']}").json["ok"]
    assert kept["id"] not in [d["id"] for d in client.get("/api/scans").json]
    assert client.get(f"/api/files/{kept['id']}/pdf").status_code == 404


def test_scans_from_the_same_minute_have_different_names(client, fake_scanner, monkeypatch):
    from datetime import datetime

    class Clock:
        now = staticmethod(lambda: datetime(2031, 5, 6, 7, 8))

    monkeypatch.setattr("scanner.sane.datetime", Clock)
    names = [scan(client)["file"]["name"] for _ in range(3)]
    base = "Skan 2031-05-06 07.08"
    assert names == [f"{base}.pdf", f"{base} (2).pdf", f"{base} (3).pdf"]


def test_rename_scan(client, fake_scanner):
    doc = scan(client)["file"]["id"]
    renamed = client.patch(f"/api/files/{doc}", json={"name": " Umowa a/b\\c\n2026 "}).json["file"]
    assert renamed["name"] == "Umowa a-b-c 2026.pdf"
    for bad in ("", "  ", "x" * 121, 5):
        assert client.patch(f"/api/files/{doc}", json={"name": bad}).status_code == 400
    assert client.get("/api/scans").json[0]["name"] == renamed["name"]


def test_document_is_protected_while_scanning(client, fake_scanner, monkeypatch):
    from scanner import sane

    doc = scan(client)["file"]["id"]
    monkeypatch.setitem(sane._job, "state", "scanning")
    monkeypatch.setitem(sane._job, "target", doc)
    assert client.delete(f"/api/files/{doc}").status_code == 409
    assert client.get(f"/api/files/{doc}").status_code == 200


def test_arrange_scan_pages(client, fake_scanner):
    from storage import load_document

    doc_id = scan(client)["file"]["id"]
    doc = load_document(doc_id)
    writer = PdfWriter()
    for width in (100, 200, 300):  # szerokość rozróżnia strony
        writer.add_blank_page(width, 400)
    writer.write(doc.pdf)
    doc.pages = 3
    doc.save()
    url = f"/api/files/{doc_id}/pages"

    def widths():
        return [int(page.mediabox.width) for page in PdfReader(doc.pdf).pages]

    before = client.get(f"/api/files/{doc_id}/preview/1?thumb=1").data
    saved = client.put(url, json={"order": [3, 1, 2], "total": 3}).json["file"]
    assert (saved["pages"], saved["version"], widths()) == (3, 1, [300, 100, 200])
    assert client.get(f"/api/files/{doc_id}/preview/1?thumb=1").data.startswith(b"\x89PNG") and before
    for bad in ([], [1, 1], [0, 1], [4], ["1"], [True], None, "12"):
        assert client.put(url, json={"order": bad, "total": 3}).status_code == 409
    assert client.put(url, json={"order": [1], "total": 2}).status_code == 409
    assert widths() == [300, 100, 200]
    assert client.put(url, json={"order": [2, 1], "total": 3}).json["file"]["pages"] == 2
    assert widths() == [100, 300]
    more = scan(client, append=doc_id)["file"]
    assert (more["pages"], more["version"]) == (3, 2)
    uploaded = uploaded_id(client, "a.pdf", make_pdf((595, 842), (595, 842)))
    assert client.put(f"/api/files/{uploaded}/pages", json={"order": [2, 1], "total": 2}).status_code == 404


def quarters(size=(400, 200)):
    """Obraz z innym kolorem w każdej ćwiartce: czerwony, zielony / niebieski, żółty."""
    image = Image.new("RGB", size)
    w, h = size[0] // 2, size[1] // 2
    for x, y, color in ((0, 0, "red"), (w, 0, "lime"), (0, h, "blue"), (w, h, "yellow")):
        image.paste(color, (x, y, x + w, y + h))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def colors(png, *points):
    """Nazwy kolorów w punktach podanych jako ułamki obrazu."""
    names = {(1, 0, 0): "red", (0, 1, 0): "lime", (0, 0, 1): "blue", (1, 1, 0): "yellow", (1, 1, 1): "white"}
    image = Image.open(io.BytesIO(png)).convert("RGB")
    picked = [image.getpixel((int(x * image.width), int(y * image.height))) for x, y in points]
    return [names.get(tuple(round(c / 255) for c in p), p) for p in picked]


def rasterize(pdf):
    return subprocess.run(["pdftoppm", "-png", "-singlefile", "-r", "50", str(pdf)], capture_output=True, check=True).stdout


def test_rotate_and_crop(client, fake_cups, tmp_path):
    doc = uploaded_id(client, "a.png", quarters())
    url = f"/api/files/{doc}"
    corners = [(0.1, 0.1), (0.9, 0.1), (0.1, 0.9), (0.9, 0.9)]
    saved = client.put(f"{url}/edits", json={"edits": {"1": {"rotate": 90}}, "version": 0}).json["file"]
    assert (saved["version"], saved["edits"]) == (1, {"1": {"rotate": 90, "crop": None}})

    def download():
        target = tmp_path / "d.pdf"
        target.write_bytes(client.get(f"{url}/pdf").data)
        return rasterize(target)

    turned = ["blue", "red", "yellow", "lime"]
    assert colors(download(), *corners) == turned
    # Obrócona strona jest pionowa, więc auto daje pionową kartkę, tak samo na papierze.
    client.post("/api/print", json={"ids": [doc]})
    for png in (client.get(f"{url}/preview/1").data, rasterize(fake_cups.sheets)):
        image = Image.open(io.BytesIO(png))
        assert image.height > image.width
        assert colors(png, (0.25, 0.1), (0.75, 0.1), (0.25, 0.9), (0.75, 0.9)) == turned
    # Kadr liczy się od nieobróconej strony: prawa połowa to zielony nad żółtym.
    crop = {"1": {"rotate": 90, "crop": [0.5, 0, 1, 1]}}
    assert client.put(f"{url}/edits", json={"edits": crop, "version": 1}).status_code == 200
    assert colors(download(), *corners) == ["yellow", "lime", "yellow", "lime"]
    client.post("/api/print", json={"ids": [doc]})
    assert colors(rasterize(fake_cups.sheets), (0.5, 0.05), (0.25, 0.5), (0.75, 0.5)) == ["white", "yellow", "lime"]
    # Oryginał zostaje, więc wszystko da się cofnąć.
    assert colors(client.get(f"{url}/original/1").data, *corners) == ["red", "lime", "blue", "yellow"]
    assert client.put(f"{url}/edits", json={"edits": {}, "version": 2}).json["file"]["edits"] == {}
    assert colors(download(), *corners) == ["red", "lime", "blue", "yellow"]


@pytest.mark.parametrize("edits", [
    None, [], {"0": {}}, {"2": {}}, {"x": {}}, {"1": 5}, {"1": {"rotate": 45}}, {"1": {"rotate": True}},
    {"1": {"crop": [0, 0, 1]}}, {"1": {"crop": [0.5, 0, 0.5, 1]}}, {"1": {"crop": [-1, 0, 1, 1]}},
    {"1": {"crop": [0, 0, 1, "1"]}}, {"1": {"crop": [0, 0, float("nan"), 1]}},
])
def test_bad_edits(client, edits):
    doc = uploaded_id(client, "a.pdf", make_pdf((595, 842)))
    assert client.put(f"/api/files/{doc}/edits", json={"edits": edits, "version": 0}).status_code == 422
    assert client.put(f"/api/files/{doc}/edits", json={"edits": {}, "version": 7}).status_code == 409
    assert client.get(f"/api/files/{doc}").json["file"]["version"] == 0


def test_edits_follow_reordered_pages(client, fake_scanner):
    doc = scan(client)["file"]["id"]
    scan(client, append=doc)
    scan(client, append=doc)
    client.put(f"/api/files/{doc}/edits", json={"edits": {"1": {"rotate": 90}, "3": {"rotate": 180}}, "version": 0})
    saved = client.put(f"/api/files/{doc}/pages", json={"order": [3, 2], "total": 3}).json["file"]
    assert saved["edits"] == {"1": {"rotate": 180, "crop": None}}
    assert scan(client, append=doc)["file"]["edits"] == saved["edits"]


@pytest.mark.parametrize("per_sheet, size, places", [
    # (szerokość i wysokość strony, środki kolejnych stron na kartce)
    (2, (400, 600), [(0.25, 0.5), (0.75, 0.5)]),
    (2, (600, 400), [(0.5, 0.25), (0.5, 0.75)]),
    (4, (400, 600), [(0.25, 0.25), (0.75, 0.25), (0.25, 0.75), (0.75, 0.75)]),
])
def test_pages_share_a_sheet(client, fake_cups, per_sheet, size, places):
    names = ["red", "lime", "blue", "yellow", "red"][:per_sheet + 1]
    docs = []
    for color in names:
        out = io.BytesIO()
        Image.new("RGB", size, color).save(out, "PNG")
        docs.append(uploaded_id(client, f"{color}.png", out.getvalue()))
    items = ",".join(f"{doc}:1" for doc in docs[:per_sheet])
    preview = client.get(f"/api/sheet?per_sheet={per_sheet}&items={items}").data
    assert colors(preview, *places) == names[:per_sheet]
    assert client.post("/api/print", json={"ids": docs, "per_sheet": per_sheet}).json["ok"]
    assert len(PdfReader(fake_cups.sheets).pages) == 2
    printed = Image.open(io.BytesIO(rasterize(fake_cups.sheets)))
    assert printed.height > printed.width
    shown = Image.open(io.BytesIO(preview))
    if shown.width > shown.height:
        printed = printed.rotate(-90, expand=True)
    out = io.BytesIO()
    printed.save(out, "PNG")
    assert colors(out.getvalue(), *places) == names[:per_sheet]
    entry = client.get("/api/history").json[0]
    assert entry["file_ids"] == docs and entry["available"]


def test_shared_sheet_limits(client, fake_cups):
    doc = uploaded_id(client, "a.pdf", make_pdf(*[(595, 842)] * 5))
    assert client.post("/api/print", json={"ids": [doc], "per_sheet": "2", "pages": "1-3"}).json["ok"]
    assert len(PdfReader(fake_cups.sheets).pages) == 2
    fake_cups.commands.clear()
    for bad in ({"per_sheet": 5}, {"per_sheet": 3}, {"ids": []}, {"ids": "x"}, {"ids": [doc, "0" * 32]}, {"ids": [doc, doc], "pages": "1"}):
        assert client.post("/api/print", json={"ids": [doc], **bad}).status_code >= 400
    assert not any(command[0] == "lp" for command in fake_cups.commands)
    for query in ("", f"items={doc}:6", f"items={doc}:1,{doc}:2", f"items={doc}:x&per_sheet=2"):
        assert client.get(f"/api/sheet?{query}").status_code in (400, 404)


def test_history_from_older_version(client, fake_cups):
    import json

    from storage import history

    doc = uploaded_id(client, "a.pdf", make_pdf((595, 842)))
    history.HISTORY_FILE.write_text(json.dumps([{"time": "2026-12-30T08:00:00+00:00", "name": "a", "file_id": doc, "job": "brother-1"}]))
    entry = client.get("/api/history").json[0]
    assert (entry["file_ids"], entry["available"]) == ([doc], True)


def numbered_pdf(*sizes):
    """Każda strona ma w lewym górnym rogu kwadrat w innym odcieniu czerwieni: 40, 80, 120…"""
    pages = []
    for number, size in enumerate(sizes, 1):
        image = Image.new("RGB", size, "white")
        image.paste((40 * number, 0, 0), (0, 0, size[0] // 4, size[1] // 4))
        pages.append(image)
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=72, quality=95)
    return out.getvalue()


def marks(pdf):
    """[(numer strony, róg kartki)] dla kolejnych stron; None to pusta."""
    found = []
    for index in range(len(PdfReader(pdf).pages)):
        png = subprocess.run(
            ["pdftoppm", "-png", "-r", "40", "-f", str(index + 1), "-l", str(index + 1), str(pdf)],
            capture_output=True, check=True,
        ).stdout
        image = Image.open(io.BytesIO(png)).convert("RGB")
        w, h = image.size
        spots = {"tl": (0.12, 0.1), "tr": (0.88, 0.1), "bl": (0.12, 0.9), "br": (0.88, 0.9)}
        hit = None
        for corner, (x, y) in spots.items():
            red, green, _ = image.getpixel((int(x * w), int(y * h)))
            if green < 60:
                hit = (round(red / 40), corner)
        found.append(hit)
    return found


UP, WIDE = (420, 594), (594, 420)


@pytest.mark.parametrize("files, extra, fronts, backs", [
    # Tyły idą od ostatniej kartki i do góry nogami, brakujący tył jest pusty.
    ([[UP] * 3], {}, [(1, "tl"), (3, "tl")], [None, (2, "br")]),
    ([[UP] * 4], {"copies": 2}, [(1, "tl"), (3, "tl")] * 2, [(4, "br"), (2, "br")] * 2),
    ([[UP] * 4], {"pages": "2-3"}, [(2, "tl")], [(3, "br")]),
    # Pozioma treść jest obrócona; po odwróceniu jak w książce ma górę po przeciwnej stronie kartki.
    ([[WIDE] * 2], {}, [(1, "bl")], [(2, "bl")]),
    # Dwa pojedyncze pliki to przód i tył jednej kartki, a dłuższy dokument zaczyna nową.
    ([[UP], [UP]], {}, [(1, "tl")], [(1, "br")]),
    ([[UP], [UP] * 2], {}, [(1, "tl"), (1, "tl")], [(2, "br"), None]),
])
def test_duplex(client, fake_cups, files, extra, fronts, backs):
    ids = [uploaded_id(client, "a.pdf", numbered_pdf(*sizes)) for sizes in files]
    sent = client.post("/api/print", json={"ids": ids, "duplex": True, "color": "gray", **extra}).json
    assert sent["back"] is True
    assert marks(fake_cups.sheets) == fronts
    assert client.get("/api/history").json[0]["back"] == "ready"
    assert client.post("/api/jobs/brother-1/back").json["ok"]
    assert marks(fake_cups.sheets) == backs
    command = [c for c in fake_cups.commands if c[0] == "lp"][-1]
    assert "ColorModel=Gray" in command and command[command.index("-n") + 1] == "1"


def test_duplex_back_is_sent_once_and_in_time(client, fake_cups, monkeypatch):
    doc = uploaded_id(client, "a.pdf", make_pdf((595, 842), (595, 842)))
    assert client.post("/api/print", json={"ids": [doc], "duplex": True}).json["back"]
    prints = lambda: sum(command[0] == "lp" for command in fake_cups.commands)
    with monkeypatch.context() as patch:
        patch.setattr("printer.finished_jobs", dict)
        patch.setattr("printer.queued_jobs", lambda: [{"id": "brother-1"}])
        assert client.get("/api/history").json[0]["back"] == "waiting"
        assert client.post("/api/jobs/brother-1/back").status_code == 409
    fake_cups.fail = True
    assert client.post("/api/jobs/brother-1/back").status_code == 502
    fake_cups.fail = False
    before = prints()
    assert client.post("/api/jobs/brother-1/back").status_code == 200
    assert client.post("/api/jobs/brother-1/back").status_code == 409
    assert prints() == before + 1
    assert client.get("/api/history").json[0]["back"] == "sent"
    single = uploaded_id(client, "b.pdf", make_pdf((595, 842)))
    assert client.post("/api/print", json={"ids": [single], "duplex": True}).json["back"] is False
    long = uploaded_id(client, "c.pdf", make_pdf(*[(595, 842)] * 4))
    assert client.post("/api/print", json={"ids": [long], "duplex": True, "copies": 51}).status_code == 422
