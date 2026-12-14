# Rashid – AI Video Editing Agent

Lokaler, kostenloser Videoschnitt-Agent (macOS / Apple Silicon) für YouTube-Longs und Shorts.
Architektur, Tech-Stack und Bau-Phasen: [docs/BAUPLAN.md](docs/BAUPLAN.md).

## Stand: Phase 1 – "Clean Cut + Musik"

- Transkription mit Wort-Zeitstempeln (mlx-whisper auf dem Mac)
- Füllwörter ("ähm", "äh", "hmm" …) und lange Pausen raus; englische Füllwörter wie "bro" bleiben
- Wort-für-Wort-Untertitel im Shorts-Stil (aktuelles Wort gelb, Pop-Effekt)
- Hintergrundmusik aus deiner Bibliothek, wird automatisch leiser, wenn du sprichst
- Export 16:9 (1920×1080) und 9:16 (1080×1920), Hardware-Encoding über VideoToolbox

## Einrichtung (einmalig)

```bash
git clone https://github.com/rashiid2/YT.git rashid && cd rashid
./scripts/setup_mac.sh
```

## Benutzung

```bash
source .venv/bin/activate

# Musik ansehen (Dateien liegen in library/music/)
rashid music

# Clips zu einem YouTube-Video (16:9) schneiden
rashid edit ~/Movies/DJI/clip1.MP4 ~/Movies/DJI/clip2.MP4 --name vlog01

# Andere Musik-Stimmung, zusätzlich 9:16
rashid edit ~/Movies/DJI/ --mood funny --format both

# EDL von Hand angepasst? Neu rendern ohne neue Analyse:
rashid render output/vlog01_long.edl.json
```

Ergebnisse landen in `output/`, Zwischenstände (Audio, Transkripte, Untertitel) in `work/`.

## Musik-Bibliothek

Lege Audiodateien nach `library/music/`. Ohne weitere Angaben gelten sie als Stimmung `nostalgic`.
Mit `library/music/music.yaml` (Vorlage: `music.example.yaml`) kannst du Stimmungen, Intro-Offsets und
Lautstärke pro Track festlegen, z. B. einen Track nur für `hype`.

## Konfiguration

Alle Schwellwerte stehen in `config/default.yaml`. Eigene Werte in `config/local.yaml` eintragen
(überschreibt nur, was drinsteht), z. B.:

```yaml
cutting:
  max_pause: 0.4
captions:
  uppercase: true
```

## Tests

```bash
pytest -q
```
