import subprocess

from .errors import ConversionError


def normalize_pdf(source, target):
    """Przepisuje PDF: spłaszcza formularze i adnotacje, usuwa obrót stron."""
    try:
        result = subprocess.run(
            ["pdftocairo", "-pdf", "-origpagesizes", str(source), str(target)],
            capture_output=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired as error:
        raise ConversionError("Przetwarzanie PDF trwało zbyt długo.") from error
    if result.returncode != 0 or not target.exists():
        if b"password" in result.stderr.lower():
            raise ConversionError("Ten PDF jest zabezpieczony hasłem. Zapisz go bez hasła.")
        raise ConversionError("Nie udało się odczytać PDF. Plik może być uszkodzony.")
