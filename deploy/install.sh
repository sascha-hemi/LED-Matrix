#!/usr/bin/env bash
# Installiert matrixd auf einem Raspberry Pi 4 / CM4 (Raspberry Pi OS Lite 64-bit).
# Aufruf im geklonten Repository: sudo ./deploy/install.sh
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Bitte mit sudo ausführen." >&2
  exit 1
fi

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PREFIX=/opt/matrixd
RGB_SRC=/opt/rpi-rgb-led-matrix

echo "==> Pakete"
apt-get update
apt-get install -y python3-dev python3-venv python3-pip build-essential git cython3 libjpeg-dev zlib1g-dev libfreetype6-dev

echo "==> matrixd nach $PREFIX"
mkdir -p "$PREFIX" /etc/matrixd/config /etc/matrixd/pki /var/lib/matrixd /var/lib/matrixd-update
# Der Panel-Treiber gibt nach dem Start die Root-Rechte ab; der Dienst schreibt dann als "daemon"
chown -R daemon:daemon /var/lib/matrixd
chmod 755 /var/lib/matrixd-update
rsync -a --delete --exclude .venv --exclude var --exclude .git "$REPO"/ "$PREFIX"/
python3 -m venv "$PREFIX/.venv"
"$PREFIX/.venv/bin/pip" install --upgrade pip
"$PREFIX/.venv/bin/pip" install "$PREFIX"

echo "==> Panel-Treiber (hzeller/rpi-rgb-led-matrix)"
if [[ ! -d "$RGB_SRC" ]]; then
  git clone --depth 1 https://github.com/hzeller/rpi-rgb-led-matrix.git "$RGB_SRC"
fi
make -C "$RGB_SRC" build-python PYTHON="$PREFIX/.venv/bin/python"
make -C "$RGB_SRC" install-python PYTHON="$PREFIX/.venv/bin/python"

echo "==> Konfiguration"
if [[ -z "$(ls -A /etc/matrixd/config)" ]]; then
  cp "$REPO"/config/*.yaml /etc/matrixd/config/
  sed -i 's|data_dir: var|data_dir: /var/lib/matrixd|' /etc/matrixd/config/matrixd.yaml
  sed -i 's|# - { type: hub75 }|- { type: hub75 }|' /etc/matrixd/config/display.yaml
  echo "    Beispielkonfiguration nach /etc/matrixd/config kopiert."
fi
chmod 700 /etc/matrixd/pki

echo "==> Dienst"
install -m 644 "$REPO/deploy/matrixd.service" /etc/systemd/system/matrixd.service
install -m 644 "$REPO/deploy/matrixd-update.service" /etc/systemd/system/matrixd-update.service
install -m 644 "$REPO/deploy/matrixd-update.path" /etc/systemd/system/matrixd-update.path
systemctl daemon-reload
systemctl enable matrixd.service
systemctl enable --now matrixd-update.path
if [[ ! -f /etc/matrixd/update.yaml ]]; then
  echo "    Updates für matrixd: deploy/update.example.yaml nach /etc/matrixd/update.yaml kopieren und anpassen."
fi

cat <<'NOTE'

Fertig. Vor dem ersten Start:
  1. Onboard-Audio abschalten:  dtparam=audio=off  in /boot/firmware/config.txt
     und  echo "blacklist snd_bcm2835" > /etc/modprobe.d/blacklist-rgb-matrix.conf
  2. Einen Kern reservieren:    isolcpus=3  an /boot/firmware/cmdline.txt anhängen
  3. Neu starten, dann:         systemctl start matrixd && journalctl -fu matrixd
Details: docs/hardware.md
NOTE
