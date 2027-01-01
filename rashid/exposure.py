"""Dunkle Einstellungen aufhellen: ein Gamma-Wert pro Abschnitt, aus der gemessenen Helligkeit.

Gemessen wird nur auf Keyframes (schnell, auch bei 4K) und nur in der Bildmitte unten, wo die Person
steht – bei Gegenlicht würde der helle Himmel den Mittelwert sonst verfälschen. Helle und normal
belichtete Abschnitte bleiben unverändert.
"""

from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path

from .config import Look
from .edl import Segment
from .ffmpeg import MediaInfo, _require
from .ingest import clip_id
from .log import get_logger

log = get_logger("exposure")

_W, _H = 32, 18


def measure(info: MediaInfo, work_dir: Path) -> list[tuple[float, float]]:
    """(Zeit, Helligkeit 0–1) pro Keyframe, gecacht."""
    cache = work_dir / f"{clip_id(info.path)}.luma.json"
    if cache.exists():
        return [tuple(x) for x in json.loads(cache.read_text())]
    sw, sh = info.display_size
    # Mitte (60 % Breite), untere 80 % der Höhe; 1 Bild pro Sekunde
    vf = f"fps=1,crop=iw*0.6:ih*0.8:iw*0.2:ih*0.2,scale={_W}:{_H}:flags=area,format=gray"
    cmd = [_require("ffmpeg"), "-v", "error", "-skip_frame", "nokey", "-i", str(info.path),
           "-map", f"0:v:{info.video_index}", "-vf", vf, "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    size = _W * _H
    out = [(float(i), sum(raw[i * size:(i + 1) * size]) / size / 255) for i in range(len(raw) // size)]
    work_dir.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(out))
    return out


def gamma_for(luma: float, target: float, max_gamma: float) -> float:
    """Gamma, das ``luma`` Richtung ``target`` hebt (nur aufhellen, begrenzt)."""
    if luma >= target:
        return 1.0
    return round(min(max_gamma, math.log(max(luma, 0.02)) / math.log(target)), 3)


def plan_exposure(segments: list[Segment], luma: dict[Path, list[tuple[float, float]]], cfg: Look) -> None:
    changed = 0
    for s in segments:
        samples = luma.get(s.source, [])
        inside = [v for t, v in samples if s.src_in - 0.5 <= t <= s.src_out + 0.5]
        if not inside and samples:
            mid = (s.src_in + s.src_out) / 2
            inside = [min(samples, key=lambda x: abs(x[0] - mid))[1]]
        if inside:
            s.gamma = gamma_for(sum(inside) / len(inside), cfg.exposure_target, cfg.max_gamma)
            changed += s.gamma > 1.0
    log.info("%d von %d Abschnitten aufgehellt", changed, len(segments))
