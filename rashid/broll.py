"""B-Roll: Vollbild-Zwischenschnitte aus eigenen Fotos oder Videoclips.

Fotos bekommen eine langsame Kamerafahrt (Ken Burns), Videos werden auf das
Ausgabeformat zugeschnitten. Jeder Schnipsel wird einmal vorgerendert und gecacht;
der Renderer legt ihn dann zur richtigen Zeit übers Video (Ton läuft weiter).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from .edl import BRollCue
from .ffmpeg import run
from .imagegen import IMAGE_EXTS, _tokens
from .log import get_logger

log = get_logger("broll")

VIDEO_EXTS = {".mp4", ".mov", ".m4v"}


def find_broll(query: str, dirs: list[Path]) -> Path | None:
    """Bester Treffer nach Dateiname in Rashids B-Roll- und Bildordnern (Videos bevorzugt)."""
    q = _tokens(query)
    best, best_score = None, (0, 0)
    for d in dirs:
        if not d.is_dir():
            continue
        for f in d.rglob("*"):
            ext = f.suffix.lower()
            if ext in IMAGE_EXTS or ext in VIDEO_EXTS:
                score = (len(q & _tokens(f.stem)), ext in VIDEO_EXTS)
                if score[0] > 0 and score > best_score:
                    best, best_score = f, score
    return best


def prerender(cue: BRollCue, w: int, h: int, fps: int, cache_dir: Path) -> Path:
    key = hashlib.sha1(f"{cue.file}|{cue.file.stat().st_mtime}|{cue.duration}|{cue.motion}|{w}x{h}|{fps}".encode())
    out = cache_dir / f"broll-{key.hexdigest()[:12]}.mp4"
    if out.exists():
        return out
    cache_dir.mkdir(parents=True, exist_ok=True)
    frames = max(2, round(cue.duration * fps))
    cover = f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2}"
    if cue.file.suffix.lower() in IMAGE_EXTS:
        if cue.motion == "pan":
            zp = (f"zoompan=z='1.15':x='(iw-iw/zoom)*on/{frames}':y='(ih-ih/zoom)/2'"
                  f":d=1:s={w}x{h}:fps={fps}")
        else:  # push: langsam reinfahren
            zp = (f"zoompan=z='1+0.12*on/{frames}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2'"
                  f":d=1:s={w}x{h}:fps={fps}")
        args = ["-loop", "1", "-framerate", str(fps), "-t", f"{cue.duration:.3f}", "-i", str(cue.file),
                "-vf", f"{cover},{zp},format=yuv420p"]
    else:
        args = ["-ss", f"{cue.offset:.3f}", "-t", f"{cue.duration:.3f}", "-i", str(cue.file), "-an",
                "-vf", f"fps={fps},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},format=yuv420p"]
    tmp = out.with_name(out.stem + ".part.mp4")
    log.info("Bereite B-Roll vor: %s (%.1f s)", cue.file.name, cue.duration)
    run(["ffmpeg", "-v", "error", "-y", *args, "-frames:v", str(frames), "-c:v", "libx264", "-crf", "16",
         "-preset", "fast", str(tmp)])
    tmp.replace(out)
    return out
