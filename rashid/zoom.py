"""Zoom-Planer: Punch-ins an Schnitten (kaschiert Jump-Cuts) – zentriert aufs Gesicht.

Regel (Phase 2): Zoomstufe wechselt nach jedem Schnitt zwischen "normal" und
"reingezoomt". Kurze Abschnitte erben die vorige Stufe, damit es nicht flackert.
Ab Phase 3 setzt das LLM zusätzliche Zooms auf Pointen.
"""

from __future__ import annotations

from pathlib import Path

from .config import Zoom
from .edl import Segment
from .faces import FaceSample, face_in_range
from .log import get_logger

log = get_logger("zoom")


def plan_zooms(segments: list[Segment], faces: dict[Path, list[FaceSample]], cfg: Zoom) -> None:
    """Setzt ``zoom``/``focus_*`` direkt in den Segmenten."""
    if not cfg.enabled:
        return
    punched = False  # erster Abschnitt startet normal
    count = 0
    for i, seg in enumerate(segments):
        face = face_in_range(faces.get(seg.source, []), seg.src_in, seg.src_out)
        if face is not None:
            seg.focus_x, seg.focus_y = round(face.cx, 3), round(face.cy, 3)
        if i > 0 and seg.duration >= cfg.min_segment:
            punched = not punched
        seg.push = cfg.push if seg.duration >= cfg.min_segment else 0.0
        if punched:
            level = cfg.punch_in
            if face is not None and face.h * level > cfg.max_face_height:
                level = max(1.0, cfg.max_face_height / face.h)
            seg.zoom = round(level, 3)
            count += seg.zoom > 1.0
        else:
            seg.zoom = 1.0
    log.info("%d von %d Abschnitten mit Punch-in", count, len(segments))
