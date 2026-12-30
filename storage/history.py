import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from webprint.config import DATA_DIR

HISTORY_FILE = Path(DATA_DIR) / "history.json"
LIMIT = 50
_lock = threading.Lock()


def load_history():
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def add_history(doc, job):
    entry = {
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "name": doc.name,
        "file_id": doc.id,
        "job": job,
    }
    with _lock:
        data = [entry, *load_history()][:LIMIT]
        HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = HISTORY_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, HISTORY_FILE)


def history_with_status():
    from printer import finished_jobs, queued_jobs

    from .uploads import load_document

    entries = load_history()
    if not entries:
        return []
    # Kolejność ma znaczenie: zadanie skończone między zapytaniami trafi do drugiego wyniku.
    active = {job["id"] for job in queued_jobs()}
    finished = finished_jobs()
    for entry in entries:
        job = entry.get("job")
        entry["status"] = finished.get(job) or ("active" if job in active else "unknown")
        entry["available"] = load_document(entry.get("file_id", "")) is not None
    return entries
