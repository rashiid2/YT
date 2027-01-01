#!/usr/bin/env bash
# Startet die Rashid-Web-App automatisch beim Anmelden am Mac (launchd) und hält sie am Laufen.
# Benutzung:  ./scripts/autostart_mac.sh 1234      (1234 = deine PIN)
#             ./scripts/autostart_mac.sh --aus     (Autostart entfernen)
set -euo pipefail
cd "$(dirname "$0")/.."
REPO="$(pwd)"
LABEL="de.rashid.web"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

if [[ "${1:-}" == "--aus" ]]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Autostart entfernt."
  exit 0
fi

PIN="${1:-}"
if [[ -z "$PIN" ]]; then
  echo "Bitte eine PIN angeben, z. B.: ./scripts/autostart_mac.sh 1234"
  exit 1
fi

mkdir -p "$HOME/Library/LaunchAgents" "$REPO/data"
cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/caffeinate</string><string>-i</string>
    <string>$REPO/.venv/bin/rashid</string><string>web</string>
  </array>
  <key>WorkingDirectory</key><string>$REPO</string>
  <key>EnvironmentVariables</key><dict>
    <key>RASHID_PIN</key><string>$PIN</string>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$REPO/data/web.log</string>
  <key>StandardErrorPath</key><string>$REPO/data/web.log</string>
</dict></plist>
PLIST
chmod 600 "$PLIST"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "Rashid läuft jetzt dauerhaft: http://localhost:8765 (Protokoll: data/web.log)"
