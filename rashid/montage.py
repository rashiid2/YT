"""Musik-Edit (Montage): ein Abschnitt, in dem nur der Song läuft und die Bilder im Takt geschnitten sind.

Regie-Datei::

    "montage": {
      "song": "has to be you",              # Stichwort für den Track in der Musikbibliothek
      "parts": [
        {"talk": true, "clip": "153926", "from": 0, "to": 19.6},          # Redestelle, normal geschnitten
        {"clip": "153926", "from": 44, "to": 60, "beats": 2, "skip": 1.0}, # Highlights im Takt, Ton stumm
        ...
      ]
    }

Redestellen behalten den Originalton (der Song läuft geduckt darunter), Montage-Teile sind
stumm und der Song läuft dort laut. Schnitte der Montage-Teile liegen auf den Beats des Songs.
"""

from __future__ import annotations

from pathlib import Path

from .config import Cutting
from .edl import Segment, Word
from .log import get_logger
from .planner import plan_from_words

log = get_logger("montage")


def song_beats(song: Path) -> list[float]:
    import librosa

    y, sr = librosa.load(str(song), sr=22050, mono=True)
    _, beats = librosa.beat.beat_track(y=y, sr=sr, units="time")
    return [float(b) for b in beats]


def montage_clips(spec: dict) -> set[str]:
    return {str(p.get("clip")) for p in spec.get("parts", []) if p.get("clip")}


def build(spec: dict, files: list[Path], durations: dict[Path, float], words_by_source: dict[Path, list[Word]],
          cutting: Cutting, beats: list[float], song_offset: float, fps: int) -> list[Segment]:
    """Erzeugt die Segmente des Abschnitts (Zeit relativ zum Abschnittsbeginn = Songstart)."""
    out: list[Segment] = []
    frames = 0  # Abschnittsposition in Frames (Renderer rastet auf Frames ein)

    def src_of(clip: str) -> Path | None:
        return next((f for f in files if clip in f.name), None)

    for part in spec.get("parts", []):
        src = src_of(str(part.get("clip", "")))
        if src is None:
            log.warning("Montage: kein Clip passt zu %r", part.get("clip"))
            continue
        a, b = float(part.get("from", 0)), float(part.get("to", durations.get(src, 0)))
        if part.get("talk"):
            for seg in plan_from_words(src, words_by_source.get(src, []), durations.get(src, b), cutting):
                lo, hi = max(seg.src_in, a), min(seg.src_out, b)
                if hi - lo < 0.1:
                    continue
                f_in, f_out = round(lo * fps), round(hi * fps)
                out.append(Segment(source=src, src_in=f_in / fps, src_out=f_out / fps, group="montage"))
                frames += f_out - f_in
            continue
        n_beats = max(1, int(part.get("beats", 2)))
        skip = float(part.get("skip", 0.0))
        pos = a
        while True:
            now = song_offset + frames / fps
            k = next((i for i, t in enumerate(beats) if t > now + 0.25), None)
            if k is None:
                break
            k = min(len(beats) - 1, k + n_beats - 1)
            dur_frames = round((beats[k] - song_offset) * fps) - frames
            if dur_frames < 4 or pos + dur_frames / fps > b + 1e-6:
                break
            f_in = round(pos * fps)
            out.append(Segment(source=src, src_in=f_in / fps, src_out=(f_in + dur_frames) / fps,
                               mute=True, group="montage"))
            frames += dur_frames
            pos = (f_in + dur_frames) / fps + skip
    log.info("Musik-Edit: %d Schnitte, %.1f s", len(out), frames / fps)
    return out


def splice(segments: list[Segment], section: list[Segment], clips: set[str]) -> list[Segment]:
    """Ersetzt alle Segmente der Montage-Clips durch den Abschnitt (an der Stelle des ersten)."""
    def is_m(s: Segment) -> bool:
        return any(c in s.source.name for c in clips)

    idx = next((i for i, s in enumerate(segments) if is_m(s)), len(segments))
    rest = [s for s in segments if not is_m(s)]
    before = [s for s in segments[:idx] if not is_m(s)]
    return before + section + rest[len(before):]


def section_span(segments: list[Segment]) -> tuple[float, float] | None:
    pos, start, end = 0.0, None, None
    for s in segments:
        if s.group == "montage":
            start = pos if start is None else start
            end = pos + s.duration
        pos += s.duration
    return (start, end) if start is not None else None
