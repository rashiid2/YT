"""Musik-Engine (Phase 1): Bibliothek lesen und passende Tracks für ein Video wählen.

Rashid legt Audiodateien nach ``library/music/``. Optional beschreibt
``library/music/music.yaml`` Stimmung und Regeln pro Track (siehe music.example.yaml).
Dateien ohne Eintrag gelten als Stimmung ``default_mood``.
"""

from __future__ import annotations

import json
import random
import re
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from .config import Music
from .edl import MusicCue
from .ffmpeg import probe_audio_duration, run
from .log import get_logger

log = get_logger("music")

AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus"}


class Track(BaseModel):
    file: Path
    title: str = ""
    moods: list[str] = Field(default_factory=list)
    offset: float = 0.0            # Intro überspringen (Sekunden)
    gain_db: float = 0.0           # Feinjustierung relativ zur automatischen Lautstärke
    duration: float = 0.0
    lufs: float = -16.0            # gemessene Lautheit (EBU R128)

    def volume_db(self, cfg: Music) -> float:
        """Gain, der den Track auf (Stimme + relative_db) LUFS bringt."""
        return round(cfg.voice_lufs + cfg.relative_db - self.lufs + self.gain_db, 2)


_CACHE_NAME = ".rashid_music_index.json"


def measure_lufs(path: Path) -> float:
    proc = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0",
                "-af", "ebur128", "-f", "null", "-"])
    found = re.findall(r"I:\s+(-?[\d.]+) LUFS", proc.stderr)
    if not found:
        raise RuntimeError(f"Lautheit von {path.name} nicht messbar")
    return float(found[-1])


def _analyze(f: Path, cache: dict) -> tuple[float, float]:
    st = f.stat()
    key = f"{f.name}|{st.st_size}|{int(st.st_mtime)}"
    if key not in cache:
        log.info("Analysiere %s …", f.name)
        cache[key] = {"duration": probe_audio_duration(f), "lufs": measure_lufs(f)}
    return cache[key]["duration"], cache[key]["lufs"]


def load_library(music_dir: Path, cfg: Music) -> list[Track]:
    if not music_dir.is_dir():
        return []
    meta: dict[str, dict] = {}
    meta_file = music_dir / "music.yaml"
    if meta_file.exists():
        data = yaml.safe_load(meta_file.read_text(encoding="utf-8")) or {}
        for entry in data.get("tracks", []):
            meta[str(entry["file"])] = entry
    cache_file = music_dir / _CACHE_NAME
    cache = json.loads(cache_file.read_text()) if cache_file.exists() else {}
    tracks = []
    for f in sorted(music_dir.iterdir()):
        if f.suffix.lower() not in AUDIO_EXTS:
            continue
        entry = dict(meta.get(f.name, {}))
        entry["file"] = f
        entry.setdefault("moods", [cfg.default_mood])
        track = Track.model_validate(entry)
        track.duration, track.lufs = _analyze(f, cache)
        tracks.append(track)
    try:
        cache_file.write_text(json.dumps(cache, indent=1))
    except OSError as exc:  # Ordner schreibgeschützt → nur kein Cache
        log.debug("Musik-Cache nicht schreibbar: %s", exc)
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
                             volume_db=track.volume_db(cfg)))
        log.info("Musik ab %.1f s: %s", t, track.title or track.file.name)
        t += usable
        i += 1
    return cues


def find_track(tracks: list[Track], query: str) -> Track | None:
    """Track per Stichwort im Titel oder Dateinamen, z. B. "mii maker"."""
    q = query.lower().split()
    for t in tracks:
        hay = f"{t.title} {t.file.stem}".lower().replace("_", " ")
        if q and all(w in hay for w in q):
            return t
    return None


def plan_sections(total: float, tracks: list[Track], sections: list[tuple[float, str]], default_mood: str,
                  cfg: Music, seed: str) -> list[MusicCue]:
    """Musik abschnittsweise: bis zum ersten Wechsel Standard-Stimmung, danach der genannte Track.

    ``sections`` = [(Startzeit, Track-Stichwort oder Stimmung), ...]
    """
    bounds = [(0.0, None)] + sorted((max(0.0, a), q) for a, q in sections if a < total)
    cues: list[MusicCue] = []
    for k, (start, query) in enumerate(bounds):
        end = bounds[k + 1][0] if k + 1 < len(bounds) else total
        if end - start < 1.0:
            continue
        track = find_track(tracks, query) if query else None
        if track is not None:
            sub = plan_music(end - start, [track.model_copy(update={"moods": ["_x"]})], "_x", cfg, seed)
            log.info("Musikwechsel ab %.1f s: %s", start, track.title or track.file.name)
        else:
            sub = plan_music(end - start, tracks, query or default_mood, cfg, seed)
        for c in sub:
            cues.append(c.model_copy(update={"start": round(c.start + start, 3),
                                             "end": round(end, 3) if k + 1 < len(bounds) else None}))
    return cues
