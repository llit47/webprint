"""Układanie stron na A4. Podgląd i wydruk używają tego samego kodu, więc się zgadzają."""
import hashlib
import io
import re
import subprocess
import uuid
from dataclasses import dataclass

from pypdf import PdfReader, PdfWriter, Transformation
from pypdf.generic import RectangleObject

from .errors import LayoutError

MM = 72 / 25.4
SHORT, LONG = 210 * MM, 297 * MM
MARGIN = 3.5 * MM  # drukarka nie zadrukowuje 3 mm od krawędzi
GAP = 5 * MM  # odstęp między stronami na wspólnej kartce
GRIDS = {1: [(1, 1)], 2: [(1, 2), (2, 1)], 4: [(2, 2)]}  # (kolumny, rzędy)
MIN_CROP = 0.02
# Ręczny druk dwustronny: wydrukowany stos wraca do podajnika bez odwracania i obracania.
# Drukarka bierze wtedy kartki od ostatniej, a druga strona wychodzi do góry nogami.
# Sprawdzone na Brother DCP-J105; inna drukarka może wymagać innych wartości.
BACK_REVERSED = True
BACK_UPSIDE_DOWN = True
MAX_DUPLEX_SHEETS = 100  # tyle mieści podajnik
PREVIEW_DPI = 90
THUMB_DPI = 32


@dataclass(frozen=True)
class Layout:
    fit: bool = True
    scale: int = 100
    orientation: str = "auto"
    pages: str = ""
    per_sheet: int = 1


def parse_layout(data):
    orientation = data.get("orientation") or "auto"
    if orientation not in ("auto", "portrait", "landscape"):
        raise LayoutError("Nieznana orientacja.")
    value = str(data.get("scale") or "fit")
    pages = str(data.get("pages") or "").strip()
    per_sheet = str(data.get("per_sheet") or "1")
    if per_sheet not in ("1", "2", "4"):
        raise LayoutError("Na jednej kartce mogą być 1, 2 albo 4 strony.")
    if value == "fit" or per_sheet != "1":
        return Layout(orientation=orientation, pages=pages, per_sheet=int(per_sheet))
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


def parse_edits(data, total):
    """Sprawdza obrót i kadr stron: {"2": {"rotate": 90, "crop": [x0, y0, x1, y1]}}.

    Kadr to ułamki nieobróconej strony, liczone od lewego górnego rogu.
    """
    error = LayoutError("Nieprawidłowy obrót lub kadr strony.")
    if not isinstance(data, dict):
        raise error
    edits = {}
    for key, edit in data.items():
        if not re.fullmatch(r"[1-9][0-9]{0,5}", key) or int(key) > total or not isinstance(edit, dict):
            raise error
        rotate, crop = edit.get("rotate", 0), edit.get("crop")
        if type(rotate) is not int or rotate not in (0, 90, 180, 270):
            raise error
        if crop is not None:
            if not isinstance(crop, list) or len(crop) != 4 or not all(type(v) in (int, float) for v in crop):
                raise error
            x0, y0, x1, y1 = crop
            if not (0 <= x0 and x1 <= 1 and 0 <= y0 and y1 <= 1 and x1 - x0 >= MIN_CROP and y1 - y0 >= MIN_CROP):
                raise error
            if crop == [0, 0, 1, 1]:
                crop = None
        if rotate or crop:
            edits[key] = {"rotate": rotate, "crop": crop}
    return edits


def _cut(page, edit):
    """Przycina stronę. Zwraca przesunięcie jej środka do (0, 0) z obrotem oraz wymiary po obrocie."""
    box = page.mediabox
    left, top, width, height = float(box.left), float(box.top), float(box.width), float(box.height)
    rotate = edit.get("rotate", 0)
    if edit.get("crop"):
        x0, y0, x1, y1 = edit["crop"]
        left, top, width, height = left + x0 * width, top - y0 * height, (x1 - x0) * width, (y1 - y0) * height
        page.cropbox = RectangleObject((left, top - height, left + width, top))  # pypdf przycina do cropboxa
    move = Transformation().translate(-left - width / 2, height / 2 - top).rotate(-rotate)
    return (move, height, width) if rotate % 180 else (move, width, height)


def _arrange(parts, layout):
    """Wybiera ułożenie, w którym strony wychodzą największe: (poziomo?, kolumny, rzędy)."""
    if layout.per_sheet == 1:
        _, _, width, height = parts[0]
        wide = layout.orientation == "landscape" or (layout.orientation == "auto" and width > height)
        return wide, 1, 1
    sides = {"portrait": [False], "landscape": [True]}.get(layout.orientation, [False, True])

    def total(option):
        cell_w, cell_h = _cell(*option)
        return sum(min(cell_w / width, cell_h / height) for _, _, width, height in parts)

    return max(((wide, *grid) for wide in sides for grid in GRIDS[layout.per_sheet]), key=total)


def _cell(landscape, columns, rows):
    sheet_w, sheet_h = (LONG, SHORT) if landscape else (SHORT, LONG)
    return (
        (sheet_w - 2 * MARGIN - (columns - 1) * GAP) / columns,
        (sheet_h - 2 * MARGIN - (rows - 1) * GAP) / rows,
    )


