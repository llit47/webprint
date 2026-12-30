"""Skanowanie przez SANE. Działa w tle, bo pośrednicy (np. Cloudflare) zrywają długie żądania."""
import logging
import shutil
import subprocess
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime

from PIL import Image
from pypdf import PdfReader, PdfWriter

from converters import parse_edits
from storage import create_document, discard_document, list_scans, load_document
from webprint.config import SCANNER_DEVICE

log = logging.getLogger(__name__)

MODES = {"color": "Color", "gray": "Gray"}
RESOLUTIONS = (100, 200, 300)
MAX_PAGES = 100
MIN_FREE_BYTES = 300 * 1024 * 1024
TIMEOUT = 180

_lock = threading.Lock()
_job = {"id": None, "state": "idle"}  # jest jeden skaner, więc wystarczy ostatnie zadanie


class ScanError(Exception):
    """Skanowanie się nie powiodło; treść trafia do użytkownika."""


def scan_state(job_id):
    with _lock:
        return dict(_job) if _job["id"] == job_id else None


def is_scanning(doc):
    """Czy do tego dokumentu właśnie dochodzi strona."""
    with _lock:
        return _job["state"] == "scanning" and _job.get("target") == doc.id


def start_scan(data, doc=None):
    """Uruchamia skan. Z podanym dokumentem dokłada do niego kolejną stronę."""
    mode, dpi = data.get("mode") or "color", data.get("dpi") or 300
    if mode not in MODES or dpi not in RESOLUTIONS:
        raise ScanError("Nieznane ustawienie skanera.")
    if doc and doc.pages >= MAX_PAGES:
        raise ScanError(f"Skan może mieć najwyżej {MAX_PAGES} stron.")
    with _lock:
        if _job["state"] == "scanning":
            raise ScanError("Skaner jest zajęty. Poczekaj na koniec poprzedniego skanu.")
        job_id = uuid.uuid4().hex
        _job.clear()
        _job.update(id=job_id, state="scanning", target=doc.id if doc else None)
    threading.Thread(target=_work, args=(mode, dpi, doc), daemon=True).start()
    return job_id


@contextmanager
def changing(doc_id):
    """Daje dokument do zmiany stron. W tym czasie nic innego go nie zmienia ani nie doskanowuje."""
    with _lock:
        if _job["state"] == "scanning" and _job.get("target") == doc_id:
            raise ScanError("Poczekaj, aż skończy się skanowanie tego dokumentu.")
        doc = load_document(doc_id)
        if doc is None:
            raise ScanError("Tego pliku nie ma już na serwerze.")
        yield doc


def edit_pages(doc_id, edits, version):
    """Zapisuje obrót i kadr stron. Zastępuje poprzednie ustawienia całego dokumentu."""
    with changing(doc_id) as doc:
        if doc.version != version:
            raise ScanError("Ten plik zmienił się w międzyczasie. Otwórz go ponownie.")
        doc.edits = parse_edits(edits, doc.pages)
        doc.version += 1
        doc.save()
        doc.drop_previews()
        return doc.public()


def arrange_pages(doc_id, order, total):
    """Układa strony skanu według listy starych numerów. Pominięte strony są usuwane."""
    with changing(doc_id) as doc:
        if doc.pages != total:
            raise ScanError("Ten skan zmienił się w międzyczasie. Otwórz go ponownie.")
        valid = isinstance(order, list) and order and all(type(n) is int for n in order)
        if not valid or len(set(order)) != len(order) or not set(order) <= set(range(1, total + 1)):
            raise ScanError("Nieprawidłowa kolejność stron.")
        source = PdfReader(doc.pdf).pages
        writer = PdfWriter()
        for number in order:
            writer.add_page(source[number - 1])
        merged = doc.dir / "merged.pdf"
        writer.write(merged)
        merged.replace(doc.pdf)
        doc.pages = len(order)
        doc.edits = {str(new): doc.edits[str(old)] for new, old in enumerate(order, 1) if str(old) in doc.edits}
        doc.version += 1
        doc.save()
        doc.drop_previews()
        return doc.public()


def _work(mode, dpi, doc):
    try:
        result = {"state": "done", "file": _scan_page(mode, dpi, doc)}
    except ScanError as error:
        result = {"state": "failed", "msg": str(error)}
    except Exception:
        log.exception("Błąd skanowania")
        result = {"state": "failed", "msg": "Skanowanie się nie powiodło. Szczegóły są w logach."}
    with _lock:
        _job.update(result)


def _acquire(mode, dpi, target):
    command = [
        "scanimage", "-d", SCANNER_DEVICE, "--format=tiff",
        "--mode", MODES[mode], "--resolution", str(dpi),
        "-l", "0", "-t", "0", "-x", "210", "-y", "297",
        "-o", str(target),
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=TIMEOUT)
    except FileNotFoundError as error:
        raise ScanError("Na serwerze nie ma programu do skanowania.") from error
    except subprocess.TimeoutExpired as error:
        raise ScanError("Skaner nie skończył na czas. Spróbuj ponownie.") from error
    if result.returncode != 0 or not target.exists() or target.stat().st_size == 0:
        log.error("scanimage: %s", result.stderr.strip())
        if "busy" in result.stderr.lower():
            raise ScanError("Drukarka jest zajęta. Spróbuj za chwilę.")
        raise ScanError("Skaner nie odpowiada. Sprawdź, czy drukarka jest włączona.")


def _free_name(base):
    """Dwa skany z tej samej minuty dostają różne nazwy: „Skan … (2).pdf”."""
    taken = {doc.name for doc in list_scans()}
    name, number = f"{base}.pdf", 2
    while name in taken:
        name, number = f"{base} ({number}).pdf", number + 1
    return name


def _scan_page(mode, dpi, doc):
    created = doc is None
    if created:
        doc = create_document("")
        doc.name = _free_name(datetime.now().strftime("Skan %Y-%m-%d %H.%M"))
        doc.scan = True
    else:
        doc = load_document(doc.id)  # strony mogły zmienić się tuż przed startem
        if doc is None:
            raise ScanError("Tego skanu nie ma już na serwerze.")
    raw, page, merged = (doc.dir / name for name in ("scan.tiff", "page.pdf", "merged.pdf"))
    try:
        if shutil.disk_usage(doc.dir).free < MIN_FREE_BYTES:
            raise ScanError("Na serwerze kończy się miejsce. Usuń niepotrzebne skany.")
        _acquire(mode, dpi, raw)
        with Image.open(raw) as image:
            image.save(page, "PDF", resolution=dpi, quality=85)
        writer = PdfWriter()
        if not created:
            writer.append(doc.pdf)
        writer.append(page)
        writer.write(merged)
        merged.replace(doc.pdf)
        doc.pages = len(writer.pages)
        doc.save()
    except Exception:
        if created:
            discard_document(doc)
        raise
    finally:
        for path in (raw, page, merged):
            path.unlink(missing_ok=True)
    return doc.public()
