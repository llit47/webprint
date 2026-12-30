from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError
from pillow_heif import register_heif_opener

from .errors import ConversionError

register_heif_opener()
Image.MAX_IMAGE_PIXELS = 60_000_000  # Pillow odrzuca obrazy ponad dwukrotnie większe

MAX_SIDE = 3508  # dłuższy bok A4 przy 300 dpi, czyli rozdzielczości drukarki
A4_LONG_INCHES = 297 / 25.4
MAX_FRAMES = 50


def _flatten(frame):
    frame = ImageOps.exif_transpose(frame)
    frame.thumbnail((MAX_SIDE, MAX_SIDE))
    if frame.mode in ("RGBA", "LA", "PA") or "transparency" in frame.info:
        frame = frame.convert("RGBA")
        page = Image.new("RGB", frame.size, "white")
        page.paste(frame, mask=frame.getchannel("A"))
        return page
    return frame.convert("RGB")


def image_to_pdf(source, target):
    try:
        with Image.open(source) as image:
            # Animacje drukujemy jako pierwszą klatkę, wielostronicowe TIFF-y w całości.
            if image.format == "TIFF":
                if getattr(image, "n_frames", 1) > MAX_FRAMES:
                    raise ConversionError(f"TIFF ma za dużo stron (limit {MAX_FRAMES}).")
                frames = [_flatten(f.copy()) for f in ImageSequence.Iterator(image)]
            else:
                frames = [_flatten(image)]
    except Image.DecompressionBombError as error:
        raise ConversionError("Obraz ma zbyt dużą rozdzielczość.") from error
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as error:
        raise ConversionError("Nie udało się odczytać obrazu. Plik może być uszkodzony.") from error

    dpi = max(max(frame.size) for frame in frames) / A4_LONG_INCHES
    frames[0].save(
        target, "PDF", save_all=True, append_images=frames[1:], resolution=dpi, quality=92
    )
