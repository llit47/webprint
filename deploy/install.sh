#!/bin/bash
# Instaluje lub aktualizuje webprint na Debianie 13. Uruchom jako root z katalogu repo:
#   ./deploy/install.sh ADRES_IP_DRUKARKI
# Bez adresu istniejąca kolejka CUPS zostaje bez zmian.
set -euo pipefail

PRINTER_IP="${1:-}"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/webprint

[ "$(id -u)" = 0 ] || { echo "Uruchom jako root." >&2; exit 1; }
[ "$SRC" != "$APP" ] || { echo "Uruchom z kopii repo poza $APP." >&2; exit 1; }

echo "== Pakiety"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
  cups cups-client cups-filters cups-ipp-utils ghostscript poppler-utils python3-venv sane-utils sane-airscan \
  libreoffice-writer-nogui libreoffice-calc-nogui libreoffice-impress-nogui \
  fonts-liberation fonts-dejavu-core fonts-crosextra-carlito fonts-crosextra-caladea >/dev/null

echo "== Konfiguracja"
[ -f /etc/default/webprint ] || cat > /etc/default/webprint <<CONF
WEBPRINT_PRINTER=brother
WEBPRINT_HOST=0.0.0.0
WEBPRINT_PORT=5000
CONF
. /etc/default/webprint

if [ -n "$PRINTER_IP" ]; then
  echo "== Drukarka $PRINTER_IP"
  systemctl enable --now cups
  timeout 60 lpadmin -p "$WEBPRINT_PRINTER" -E -v "ipp://$PRINTER_IP:631/ipp/print" -m everywhere \
    -o printer-error-policy=retry-current-job
  lpadmin -d "$WEBPRINT_PRINTER"
  # Skaner w tym samym urządzeniu (WSD); nazwa musi zgadzać się z WEBPRINT_SCANNER.
  install -d /etc/sane.d/airscan.d
  cat > /etc/sane.d/airscan.d/webprint.conf <<CONF
[devices]
webprint = http://$PRINTER_IP/WebServices/ScannerService, WSD
[options]
discovery = disable
CONF
fi

echo "== Aplikacja"
id webprint >/dev/null 2>&1 || useradd --system --home-dir /var/lib/webprint --shell /usr/sbin/nologin webprint
install -d "$APP"
for part in auth converters printer scanner static storage templates webprint; do
  rm -rf "${APP:?}/$part"
  cp -r "$SRC/$part" "$APP/"
done
cp "$SRC/app.py" "$SRC/requirements.txt" "$APP/"
[ -x "$APP/venv/bin/python" ] || python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install -q --disable-pip-version-check -r "$APP/requirements.txt"

install -m 644 "$SRC/deploy/webprint.service" /etc/systemd/system/webprint.service
systemctl daemon-reload
systemctl enable -q webprint
systemctl restart webprint

for _ in $(seq 20); do
  if (exec 3<>"/dev/tcp/127.0.0.1/$WEBPRINT_PORT") 2>/dev/null; then
    echo "Gotowe: http://$(hostname -I | awk '{print $1}'):$WEBPRINT_PORT"
    exit 0
  fi
  sleep 0.5
done
echo "Usługa nie wstała. Sprawdź: journalctl -u webprint" >&2
exit 1
