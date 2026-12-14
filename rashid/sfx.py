"""Soundeffekte: synthetisch erzeugt (lizenzfrei) oder aus library/sfx/ (eigene überschreiben).

Eigene Dateien einfach als library/sfx/whoosh.wav, pop.wav, click.wav ablegen.
"""

from __future__ import annotations

from pathlib import Path

from .edl import GraphicCue, SoundCue
from .ffmpeg import run
from .log import get_logger

log = get_logger("sfx")

# Synthese-Rezepte (FFmpeg-Lavfi), kurz und dezent
_RECIPES: dict[str, list[str]] = {
    "whoosh": ["-f", "lavfi", "-i", "anoisesrc=color=pink:duration=0.55:amplitude=0.9",
               "-af", "highpass=f=400,lowpass=f=5000,bandpass=f=1800:width_type=o:w=2,"
                      "afade=t=in:d=0.3:curve=exp,afade=t=out:st=0.3:d=0.25:curve=qsin,volume=6dB"],
    "pop": ["-f", "lavfi", "-i",
            "aevalsrc='0.9*sin(2*PI*(260+700*exp(-35*t))*t)*exp(-22*t)':s=48000:d=0.16"],
    "click": ["-f", "lavfi", "-i", "aevalsrc='0.6*sin(2*PI*2400*t)*exp(-140*t)':s=48000:d=0.05"],
}


def sfx_file(name: str, user_dir: Path, cache_dir: Path) -> Path:
    for ext in (".wav", ".mp3", ".m4a"):
        own = user_dir / f"{name}{ext}"
        if own.exists():
            return own
    out = cache_dir / f"{name}.wav"
    if not out.exists():
        cache_dir.mkdir(parents=True, exist_ok=True)
        run(["ffmpeg", "-v", "error", "-y", *_RECIPES[name], "-ac", "2", "-ar", "48000", str(out)])
    return out


def plan_sfx(graphics: list[GraphicCue], user_dir: Path, cache_dir: Path, gain_db: float) -> list[SoundCue]:
    """Passende Sounds zu jeder Grafik (Timing wie die Animationen in graphics/src)."""
    cues: list[SoundCue] = []
    fps = 30
    for g in graphics:
        if g.kind == "KineticText":
            for i, _ in enumerate(g.props.get("words", [])):
                cues.append(SoundCue(file=sfx_file("pop", user_dir, cache_dir), start=g.start + i * 4 / fps,
                                     gain_db=gain_db - 2))
        elif g.kind == "ListCard":
            cues.append(SoundCue(file=sfx_file("whoosh", user_dir, cache_dir), start=max(0, g.start - 0.2),
                                 gain_db=gain_db))
            items = g.props.get("items", [])
            frames = round(g.duration * fps)
            stagger = max(4, min(12, (frames // 2) // max(1, len(items))))
            for i, _ in enumerate(items):
                cues.append(SoundCue(file=sfx_file("click", user_dir, cache_dir),
                                     start=g.start + (6 + i * stagger) / fps, gain_db=gain_db - 4))
        elif g.kind == "BadgeCard":
            cues.append(SoundCue(file=sfx_file("whoosh", user_dir, cache_dir), start=max(0, g.start - 0.2),
                                 gain_db=gain_db - 3))
    log.info("%d Soundeffekte gesetzt", len(cues))
    return cues
