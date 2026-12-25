#!/usr/bin/env bash
# Rashid auf den neuesten Stand bringen: Code holen, Pakete reparieren/aktualisieren, App neu starten.
# Benutzung (im rashid-Ordner):  ./scripts/update_mac.sh
# Projekte, Clips, Versionen, Bibliothek und Gedächtnis bleiben dabei erhalten.
set -euo pipefail
cd "$(dirname "$0")/.."

echo "==> Neuesten Code holen"
git pull --ff-only

echo "==> FFmpeg mit Untertitel-Filter sicherstellen"
# Homebrews normales ffmpeg hat kein libass mehr → ffmpeg-full (Rashid findet es auch unverlinkt)
if ! brew list ffmpeg-full >/dev/null 2>&1; then
  brew install ffmpeg-full
fi
FF="$(brew --prefix ffmpeg-full)/bin/ffmpeg"
if "$FF" -hide_banner -filters 2>/dev/null | grep -qw ass; then
  echo "   Untertitel (libass): ok"
else
  echo "   FEHLER: auch ffmpeg-full hat keinen Untertitel-Filter" >&2
  exit 1
fi

# shellcheck disable=SC1091
source .venv/bin/activate

echo "==> Python-Pakete aktualisieren"
# OpenCV sauber neu installieren: zwei OpenCV-Pakete teilen sich denselben Ordner (cv2). Wurde eines
# davon als Version 5 installiert, hilft nur beide entfernen und frisch installieren.
pip uninstall -y -q opencv-python opencv-python-headless opencv-contrib-python 2>/dev/null || true
pip install -q -e '.[mac,images-mac,web,dev]'

echo "==> Prüfen"
python - <<'PY'
import sys
from rashid.faces import opencv_status
ok, detail = opencv_status()
print(f"   Gesichtserkennung: {detail}{'' if ok else '  <-- FEHLER'}")
sys.exit(0 if ok else 1)
PY

echo "==> Grafik-Engine aktualisieren"
(cd graphics && npm install --no-audit --no-fund --silent)

if launchctl print "gui/$(id -u)/de.rashid.web" >/dev/null 2>&1; then
  echo "==> App neu starten"
  launchctl kickstart -k "gui/$(id -u)/de.rashid.web"
fi
echo
echo "Fertig. Rashid läuft wieder auf http://localhost:8765 (Seite einmal neu laden)."
