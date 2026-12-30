"""Ustawienia z domyślnymi wartościami; każdą można nadpisać zmienną środowiskową."""
import os

PRINTER_NAME = os.environ.get("WEBPRINT_PRINTER", "brother")
SCANNER_DEVICE = os.environ.get("WEBPRINT_SCANNER", "airscan:w0:webprint")
DATA_DIR = os.environ.get("WEBPRINT_DATA", "/var/lib/webprint")
MAX_UPLOAD_MB = int(os.environ.get("WEBPRINT_MAX_UPLOAD_MB", "100"))
KEEP_HOURS = int(os.environ.get("WEBPRINT_KEEP_HOURS", "24"))
HOST = os.environ.get("WEBPRINT_HOST", "0.0.0.0")
PORT = int(os.environ.get("WEBPRINT_PORT", "5000"))
