"""Układanie stron na A4. Podgląd i wydruk używają tego samego kodu, więc się zgadzają."""
import re
import subprocess
import uuid
from dataclasses import dataclass

from pypdf import PdfReader, PdfWriter, Transformation

from .errors import LayoutError

MM = 72 / 25.4
SHORT, LONG = 210 * MM, 297 * MM
MARGIN = 3.5 * MM  # drukarka nie zadrukowuje 3 mm od krawędzi
PREVIEW_DPI = 90
THUMB_DPI = 32


@dataclass(frozen=True)
class Layout:
    fit: bool = True
    scale: int = 100
    orientation: str = "auto"
    pages: str = ""


def parse_layout(data):
    orientation = data.get("orientation") or "auto"
    if orientation not in ("auto", "portrait", "landscape"):
        raise LayoutError("Nieznana orientacja.")
    value = str(data.get("scale") or "fit")
    pages = str(data.get("pages") or "").strip()
    if value == "fit":
        return Layout(orientation=orientation, pages=pages)
    if not re.fullmatch(r"[0-9]{1,3}", value) or not 10 <= int(value) <= 400:
        raise LayoutError("Skala musi być liczbą od 10 do 400.")
    return Layout(False, int(value), orientation, pages)


def parse_pages(text, total):
    """Zamienia „1-3, 5” na listę numerów stron. Pusty tekst to cały dokument."""
    if not text:
        return list(range(1, total + 1))
    pages = set()
    for part in text.split(","):
        match = re.fullmatch(r"\s*([0-9]{1,6})\s*(?:[-–]\s*([0-9]{1,6})\s*)?", part)
        if not match:
            raise LayoutError("Zakres stron wpisz na przykład tak: 1-3, 5.")
        first = int(match[1])
        last = int(match[2] or first)
        if not 1 <= first <= last <= total:
            raise LayoutError(f"Zakres stron musi mieścić się w 1–{total}.")
        pages.update(range(first, last + 1))
    return sorted(pages)


def _place(writer, page, layout, for_print):
    box = page.mediabox
    width, height = float(box.width), float(box.height)
    landscape = layout.orientation == "landscape" or (
        layout.orientation == "auto" and width > height
    )
    sheet_w, sheet_h = (LONG, SHORT) if landscape else (SHORT, LONG)
    if layout.fit:
        factor = min((sheet_w - 2 * MARGIN) / width, (sheet_h - 2 * MARGIN) / height)
    else:
        factor = layout.scale / 100

    move = (
        Transformation()
        .translate(-float(box.left) - width / 2, -float(box.bottom) - height / 2)
        .scale(factor)
        .translate(sheet_w / 2, sheet_h / 2)
    )
    if landscape and for_print:
        # Papier zawsze wchodzi pionowo, więc obracamy treść, a nie arkusz.
        move = move.rotate(90).translate(SHORT, 0)
        sheet_w, sheet_h = SHORT, LONG
    sheet = writer.add_blank_page(sheet_w, sheet_h)
    sheet.merge_transformed_page(page, move)


def _compose(doc, numbers, layout, target, for_print):
    source = PdfReader(doc.pdf).pages
    writer = PdfWriter()
    for number in numbers:
        _place(writer, source[number - 1], layout, for_print)
    writer.write(target)
    return target


def build_print_pdf(doc, layout):
    numbers = parse_pages(layout.pages, doc.pages)
    return _compose(doc, numbers, layout, doc.dir / f"print-{uuid.uuid4().hex}.pdf", True)


def render_preview(doc, page, layout, thumb=False):
    dpi = THUMB_DPI if thumb else PREVIEW_DPI
    size = "fit" if layout.fit else layout.scale
    image = doc.dir / f"preview-v{doc.version}-{page}-{size}-{layout.orientation}-{dpi}.png"
    if not image.exists():
        work = doc.dir / f"tmp-{uuid.uuid4().hex}"
        sheet = _compose(doc, [page], layout, work.with_suffix(".pdf"), False)
        try:
            subprocess.run(
                ["pdftoppm", "-png", "-singlefile", "-r", str(dpi), str(sheet), str(work)],
                check=True,
                timeout=60,
                capture_output=True,
            )
            work.with_suffix(".png").replace(image)
        finally:
            sheet.unlink(missing_ok=True)
    return image
