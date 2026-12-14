"""Musik-Engine (Phase 1): Bibliothek lesen und passende Tracks für ein Video wählen.

Rashid legt Audiodateien nach ``library/music/``. Optional beschreibt
``library/music/music.yaml`` Stimmung und Regeln pro Track (siehe music.example.yaml).
Dateien ohne Eintrag gelten als Stimmung ``default_mood``.
"""

from __future__ import annotations

import random
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from .config import Music
from .edl import MusicCue
from .ffmpeg import probe_audio_duration
from .log import get_logger

log = get_logger("music")

AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus"}


class Track(BaseModel):
    file: Path
    title: str = ""
    moods: list[str] = Field(default_factory=list)
    offset: float = 0.0            # Intro überspringen (Sekunden)
    volume_db: float | None = None  # Track-spezifische Lautstärke
    duration: float = 0.0


def load_library(music_dir: Path, cfg: Music) -> list[Track]:
    if not music_dir.is_dir():
        return []
    meta: dict[str, dict] = {}
    meta_file = music_dir / "music.yaml"
    if meta_file.exists():
        data = yaml.safe_load(meta_file.read_text(encoding="utf-8")) or {}
        for entry in data.get("tracks", []):
            meta[str(entry["file"])] = entry
    tracks = []
    for f in sorted(music_dir.iterdir()):
        if f.suffix.lower() not in AUDIO_EXTS:
            continue
        entry = dict(meta.get(f.name, {}))
        entry["file"] = f
        entry.setdefault("moods", [cfg.default_mood])
        track = Track.model_validate(entry)
        track.duration = probe_audio_duration(f)
        tracks.append(track)
    missing = set(meta) - {t.file.name for t in tracks}
    for name in sorted(missing):
        log.warning("music.yaml nennt '%s', Datei fehlt aber in %s", name, music_dir)
    return tracks


def plan_music(duration: float, tracks: list[Track], mood: str, cfg: Music, seed: str) -> list[MusicCue]:
    """Hängt passende Tracks aneinander, bis das Video abgedeckt ist."""
    pool = [t for t in tracks if mood in t.moods]
    if not pool:
        if tracks:
            log.warning("Kein Track mit Stimmung '%s' – Video bleibt ohne Musik. Verfügbar: %s",
                        mood, sorted({m for t in tracks for m in t.moods}))
        else:
            log.warning("Musikordner ist leer – Video bleibt ohne Musik")
        return []
    rng = random.Random(seed)
    order = pool[:]
    rng.shuffle(order)
    cues: list[MusicCue] = []
    t = 0.0
    i = 0
    while t < duration:
        track = order[i % len(order)]
        usable = track.duration - track.offset
        if usable <= 1:
            log.warning("Track %s ist zu kurz, übersprungen", track.file.name)
            if all(tr.duration - tr.offset <= 1 for tr in order):
                break
            i += 1
            continue
        cues.append(MusicCue(track=track.file, start=round(t, 3), offset=track.offset,
                             volume_db=track.volume_db if track.volume_db is not None else cfg.volume_db))
        log.info("Musik ab %.1f s: %s", t, track.title or track.file.name)
        t += usable
        i += 1
    return cues
