import json
import re
import shutil
import time
import uuid
from dataclasses import asdict, dataclass, field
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
    created: float = 0
    version: int = 0  # rośnie, gdy zmieniają się strony; unieważnia podglądy
    edits: dict = field(default_factory=dict)  # {"numer strony": {"rotate", "crop"}}; plik PDF zostaje nietknięty

    @property
    def dir(self):
        return FILES_DIR / self.id

    @property
    def pdf(self):
        return self.dir / "document.pdf"

    def public(self):
        return asdict(self)

    def drop_previews(self):
        for preview in self.dir.glob("preview-*"):
            preview.unlink(missing_ok=True)

    def save(self):
        (self.dir / "meta.json").write_text(json.dumps(self.public()), encoding="utf-8")


def create_document(name):
    remove_expired()
    doc = Document(uuid.uuid4().hex, name, created=time.time())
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


def list_scans():
    if not FILES_DIR.is_dir():
        return []
    docs = [load_document(path.name) for path in FILES_DIR.iterdir()]
    return sorted((d for d in docs if d and d.scan), key=lambda d: d.created, reverse=True)


def remove_expired():
    """Kasuje stare pliki do druku. Skany zostają, dopóki ktoś ich nie usunie."""
    if not FILES_DIR.is_dir():
        return
    limit = time.time() - KEEP_HOURS * 3600
    for path in FILES_DIR.iterdir():
        try:
            if not ID_RE.fullmatch(path.name) or path.stat().st_mtime >= limit:
                continue
            doc = load_document(path.name)
            if doc and doc.scan:
                doc.drop_previews()
                for back in path.glob("back-*.pdf"):  # niedokończony druk dwustronny
                    back.unlink(missing_ok=True)
            else:
                shutil.rmtree(path, ignore_errors=True)
        except FileNotFoundError:
            pass
