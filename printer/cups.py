import logging
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path

from webprint.config import PRINTER_NAME

log = logging.getLogger(__name__)

IPP_TEST = Path(__file__).with_name("printer-status.test")
# Bez „Draft”: drukarka przez AirPrint zgłasza tylko jakość normalną i wysoką.
QUALITY = {"normal": "Normal", "high": "High"}
COLOR = {"color": "RGB", "gray": "Gray"}
MAX_COPIES = 99
STATUS_TTL = 15

# Kolejność = ważność: pierwszy pasujący powód jest pokazywany użytkownikowi.
REASONS = [
    ("media-jam", "error", "Zaciął się papier"),
    ("cover-open", "error", "Otwarta pokrywa"),
    ("door-open", "error", "Otwarta pokrywa"),
    ("media-empty", "error", "Brak papieru"),
    ("media-needed", "error", "Brak papieru"),
    ("marker-supply-empty", "error", "Skończył się tusz"),
    ("marker-supply-low", "warning", "Kończy się tusz"),
]
INK_NAMES = {"BK": "Czarny", "C": "Cyjan", "M": "Magenta", "Y": "Żółty"}


class PrintError(Exception):
    """Drukowanie się nie powiodło; treść trafia do użytkownika."""


@dataclass(frozen=True)
class PrintOptions:
    copies: int = 1
    color: str = "color"
    quality: str = "normal"


def parse_options(data):
    try:
        copies = int(data.get("copies") or 1)
    except (TypeError, ValueError) as error:
        raise PrintError("Liczba kopii musi być liczbą.") from error
    if not 1 <= copies <= MAX_COPIES:
        raise PrintError(f"Liczba kopii musi być od 1 do {MAX_COPIES}.")
    color = data.get("color") or "color"
    quality = data.get("quality") or "normal"
    if color not in COLOR or quality not in QUALITY:
        raise PrintError("Nieznane ustawienie koloru lub jakości.")
    return PrintOptions(copies, color, quality)


def _run(command, timeout=10):
    # LC_ALL=C: parsujemy tekst poleceń, więc nie może być tłumaczony.
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=timeout,
        env={**os.environ, "LC_ALL": "C"},
    )


def build_print_command(path, title, options):
    return [
        "lp",
        "-d", PRINTER_NAME,
        "-n", str(options.copies),
        "-t", title,
        "-o", "media=A4",
        "-o", "print-scaling=none",
        "-o", f"cupsPrintQuality={QUALITY[options.quality]}",
        "-o", f"ColorModel={COLOR[options.color]}",
        "--", str(path),
    ]


def print_document(docs, name, layout, options):
    from converters import build_print_pdf

    return send_pdf(build_print_pdf(docs, layout), name, options)


def send_pdf(path, name, options, keep=False):
    """Wysyła gotowy PDF do kolejki. Zwraca numer zadania."""
    title = re.sub(r"[\x00-\x1f\x7f]", " ", name)[:120]
    try:
        result = _run(build_print_command(path, title, options), timeout=30)
    except FileNotFoundError as error:
        raise PrintError("Na serwerze nie ma systemu druku CUPS.") from error
    except subprocess.TimeoutExpired as error:
        raise PrintError(
            "System druku nie odpowiedział na czas. Sprawdź kolejkę, zanim spróbujesz ponownie."
        ) from error
    finally:
        if not keep:
            path.unlink(missing_ok=True)  # lp skopiował już plik do kolejki
    if result.returncode != 0:
        log.error("lp: %s", result.stderr.strip())
        raise PrintError("System druku odrzucił zadanie. Szczegóły są w logach serwera.")
    match = re.search(r"request id is (\S+)", result.stdout)
    return match[1] if match else None


def print_duplex(docs, name, layout, options):
    """Drukuje przody kartek. Zwraca (zadanie, plik z tyłami); (…, None), gdy tyłów nie ma."""
    from converters import build_duplex_pdfs

    pdfs = build_duplex_pdfs(docs, layout, options.copies)
    if pdfs is None:
        return print_document(docs, name, layout, options), None
    front, back = pdfs
    try:
        return send_pdf(front, name, replace(options, copies=1)), back
    except PrintError:
        back.unlink(missing_ok=True)
        raise