def _add_sheet(writer, pages, layout, for_print, back=False):
    """Układa na jednej kartce strony podane jako [(strona, jej obrót i kadr)]."""
    parts = [(page, *_cut(page, edit)) for page, edit in pages]
    landscape, columns, rows = _arrange(parts, layout)
    cell_w, cell_h = _cell(landscape, columns, rows)
    sheet_w, sheet_h = (LONG, SHORT) if landscape else (SHORT, LONG)
    # Papier zawsze wchodzi pionowo, więc obracamy treść, a nie arkusz.
    turn = landscape and for_print
    sheet = writer.add_blank_page(*((SHORT, LONG) if turn else (sheet_w, sheet_h)))
    for index, (page, move, width, height) in enumerate(parts):
        row, column = divmod(index, columns)
        factor = min(cell_w / width, cell_h / height) if layout.fit else layout.scale / 100
        move = move.scale(factor).translate(
            MARGIN + column * (cell_w + GAP) + cell_w / 2,
            sheet_h - MARGIN - row * (cell_h + GAP) - cell_h / 2,
        )
        if turn:
            move = move.rotate(90).translate(SHORT, 0)
        # Kartkę odwraca się jak w książce, więc treść pozioma ma z tyłu górę po przeciwnej stronie.
        if back and BACK_UPSIDE_DOWN != turn:
            move = move.rotate(180).translate(SHORT, LONG)
        sheet.merge_transformed_page(page, move)


def _load(items):
    """Zamienia [(dokument, numer strony)] na [(strona, jej obrót i kadr)]; None to pusta strona."""
    readers = {}
    pages = []
    for item in items:
        if item is None:
            pages.append(None)
            continue
        doc, number = item
        if doc.id not in readers:
            readers[doc.id] = PdfReader(doc.pdf).pages
        pages.append((readers[doc.id][number - 1], doc.edits.get(str(number), {})))
    return pages


def _compose(items, layout, target, for_print):
    pages = _load(items)
    writer = PdfWriter()
    for start in range(0, len(pages), layout.per_sheet):
        _add_sheet(writer, pages[start:start + layout.per_sheet], layout, for_print)
    writer.write(target)
    return target


def _chosen(docs, layout):
    if len(docs) > 1 and layout.pages:
        raise LayoutError("Zakres stron działa tylko dla jednego pliku.")
    return [[(doc, number) for number in parse_pages(layout.pages, doc.pages)] for doc in docs]


def build_duplex_pdfs(docs, layout, copies):
    """Dwa pliki: przody i tyły kartek, z powielonymi kopiami. None, gdy wystarczy jedna strona kartki."""
    items = []
    for chosen in _chosen(docs, layout):
        # Dokument wielostronicowy zaczyna się na nowej kartce, a pojedyncze strony wypełniają kolejne.
        alone = layout.per_sheet == 1 and len(chosen) > 1
        if alone and len(items) % 2:
            items.append(None)
        items += chosen
        if alone and len(items) % 2:
            items.append(None)
    while items[-1] is None:
        items.pop()
    pages = _load(items)
    sides = [pages[i:i + layout.per_sheet] for i in range(0, len(pages), layout.per_sheet)]
    if len(sides) < 2:
        return None
    if len(sides) % 2:
        sides.append([None])
    if len(sides) // 2 * copies > MAX_DUPLEX_SHEETS:
        raise LayoutError(f"Dwustronnie można wydrukować naraz najwyżej {MAX_DUPLEX_SHEETS} kartek.")
    targets = []
    for back in (False, True):
        writer = PdfWriter()
        for side in sides[back::2]:
            if side == [None]:
                writer.add_blank_page(SHORT, LONG)
            else:
                _add_sheet(writer, side, layout, True, back)
        order = list(writer.pages)
        if back and BACK_REVERSED:
            order.reverse()
        stack = PdfWriter()
        for _ in range(copies):
            for page in order:
                stack.add_page(page)
        target = docs[0].dir / f"{'back' if back else 'print'}-{uuid.uuid4().hex}.pdf"
        stack.write(target)
        targets.append(target)
    return targets


def build_print_pdf(docs, layout):
    """Kilka dokumentów trafia na wspólne kartki, jeden po drugim."""
    items = [item for chosen in _chosen(docs, layout) for item in chosen]
    return _compose(items, layout, docs[0].dir / f"print-{uuid.uuid4().hex}.pdf", True)


def build_download(doc):
    """PDF do pobrania: z obrotem i kadrem, ale bez układania na A4."""
    writer = PdfWriter()
    for number, page in enumerate(PdfReader(doc.pdf).pages, 1):
        move, width, height = _cut(page, doc.edits.get(str(number), {}))
        writer.add_blank_page(width, height).merge_transformed_page(page, move.translate(width / 2, height / 2))
    out = io.BytesIO()
    writer.write(out)
    out.seek(0)
    return out


def _render(pdf, image, *options):
    """Zamienia pierwszą wskazaną stronę PDF na obraz; plik docelowy pojawia się od razu cały."""
    work = image.with_name(f"tmp-{uuid.uuid4().hex}")
    subprocess.run(
        ["pdftoppm", "-singlefile", *options, str(pdf), str(work)], check=True, timeout=60, capture_output=True
    )
    work.with_suffix(image.suffix).replace(image)


def render_sheet(items, layout, thumb=False):
    """Podgląd jednej kartki ze stronami [(dokument, numer strony)]."""
    dpi = THUMB_DPI if thumb else PREVIEW_DPI
    key = repr(([(doc.id, doc.version, number) for doc, number in items], layout, dpi))
    folder = items[0][0].dir
    image = folder / f"preview-{hashlib.sha256(key.encode()).hexdigest()[:32]}.png"
    if not image.exists():
        sheet = _compose(items, layout, folder / f"tmp-{uuid.uuid4().hex}.pdf", False)
        try:
            _render(sheet, image, "-png", "-r", str(dpi))
        finally:
            sheet.unlink(missing_ok=True)
    return image


def render_original(doc, number):
    """Strona bez obrotu, kadru i marginesów, do edycji."""
    image = doc.dir / f"preview-original-v{doc.version}-{number}.jpg"
    if not image.exists():
        _render(doc.pdf, image, "-jpeg", "-f", str(number), "-scale-to", "1100")
    return image
