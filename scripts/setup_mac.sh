#!/usr/bin/env bash
# Einmalige Einrichtung von Rashid auf einem Mac mit Apple Silicon (M1–M4).
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ "$(uname -s)" != "Darwin" || "$(uname -m)" != "arm64" ]]; then
  echo "Dieses Skript ist für Macs mit Apple Silicon gedacht." >&2
  exit 1
fi

if ! command -v brew >/dev/null 2>&1; then
  echo "Homebrew fehlt. Installieren mit:"
  echo '  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"'
  exit 1
fi

echo "==> FFmpeg, Python, Node.js und Ollama installieren (Homebrew)"
# ffmpeg-full statt ffmpeg: das normale Paket hat keinen Untertitel-Filter (libass) mehr.
brew install ffmpeg-full python@3.12 node ollama

echo "==> Virtuelle Umgebung .venv anlegen"
"$(brew --prefix python@3.12)/bin/python3.12" -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --upgrade pip
pip install -e '.[mac,images-mac,web,dev]'
python -c "from rashid.faces import opencv_status as s; ok, d = s(); print('   Gesichtserkennung:', d); raise SystemExit(0 if ok else 1)" || {
  echo "   OpenCV reparieren …"
  pip uninstall -y opencv-python opencv-python-headless opencv-contrib-python || true
  pip install -e '.[mac,images-mac,web,dev]'
}

echo "==> Prüfen: VideoToolbox-Encoder und libass"
FF="$(brew --prefix ffmpeg-full)/bin/ffmpeg"
"$FF" -hide_banner -encoders | grep -q h264_videotoolbox && echo "   VideoToolbox: ok"
if "$FF" -hide_banner -filters | grep -qw ass; then
  echo "   Untertitel (libass): ok"
else
  echo "   FEHLER: FFmpeg ohne Untertitel-Filter (libass). Bitte melden." >&2
  exit 1
fi

echo "==> Grafik-Engine (Remotion) installieren"
(cd graphics && npm install --no-audit --no-fund)

echo "==> Lokales Sprachmodell für die Regie laden (ca. 5 GB, einmalig)"
brew services start ollama
sleep 3
ollama pull qwen3:8b

mkdir -p library/music
echo
echo "Fertig. Nächste Schritte:"
echo "  1. Musik (mp3/m4a) nach library/music/ legen, optional music.yaml anlegen (Vorlage: music.example.yaml)"
echo "  2. source .venv/bin/activate"
echo "  3. rashid edit /Pfad/zu/deinen/Clips --format both"
echo "Beim ersten Lauf lädt Whisper sein Modell herunter (ca. 1,6 GB, einmalig)."
