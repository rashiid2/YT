"""Soundeffekte: synthetisch erzeugt (lizenzfrei) oder aus library/sfx/ (eigene überschreiben).

Eigene Dateien einfach als library/sfx/whoosh.wav, pop.wav, click.wav ablegen.
"""

from __future__ import annotations

from pathlib import Path

from .edl import GraphicCue, Segment, SoundCue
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
    "ping": ["-f", "lavfi", "-i",
             "aevalsrc='0.5*(sin(2*PI*1320*t)+0.6*sin(2*PI*1980*t)+0.3*sin(2*PI*2640*t))*exp(-9*t)':s=48000:d=0.6"],
    "shutter": ["-f", "lavfi", "-i", "anoisesrc=color=white:duration=0.14:amplitude=0.8",
                "-af", "highpass=f=1500,volume='if(lt(t,0.03),1,if(lt(t,0.07),0.15,if(lt(t,0.1),0.9,0.1)))':eval=frame,"
                       "afade=t=out:st=0.09:d=0.05"],
    "thump": ["-f", "lavfi", "-i", "aevalsrc='0.9*sin(2*PI*(55+90*exp(-25*t))*t)*exp(-14*t)':s=48000:d=0.3"],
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


def plan_sfx(graphics: list[GraphicCue], user_dir: Path, cache_dir: Path, gain_db: float,
             segments: list[Segment] | None = None, transitions: list[float] | None = None) -> list[SoundCue]:
    """Passende Sounds zu jeder Grafik (Timing wie die Animationen in graphics/src) und zu Zooms."""
    cues: list[SoundCue] = []
    fps = 30

    def add(name: str, t: float, gain: float) -> None:
        cues.append(SoundCue(file=sfx_file(name, user_dir, cache_dir), start=max(0.0, t), gain_db=gain))

    for t in transitions or []:
        add("whoosh", t - 0.25, gain_db + 1)

    # dezenter Bass-Punch bei jedem Reinzoomen
    pos = 0.0
    for seg in segments or []:
        if seg.zoom > 1.0 and pos > 0:
            add("thump", pos, gain_db - 8)
        pos += seg.duration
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
        elif g.kind == "StatCard":
            add("whoosh", g.start - 0.2, gain_db)
            add("ping", g.start + 1.1, gain_db - 1)
        elif g.kind == "Celebration":
            add("whoosh", g.start - 0.2, gain_db)
            for i in range(6):  # Konfetti-Knaller
                add("pop", g.start + 0.03 * i + (0.08 if i % 2 else 0), gain_db - 1 - i)
            add("ping", g.start + 0.25, gain_db)
        elif g.kind == "MapCard" and "progress" in g.props:
            add("whoosh", g.start - 0.2, gain_db)
            add("ping", g.start + 0.6 * g.duration, gain_db - 2)
        elif g.kind == "MapCard":
            frames = round(g.duration * fps)
            has_route = "from" in g.props
            route_end = round(frames * 0.42)
            zoom_start = route_end + 6 if has_route else 10
            add("whoosh", g.start - 0.2, gain_db)
            if has_route:
                add("ping", g.start + (route_end - 4) / fps, gain_db - 2)
                add("whoosh", g.start + zoom_start / fps, gain_db - 4)
            for i, _ in enumerate(g.props.get("pins", [])):
                add("pop", g.start + (zoom_start + 24 + i * 8) / fps, gain_db - 3)
        elif g.kind == "ImageCard":
            add("whoosh", g.start - 0.2, gain_db - 2)
            add("shutter", g.start + 2 / fps, gain_db - 2)
        elif g.kind == "BadgeCard":
            cues.append(SoundCue(file=sfx_file("whoosh", user_dir, cache_dir), start=max(0, g.start - 0.2),
                                 gain_db=gain_db - 3))
    log.info("%d Soundeffekte gesetzt", len(cues))
    return cues
