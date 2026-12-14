"""Gesichtsverfolgung (leichtgewichtig): Position des Hauptgesichts über die Zeit.

Ein einziger FFmpeg-Decode pro Clip liefert Graustufen-Frames mit wenigen fps,
OpenCV findet darin das größte Gesicht. Ergebnis wird pro Clip gecacht.
"""

from __future__ import annotations

import json
import statistics
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from .ffmpeg import MediaInfo, _require
from .ingest import clip_id
from .log import get_logger

log = get_logger("faces")

_W = 640  # Analysebreite


@dataclass
class FaceSample:
    t: float
    cx: float  # Mittelpunkt, normiert 0..1
    cy: float
    h: float   # Gesichtshöhe relativ zur Bildhöhe


def _detector():
    try:
        import cv2
    except ImportError as exc:
        raise RuntimeError("OpenCV fehlt: `pip install -e .` erneut ausführen") from exc
    frontal = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    profile = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_profileface.xml")
    return cv2, frontal, profile


def track_faces(info: MediaInfo, work_dir: Path, sample_fps: float = 2.0) -> list[FaceSample]:
    cache = work_dir / f"{clip_id(info.path)}.faces.json"
    if cache.exists():
        return [FaceSample(**s) for s in json.loads(cache.read_text())]

    cv2, frontal, profile = _detector()
    import numpy as np

    sw, sh = info.display_size
    h = int(round(_W * sh / sw / 2) * 2)
    cmd = [_require("ffmpeg"), "-v", "error", "-i", str(info.path), "-map", f"0:v:{info.video_index}",
           "-vf", f"fps={sample_fps},scale={_W}:{h},format=gray", "-f", "rawvideo", "-"]
    log.info("Suche Gesichter in %s …", info.path.name)
    frame_bytes = _W * h
    samples: list[FaceSample] = []
    min_size = (int(h * 0.08), int(h * 0.08))
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        assert proc.stdout is not None
        idx = 0
        while True:
            buf = proc.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            img = np.frombuffer(buf, dtype=np.uint8).reshape(h, _W)
            faces = frontal.detectMultiScale(img, scaleFactor=1.1, minNeighbors=6, minSize=min_size)
            if len(faces) == 0:
                faces = profile.detectMultiScale(img, scaleFactor=1.1, minNeighbors=6, minSize=min_size)
            if len(faces) == 0:
                flipped = cv2.flip(img, 1)
                found = profile.detectMultiScale(flipped, scaleFactor=1.1, minNeighbors=6, minSize=min_size)
                faces = [(_W - x - fw, y, fw, fh) for (x, y, fw, fh) in found]
            if len(faces):
                x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])
                samples.append(FaceSample(t=round(idx / sample_fps, 3), cx=float((x + fw / 2) / _W),
                                          cy=float((y + fh / 2) / h), h=float(fh / h)))
            idx += 1
    if proc.returncode not in (0, None):
        raise RuntimeError(f"Gesichtsanalyse von {info.path.name} fehlgeschlagen")
    log.info("%s: Gesicht in %d von %d Proben gefunden", info.path.name, len(samples), idx)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps([asdict(s) for s in samples]))
    return samples


def face_in_range(samples: list[FaceSample], start: float, end: float) -> FaceSample | None:
    """Median-Gesichtsposition im Zeitraum (robust gegen Ausreißer)."""
    hits = [s for s in samples if start <= s.t <= end]
    if not hits:
        return None
    return FaceSample(t=start, cx=statistics.median(s.cx for s in hits),
                      cy=statistics.median(s.cy for s in hits), h=statistics.median(s.h for s in hits))
