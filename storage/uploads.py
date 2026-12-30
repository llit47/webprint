import json
import re
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from webprint.config import DATA_DIR, KEEP_HOURS

FILES_DIR = Path(DATA_DIR) / "files"
ID_RE = re.compile(r"[0-9a-f]{32}")


@dataclass
class Document:
    """Przesłany plik. Każdy ma własny katalog, a w nim document.pdf gotowy do ułożenia."""

    id: str
    name: str
    pages: int = 0
    scan: bool = False

    @property
    def dir(self):
        return FILES_DIR / self.id

    @property
    def pdf(self):
        return self.dir / "document.pdf"

    def public(self):
        return {"id": self.id, "name": self.name, "pages": self.pages, "scan": self.scan}

    def save(self):
        (self.dir / "meta.json").write_text(json.dumps(self.public()), encoding="utf-8")


def create_document(name):
    remove_expired()
    doc = Document(uuid.uuid4().hex, name)
    doc.dir.mkdir(parents=True)
    return doc


def discard_document(doc):
    shutil.rmtree(doc.dir, ignore_errors=True)


def load_document(doc_id):
    if not ID_RE.fullmatch(doc_id):
        return None
    try:
        meta = json.loads((FILES_DIR / doc_id / "meta.json").read_text(encoding="utf-8"))
        return Document(**meta)
    except (OSError, ValueError, TypeError):
        return None


def remove_expired():
    if not FILES_DIR.is_dir():
        return
    limit = time.time() - KEEP_HOURS * 3600
    for path in FILES_DIR.iterdir():
        try:
            if ID_RE.fullmatch(path.name) and path.stat().st_mtime < limit:
                shutil.rmtree(path, ignore_errors=True)
        except FileNotFoundError:
            pass
