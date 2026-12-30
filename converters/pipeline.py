from pathlib import Path

from pypdf import PdfReader

from storage import create_document, discard_document

from .errors import ConversionError
from .images import image_to_pdf
from .office import office_to_pdf, text_to_pdf
from .pdf import normalize_pdf

IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".heic", ".heif"}
OFFICE = {
    ".doc", ".docx", ".odt", ".rtf",
    ".xls", ".xlsx", ".ods",
    ".ppt", ".pptx", ".odp",
}
TEXT = {".txt", ".md", ".log", ".csv"}


def prepare_upload(upload):
    """Zapisuje plik i zamienia go na PDF. Zwraca opis dla interfejsu."""
    name = upload.filename.replace("\\", "/").rsplit("/", 1)[-1]
    suffix = Path(name).suffix.lower()
    if suffix == ".pdf":
        convert = normalize_pdf
    elif suffix in IMAGES:
        convert = image_to_pdf
    elif suffix in OFFICE:
        convert = office_to_pdf
    elif suffix in TEXT:
        convert = text_to_pdf
    else:
        raise ConversionError(
            f"Nieobsługiwany format „{suffix or name}”. "
            "Działają: PDF, zdjęcia, dokumenty Office i zwykły tekst."
        )

    doc = create_document(name)
    try:
        # Nazwa od użytkownika nigdy nie trafia do ścieżki.
        source = doc.dir / f"source{suffix}"
        upload.save(source)
        if source.stat().st_size == 0:
            raise ConversionError("Plik jest pusty.")
        convert(source, doc.pdf)
        source.unlink()
        doc.pages = len(PdfReader(doc.pdf).pages)
        if doc.pages == 0:
            raise ConversionError("Dokument nie ma żadnej strony.")
        doc.save()
    except Exception:
        discard_document(doc)
        raise
    return doc.public()
