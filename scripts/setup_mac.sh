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

echo "==> FFmpeg und Python installieren (Homebrew)"
brew install ffmpeg python@3.12

echo "==> Virtuelle Umgebung .venv anlegen"
"$(brew --prefix python@3.12)/bin/python3.12" -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --upgrade pip
pip install -e '.[mac,dev]'

echo "==> Prüfen: VideoToolbox-Encoder und libass"
ffmpeg -hide_banner -encoders | grep -q h264_videotoolbox && echo "   VideoToolbox: ok"
ffmpeg -hide_banner -filters | grep -q " ass " && echo "   Untertitel (libass): ok"

mkdir -p library/music
echo
echo "Fertig. Nächste Schritte:"
echo "  1. Musik (mp3/m4a) nach library/music/ legen, optional music.yaml anlegen (Vorlage: music.example.yaml)"
echo "  2. source .venv/bin/activate"
echo "  3. rashid edit /Pfad/zu/deinen/Clips --format both"
echo "Beim ersten Lauf lädt Whisper sein Modell herunter (ca. 1,6 GB, einmalig)."
