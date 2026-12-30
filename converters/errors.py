class ConversionError(Exception):
    """Pliku nie da się przygotować do druku; treść trafia do użytkownika."""


class LayoutError(Exception):
    """Nieprawidłowe ustawienia strony; treść trafia do użytkownika."""
