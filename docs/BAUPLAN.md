# Rashid – Bauplan (v1, 2026-12-14)

Autonomer Videoschnitt-Agent für Rashids YouTube-Longs (1–2/Woche) und Shorts/TikToks (deutlich mehr).
Läuft komplett **lokal und kostenlos** auf einem **MacBook Air M4**. Bezahlte Optionen werden nur als
Vorschau-Ergebnisse gezeigt, nie stillschweigend genutzt.

---

## 1. Anforderungen (aus Rashids Antworten)

| Thema | Vorgabe |
|---|---|
| Rohmaterial | Angeschnittene Clips von DJI Osmo Pocket 3 und iPhone 16 Pro |
| Sprache | Deutsch, mit englischen Füllwörtern ("bro", "i guess", "maybe") |
| Formate | Long 16:9, Short 9:16, plus automatisches **Long → Short**-Clipping |
| Priorität #1 | **Nostalgische Hintergrundmusik** (Anime-OSTs etc.), passend zur Stimmung |
| Außerdem | Zooms, Animationen, Untertitel, Pausen/"ähm"/"hmm" raus, Grafiken & Bilder (eigene + generierte) |
| B-Roll | Teils eigene, Rest sucht der Agent – **vorher zur Freigabe zeigen** |
| Hardware | MacBook Air M4 → Apple Silicon, VideoToolbox-Encoding, MLX für KI-Modelle |
| Kosten | Alles kostenlos/lokal |
| Automatisierung | Agent macht das meiste selbst; Mensch gibt nur an Review-Punkten frei |
| Stilreferenz | https://youtu.be/ZeBwqY993hQ (+ 2 TikToks, Links fehlen noch) |

---

## 1b. Update 2026-12-14: Fokus & Stil

- **Fokus: 16:9-Longform für YouTube.** Shorts/9:16 und Long→Short kommen erst ganz am Ende.
- **Stil aus den beiden TikTok-Referenzen** (Screenshots im Projekt):
  - Untertitel: Großbuchstaben, klein am unteren Rand, aktuelles Wort farbig (rot), kommende Wörter gedimmt ✅ umgesetzt
  - Motion-Graphics-Karten im "Liquid Glass"-Look: Listen (Pipeline-Schritte), Balkendiagramme, Timeline-Karten
  - Kleine Bildkarten neben dem Kopf, Prompt-/Chat-Fenster mit Tipp-Animation
  - Kinetic Typography: große Wörter ("GOES OUT") neben der Person
  - Split-Layouts: Video als abgerundete Karte links, Text rechts auf dunkelblauem Verlauf
- Konsequenz für den Renderer: Diese Grafiken werden mit **Remotion** (React → Video, für Einzelpersonen
  kostenlos) als transparente Overlays gerendert und von FFmpeg über das Video gelegt. ASS bleibt für Untertitel.

## 2. Pipeline-Überblick

```
 Rohclips ──► [1 Ingest] ──► [2 Transkript & Analyse] ──► [3 Schnitt-Planer (LLM)] ──► EDL (JSON)
                                                                │
          Musik-Bibliothek ─► [4 Musik-Engine] ─────────────────┤
          Bilder/B-Roll   ─► [5 Asset-Engine] ──► Review ───────┤
                                                                ▼
                                   [6 Renderer (FFmpeg + ASS + VideoToolbox)]
                                                                │
                                         16:9 Long ◄────────────┼────────────► 9:16 Shorts
```

Kernidee: **Die EDL (Edit Decision List) ist der zentrale Vertrag.** Alle Analyse-Module schreiben in die
EDL, der Renderer liest nur die EDL. Dadurch kann man jeden Schritt einzeln testen, die EDL von Hand
korrigieren und neu rendern, ohne neu zu analysieren.

---

## 3. Module im Detail

### 3.1 Ingest
- `ffprobe` liest Codec, FPS, Auflösung, Farbraum, Rotation, Aufnahmezeit.
- **Normalisierung** (wichtig für genau diese Kameras):
  - iPhone 16 Pro nimmt oft **HDR (Dolby Vision/HLG) und variable Framerate** auf → Tone-Mapping nach SDR
    (`zscale`/`tonemap`) und Umwandlung auf konstante FPS, sonst laufen Ton und Bild beim Schneiden auseinander.
  - DJI Osmo Pocket 3: ggf. **D-Log M** (flaches Farbprofil) → LUT anwenden; sonst nur FPS/Format angleichen.
- Erzeugt pro Clip einen leichten **Proxy** (720p, Intra-Frames) für schnelle Analyse und Vorschau.
- Clips werden nach Aufnahmezeit sortiert und zu einer Timeline verbunden.

### 3.2 Transkription & Analyse
- **mlx-whisper** (`large-v3-turbo`, läuft nativ auf Apple Silicon) mit **Wort-Zeitstempeln**.
- `language="de"` + Initial-Prompt mit typischen Füllwörtern ("ähm, äh, hmm, bro, i guess, maybe …"),
  damit Whisper Füllwörter **mittranskribiert** statt sie wegzuglätten.
