# Rashid als App (Web-App)

Die App läuft auf dem MacBook (dort wird geschnitten und gerendert) und ist vom Handy aus
überall erreichbar. Kein Cloud-Server, keine Kosten.

## Starten

```bash
source .venv/bin/activate
RASHID_PIN=1234 rashid web          # einmalig von Hand
./scripts/autostart_mac.sh 1234      # oder: startet automatisch bei jeder Anmeldung
```

Danach im Browser: http://localhost:8765. Unter **System** zeigt die App alle Adressen und prüft,
ob alles bereit ist (FFmpeg, Spracherkennung, Regisseur, Grafiken, Speicherplatz).

## Aktualisieren

```bash
cd rashid
./scripts/update_mac.sh
```

Holt den neuesten Code, bringt die Python-Pakete in Ordnung (inkl. OpenCV-Reparatur) und startet die App neu.
Projekte, Clips, Transkripte, Versionen, Bibliothek und Gedächtnis bleiben erhalten.

## Vom Handy aus, von überall (Tailscale, kostenlos)

1. Tailscale auf dem Mac installieren (https://tailscale.com/download) und anmelden.
2. Tailscale-App aufs iPhone, mit demselben Konto anmelden.
3. In der Rashid-App unter **System** steht die Adresse „Von überall (Tailscale)“, z. B. `http://100.x.y.z:8765`.
4. Diese Adresse in Safari öffnen → Teilen → **Zum Home-Bildschirm**. Fertig, Rashid ist jetzt eine App.

Der Mac muss dafür an sein (Deckel zu ist ok, solange er am Strom hängt und
„Ruhezustand verhindern, wenn Display aus“ in den Energie-Einstellungen aktiv ist; das Autostart-Skript
hält ihn zusätzlich wach, solange Rashid läuft).

## Was die App kann

- **Videos:** Projekt anlegen, Clips hochladen (auch große, Upload setzt nach Funkloch fort). Reihenfolge
  immer nach Aufnahmezeit (DJI-Dateiname, sonst iPhone-Metadaten), doppelte Clips werden erkannt.
  „Video schneiden lassen“ → Transkript → Regie (mit deinen Regeln) → Rendern.
- **Feedback:** Unter jeder Version einfach schreiben, was anders werden soll. Der Regisseur baut die
  nächste Version, erklärt, was er geändert hat, und stellt Rückfragen, wenn etwas unklar ist.
- **Shorts:** Auf der Projektseite „Shorts machen“ antippen. Der Regisseur sucht die Highlights aus den
  Clips und baut 1–5 ganz kurze 9:16-Videos, je mit Post-Text zum Kopieren. Gefällt etwas nicht,
  schreibst du es dazu und startest eine neue Runde. YouTube-Name und Look: `shorts` in `config/default.yaml`.
- **Gedächtnis:** Alle Regeln, die der Agent über deinen Stil weiß. Aus Feedback schlägt er neue Regeln
  vor, die du mit einem Tipp bestätigst oder verwirfst. Gespeichert in `library/brain/regeln.yaml`.
- **Bibliothek:** Musik (mit Stimmungen wie default/hype/song und Notizen), Soundeffekte, Bilder.

## Regisseur

Der Regisseur ist ein Sprachmodell. Standard ist Ollama lokal (`qwen3:8b`). Mit Claude Pro
in `config/local.yaml`:

```yaml
llm:
  backend: claude-cli
```

## Daten

- `data/` – Datenbank, hochgeladene Clips und alle Versionen pro Projekt
- `library/` – Musik, Sounds, Bilder, Gedächtnis (gilt für alle Projekte)
