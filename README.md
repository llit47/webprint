# webprint

Drukowanie przez przeglądarkę na domowej drukarce. Mała aplikacja Flask, która zamienia pliki na PDF, pokazuje podgląd i wysyła je do CUPS. Sprawdzona z Brother DCP-J105 po Wi-Fi na Debianie 13 (kontener LXC).

## Co potrafi

- PDF, zdjęcia (także HEIC z iPhone'a), Word, Excel, PowerPoint, OpenDocument i zwykły tekst
- kilka plików naraz: wybór, przeciąganie albo wklejanie ze schowka
- podgląd zgodny z wydrukiem: ten sam kod układa stronę na ekranie i na papierze
- kopie, kolor, orientacja, zakres stron, skala, jakość
- obracanie i kadrowanie stron, z możliwością cofnięcia. Kadr ukrywa resztę strony, ale jej nie wymazuje: w pobranym PDF da się ją odzyskać
- ręczny druk dwustronny: najpierw przody kartek, potem podpowiedź, jak je przełożyć, i tyły
- 2 lub 4 strony na jednej kartce, także z różnych plików
- skanowanie do wielostronicowego PDF: do pobrania albo od razu do druku (ksero). Strony można przestawiać i usuwać. Skany zostają na serwerze, dopóki ich nie usuniesz
- stan drukarki i poziom tuszu, historia, anulowanie, ponowny wydruk (pliki do druku są trzymane 24 godziny)

## Instalacja

Świeży Debian 13, 1 GB RAM, 8 GB dysku, ta sama sieć co drukarka. Jako root:

```bash
apt-get update && apt-get install -y git
git clone https://github.com/llit47/webprint.git /root/webprint-src
cd /root/webprint-src
./deploy/install.sh ADRES_IP_DRUKARKI
```

Skrypt instaluje CUPS i LibreOffice, zakłada kolejkę `brother`, wgrywa aplikację do `/opt/webprint` i uruchamia usługę na porcie 5000. Drukarka powinna mieć stały adres IP (rezerwacja DHCP na routerze).

Kolejka działa bez sterownika producenta (IPP Everywhere / AirPrint), więc drukarka musi obsługiwać AirPrint.

**Aktualizacja:** `git pull && ./deploy/install.sh`. Bez adresu IP kolejka drukarki zostaje bez zmian.

## Konfiguracja

Plik `/etc/default/webprint`, po zmianie `systemctl restart webprint`:

| Zmienna | Domyślnie | Znaczenie |
| --- | --- | --- |
| `WEBPRINT_PRINTER` | `brother` | nazwa kolejki CUPS |
| `WEBPRINT_SCANNER` | `airscan:w0:webprint` | urządzenie SANE (`scanimage -L`) |
| `WEBPRINT_HOST` | `0.0.0.0` | adres nasłuchu |
| `WEBPRINT_PORT` | `5000` | port |
| `WEBPRINT_MAX_UPLOAD_MB` | `100` | limit rozmiaru pliku |
| `WEBPRINT_KEEP_HOURS` | `24` | jak długo trzymać pliki do druku (sprzątanie przy kolejnym pliku; nie dotyczy skanów) |

Dane (pliki i historia) są w `/var/lib/webprint`.

## Bezpieczeństwo

Aplikacja **nie ma logowania**. Każdy w sieci lokalnej może drukować, widzi historię i może zeskanować to, co leży na szybie, oraz otwierać i usuwać zapisane skany. Nie wystawiaj jej do internetu bez ochrony, na przykład Cloudflare Tunnel z polityką Access. `auth/access.py` tylko odczytuje nagłówki Access; niczego nie blokuje i nie jest podłączony.

## Gdy coś nie działa

```bash
journalctl -u webprint -n 50        # logi aplikacji
lpstat -t                           # stan kolejki i drukarki
tail -50 /var/log/cups/error_log    # logi CUPS
cupsenable brother                  # wznowienie wstrzymanej kolejki
lpoptions -p brother -l             # opcje obsługiwane przez drukarkę
```

Zmienił się adres drukarki? Uruchom `./deploy/install.sh NOWY_ADRES`.

## Kod

- `converters/`: zamiana plików na PDF i układanie stron (`layout.py`)
- `printer/`: polecenia CUPS, stan drukarki
- `scanner/`: skanowanie przez SANE
- `storage/`: pliki i historia
- `webprint/`: konfiguracja i endpointy
- `templates/`, `static/`: interfejs
- `deploy/`: instalator i usługa systemd

Testy niczego nie drukują, ale potrzebują pakietów `poppler-utils` i LibreOffice:

```bash
pip install -r requirements.txt pytest
python -m pytest
```
