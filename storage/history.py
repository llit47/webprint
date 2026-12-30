import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from webprint.config import DATA_DIR

from .uploads import FILES_DIR, load_document

HISTORY_FILE = Path(DATA_DIR) / "history.json"
LIMIT = 50
_lock = threading.Lock()


def load_history():
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save(data):
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = HISTORY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, HISTORY_FILE)


def add_history(docs, name, job, back=None):
    """`back` opisuje drugie strony kartek: {"file", "color", "quality"}."""
    entry = {
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "name": name,
        "file_ids": [doc.id for doc in docs],
        "job": job,
    }
    if back:
        entry["back"] = back
    with _lock:
        _save([entry, *load_history()][:LIMIT])


def back_file(entry):
    """Plik z drugimi stronami, o ile wciąż jest na serwerze."""
    back = entry.get("back")
    path = FILES_DIR / back["file"] if back else None
    return path if path and path.exists() else None


def _back_state(entry, status):
    """Druga strona kartek: "waiting", "ready", "sent" albo None, gdy jej nie ma lub już się nie da."""
    if "back" not in entry:
        return None
    if entry.get("back_job"):
        if status(entry["back_job"]) not in ("canceled", "failed"):
            return "sent"
    elif status(entry["job"]) == "active":
        return "waiting"
    elif status(entry["job"]) != "done":
        return None
    return "ready" if back_file(entry) else None


def print_back(job, send):
    """Drukuje drugie strony zadania `job` funkcją `send(wpis, plik)`. Zwraca None, gdy to niemożliwe."""
    with _lock:  # dwa kliknięcia nie mogą wydrukować tego samego dwa razy
        entries = load_history()
        entry = next((e for e in entries if e.get("job") == job), None)
        if entry is None or _back_state(entry, _statuses()) != "ready":
            return None
        entry["back_job"] = send(entry, back_file(entry))
        _save(entries)
        return entry["back_job"]


def _statuses():
    from printer import finished_jobs, queued_jobs

    # Kolejność ma znaczenie: zadanie skończone między zapytaniami trafi do drugiego wyniku.
    active = {job["id"] for job in queued_jobs()}
    finished = finished_jobs()
    return lambda job: finished.get(job) or ("active" if job in active else "unknown")


def history_with_status():
    entries = load_history()
    if not entries:
        return []
    status = _statuses()
    for entry in entries:
        back = _back_state(entry, status)
        entry["status"] = status(entry.get("back_job") or entry.get("job"))
        entry["active_job"] = entry.pop("back_job", None) or entry.get("job")
        entry["back"] = back
        entry.setdefault("file_ids", [entry.pop("file_id", "")])  # wpisy ze starszej wersji
        entry["available"] = all(load_document(doc_id) for doc_id in entry["file_ids"])
    return entries