- **Silero-VAD** für exakte Sprechpausen (genauer als Whisper allein).
- Gesichtserkennung (Apple Vision bzw. MediaPipe) auf Proxy-Frames → Gesichtsposition pro Sekunde
  für Zooms und 9:16-Reframing.
- Audio-Energie/Lautstärke-Kurve für Betonungen.

### 3.3 Schnitt-Planer (LLM)
Zwei Stufen:
1. **Regelbasiert (schnell, deterministisch):** Pausen > X ms kürzen, Füllwörter aus konfigurierbarer Liste
   ("ähm", "äh", "hmm" …) entfernen. *Englische Wörter wie "bro" bleiben standardmäßig drin* – die gehören
   zu Rashids Stil. Weiche Schnitte (kurze Audio-Crossfades), damit nichts abgehackt klingt.
2. **LLM (lokal via Ollama, z. B. Qwen3 oder Gemma 3):** bekommt das Transkript und entscheidet:
   - Versprecher/Wiederholungen ("Takes") → besten Take behalten
   - Stellen für **Zooms** (Pointe, Betonung, Witz)
   - Stellen für **Grafiken/Bilder/B-Roll** inkl. Suchbegriff/Bildprompt
   - **Stimmung pro Abschnitt** (nostalgisch, lustig, ernst, hype) → steuert die Musikwahl
   - Bei Long→Short: die besten 30–60-Sekunden-Abschnitte mit starkem Hook
- Ausgabe: valides JSON nach festem Schema (wird geprüft, bei Fehler automatisch nachgefragt).

### 3.4 Musik-Engine (Priorität #1)
- Rashid legt seine Lieblings-OSTs in einen Ordner `library/music/`.
- Einmalige Indizierung mit `librosa`: BPM, Energie, Tonart, Länge; Stimmung per Tag-Datei
  oder Dateinamen ("nostalgic", "sad", "hype", "chill").
- Agent wählt pro Abschnitt passende Tracks, startet an musikalisch sinnvollen Stellen und
  setzt Wechsel möglichst auf Beats/Schnitte.
- **Automatisches Ducking:** Musik wird leiser, wenn Rashid spricht (`sidechaincompress`), in Pausen wieder lauter.
- Lautheit nach Plattform-Norm (≈ -14 LUFS) mit `loudnorm`.
- Hinweis: Bei YouTube kann Content ID Videos mit Anime-OSTs claimen (Einnahmen gehen dann an den
  Rechteinhaber). Für den Anfang okay, wie besprochen – der Agent protokolliert aber pro Video die
  verwendeten Tracks, damit man das später nachvollziehen kann.

### 3.5 Asset-Engine (Bilder, Grafiken, B-Roll)
- **Eigene Bilder & B-Roll:** Ordner `library/images/` und `library/broll/`. Werden mit einem
  CLIP-Modell indiziert (Bild → Vektor). Der Agent sucht per Text ("Ramen", "Tokyo bei Nacht") die passendsten.
- **Generierte Bilder:** lokal mit **FLUX.1-schnell über mflux (MLX)**, kostenlos. Auf dem M4 Air
  ca. 30–90 s pro Bild – deshalb nachts/im Hintergrund als Batch.
- **Fehlende B-Roll:** kostenlose Stock-APIs (Pexels/Pixabay, kostenloser API-Key).
- **Grafiken:** Text-Karten, Emoji/Sticker, Pfeile, Lower-Thirds aus eigenen Templates.
- **Review-Schritt:** Agent erzeugt eine lokale Vorschau-Seite (Kontaktbogen) mit allen B-Roll- und
  Bildvorschlägen pro Stelle → Rashid klickt "ok", "anderes" oder "weglassen". Erst dann wird gerendert.

### 3.6 Renderer
- **FFmpeg `filter_complex`** in einem Durchlauf: Schnitte, Zooms, Overlays, Musik-Mix.
- **Encoding mit VideoToolbox** (`hevc_videotoolbox` / `h264_videotoolbox`) → Hardware-Beschleunigung des M4.
- **Untertitel als ASS** (libass): Wort-für-Wort-Highlight im Shorts-Stil, große fette Schrift,
  Emoji möglich, sehr schnell zu rendern.
- **Zooms:** sanfte Punch-ins (z. B. 100 % → 115 %) per Crop/Scale-Expressions, zentriert aufs Gesicht.
- **9:16-Reframing:** Crop-Fenster folgt geglättet dem Gesicht.
- Später optional **Remotion** (React-Videos, für Einzelpersonen kostenlos) für aufwendigere
  Animationen – erst wenn ASS + FFmpeg nicht mehr reichen.

### 3.7 Export
- Long: 16:9, 4K oder 1080p. Shorts: 1080×1920, max. 60 s (bzw. Plattform-Limit).
- Zusätzlich: SRT-Datei, Kapitelmarken-Vorschlag, Titel-/Beschreibungs-Vorschlag, Thumbnail-Kandidaten
  (Standbilder mit Gesicht + Ausdruck).