def queued_jobs():
    try:
        result = _run(["lpstat", "-o", PRINTER_NAME])
    except (OSError, subprocess.TimeoutExpired):
        return []
    ids = [line.split()[0] for line in result.stdout.splitlines() if line.strip()]
    return [{"id": job} for job in ids if _is_job(job)]


def finished_jobs():
    """Zwraca {id: done|canceled|failed} dla zadań, które pamięta CUPS."""
    try:
        result = _run(["lpstat", "-W", "completed", "-l", "-o", PRINTER_NAME])
    except (OSError, subprocess.TimeoutExpired):
        return {}
    jobs, current = {}, None
    for line in result.stdout.splitlines():
        if line and not line[0].isspace():
            current = line.split()[0]
        elif current and line.strip().startswith("Alerts:"):
            if "job-completed" in line:
                jobs[current] = "done"
            elif "job-canceled" in line:
                jobs[current] = "canceled"
            else:
                jobs[current] = "failed"
    return jobs


def _is_job(job):
    return re.fullmatch(re.escape(PRINTER_NAME) + r"-[0-9]+", job) is not None


def cancel_job(job):
    if not _is_job(job):
        raise PrintError("Nieprawidłowy numer zadania.")
    try:
        result = _run(["cancel", job])
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PrintError("System druku nie odpowiada.") from error
    if result.returncode != 0:
        log.warning("cancel %s: %s", job, result.stderr.strip())
        raise PrintError("Nie udało się anulować. Zadanie mogło się już zakończyć.")


def _parse_ipp(text):
    values = {}
    for name, value in re.findall(r"^\s+([a-z-]+) \([^)]*\) = (.*)$", text, re.MULTILINE):
        values[name] = value.strip().split(",")
    return values


def _parse_supplies(values):
    supplies = []
    for name, level, color in zip(
        values.get("marker-names", []),
        values.get("marker-levels", []),
        values.get("marker-colors", []),
    ):
        # Wartości ujemne oznaczają w IPP „nieznany poziom”.
        if re.fullmatch(r"[0-9]+", level) and re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
            supplies.append(
                {"name": INK_NAMES.get(name, name), "level": min(int(level), 100), "color": color}
            )
    return supplies


_device = {"time": 0.0, "data": None}
_device_lock = threading.Lock()


def _query_device():
    """Pyta drukarkę bezpośrednio: CUPS odświeża tusz i stan dopiero przy wydruku."""
    offline = {"online": False, "level": "error", "message": "Drukarka nie odpowiada", "supplies": []}
    try:
        uri = re.search(r"device for [^:]+: (\S+)", _run(["lpstat", "-v", PRINTER_NAME]).stdout)
        if not uri:
            return {**offline, "message": "Drukarka nie jest skonfigurowana"}
        result = _run(["ipptool", "-T", "5", "-tv", uri[1], str(IPP_TEST)], timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return offline
    values = _parse_ipp(result.stdout)
    if "printer-state" not in values:
        return offline

    level, message = "ok", "Drukuje" if values["printer-state"] == ["processing"] else "Gotowa"
    reasons = " ".join(values.get("printer-state-reasons", []))
    for key, reason_level, text in REASONS:
        if key in reasons:
            level, message = reason_level, text
            break
    else:
        if values["printer-state"] == ["stopped"]:
            level, message = "error", "Drukarka zgłasza błąd"
    supplies = _parse_supplies(values)
    if "tusz" in message and supplies:
        lowest = min(supplies, key=lambda ink: ink["level"])
        message += f": {lowest['name'].lower()}"
    return {"online": True, "level": level, "message": message, "supplies": supplies}


def _queue_stopped():
    try:
        return "disabled" in _run(["lpstat", "-p", PRINTER_NAME]).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False


def get_status():
    with _device_lock:
        if _device["data"] is None or time.monotonic() - _device["time"] > STATUS_TTL:
            _device["data"] = _query_device()
            _device["time"] = time.monotonic()
        device = dict(_device["data"])
    if device["online"] and _queue_stopped():
        device.update(level="error", message="Kolejka druku jest wstrzymana")
    return {"printer": device, "jobs": queued_jobs()}
