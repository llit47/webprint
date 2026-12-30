import subprocess
import threading
from pathlib import Path

from webprint.config import DATA_DIR

from .errors import ConversionError

TIMEOUT = 120
_lock = threading.Lock()  # LibreOffice nie działa równolegle na jednym profilu


def office_to_pdf(source, target, infilter=None):
    profile = (Path(DATA_DIR) / "libreoffice").resolve().as_uri()
    command = ["soffice", "--headless", "--norestore", f"-env:UserInstallation={profile}"]
    if infilter:
        command.append(f"--infilter={infilter}")
    command += ["--convert-to", "pdf", "--outdir", str(target.parent), str(source)]
    with _lock:
        try:
            subprocess.run(command, check=True, timeout=TIMEOUT, capture_output=True)
        except subprocess.TimeoutExpired as error:
            raise ConversionError("Konwersja dokumentu trwała zbyt długo.") from error
        except subprocess.CalledProcessError as error:
            raise ConversionError("Nie udało się przekonwertować dokumentu.") from error
    produced = target.parent / f"{source.stem}.pdf"
    if not produced.exists():
        raise ConversionError("Nie udało się otworzyć dokumentu. Może być uszkodzony lub na hasło.")
    produced.replace(target)


def text_to_pdf(source, target):
    raw = source.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1250", errors="replace")
    clean = source.with_name("text.txt")
    clean.write_text(text, encoding="utf-8")
    office_to_pdf(clean, target, infilter="Text (encoded):UTF8")