---

## 4. Tech-Stack (alles kostenlos)

| Zweck | Tool |
|---|---|
| Sprache/CLI | Python 3.12, `typer` (CLI), `pydantic` (Config & EDL-Schema) |
| Video/Audio | FFmpeg 7 (Homebrew) mit VideoToolbox, libass |
| Transkription | `mlx-whisper` (large-v3-turbo) |
| Pausen | `silero-vad` |
| LLM | Ollama (lokal), z. B. Qwen3 8B/14B oder Gemma 3 12B – je nach RAM |
| Musik-Analyse | `librosa` |
| Gesichter | Apple Vision (`pyobjc`) oder MediaPipe |
| Bilder generieren | `mflux` (FLUX.1-schnell auf MLX) |
| Bildsuche | CLIP (`open_clip` bzw. MLX-Variante) |
| Stock-B-Roll | Pexels / Pixabay API |
| Review-UI | Kleine lokale Web-Seite (FastAPI + HTML) |

**Bezahlte Vorschau-Optionen** (werden nur als Beispiel-Ergebnis gezeigt): Claude API für bessere
Schnittentscheidungen und Hooks, KI-Video-B-Roll (z. B. Kling/Runway), bessere Bildmodelle.

---

## 5. Repo-Struktur

```
rashid/
  cli.py              # `rashid edit`, `rashid short`, `rashid index-music` …
  config.py           # lädt config/*.yaml
  logging.py
  ingest/             # probe, normalize, proxy
  analysis/           # transcribe, vad, faces, energy
  planner/            # rules.py, llm.py, prompts/
  music/              # index, select, mix
  assets/             # images, broll, generate, review
  render/             # ffmpeg_graph.py, subtitles_ass.py, reframe.py
  edl/                # schema.py (pydantic), io.py
config/
  default.yaml        # Schwellwerte, Stile, Füllwortliste, Encoder
  styles/             # Untertitel- und Grafik-Stile
library/              # Musik, Bilder, B-Roll (nicht im Git)
tests/
docs/
```

### EDL-Beispiel (vereinfacht)
```json
{
  "format": "short_9x16",
  "segments": [
    {"src": "clip_003.mp4", "in": 12.40, "out": 18.95,
     "zoom": {"at": 16.2, "scale": 1.15},
     "overlays": [{"type": "image", "asset": "img/ramen.png", "at": 14.0, "dur": 1.5}]}
  ],
  "captions": {"style": "bold_pop", "source": "transcript.json"},
  "music": [{"track": "music/naruto_sadness.mp3", "start": 0.0, "duck_db": -14}]
}
```

---

## 6. Bau-Phasen

Jede Phase liefert etwas, das Rashid sofort benutzen kann.

| Phase | Ergebnis | Inhalt |
|---|---|---|
| **0 – Fundament** | Projekt läuft auf dem Mac | Repo-Skelett, Config, Logging, CLI, `setup.sh` (Homebrew, FFmpeg, Python-Pakete) |
| **1 – MVP "Clean Cut + Musik"** | Erstes fertiges Video | Ingest, Transkription, Pausen/Füllwörter raus, Wort-Untertitel, **Hintergrundmusik mit Ducking**, Export 16:9 + 9:16 (Mitte-Crop) |
| **2 – Dynamik** | Wirkt "edited" | Gesichtserkennung, Zooms an Betonungen, 9:16 folgt dem Gesicht, Sound-Effekte (Whoosh/Pop) |
| **3 – Long → Short** | Shorts aus jedem Long | LLM findet Highlights mit Hook, schneidet 30–60-s-Shorts automatisch |
| **4 – Bilder & Grafiken** | Visuelle Ebene | Eigene Bilder indizieren, Bilder lokal generieren, Text-Karten/Sticker |
| **5 – B-Roll + Review** | Freigabe-Workflow | B-Roll-Suche (eigene + Stock), Vorschau-Seite zum Freigeben |
| **6 – Autopilot** | Kaum noch Handarbeit | Watch-Folder (Clips reinwerfen → Entwurf fertig), Stil-Presets, Batch-Shorts |

---

## 7. Offene Fragen an Rashid (beantwortet 2026-12-14: 16 GB RAM, kein D-Log, kein HDR)

1. **Wie viel Arbeitsspeicher hat das MacBook Air M4?** (16, 24 oder 32 GB) – entscheidet, welches lokale
   LLM und Bildmodell flüssig laufen.
2. **Filmst du auf der Osmo Pocket 3 in D-Log M oder normal? Und ist auf dem iPhone HDR an?**
3. **Die 2 TikTok-Links** fehlen in der Nachricht – bitte nochmal schicken.
4. **Testmaterial:** 1–2 kurze Rohclips + 3–5 Lieblings-OSTs, damit Phase 1 direkt mit echtem Material getestet wird.
