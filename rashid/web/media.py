"""Hilfen für hochgeladene Clips: Fingerabdruck (Duplikate), Aufnahmezeit, Vorschaubild."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from ..ffmpeg import FFmpegError, probe, run
from ..log import get_logger

log = get_logger("web.media")

_DJI = re.compile(r"dji_mimo_(\d{8})_(\d{6})_", re.IGNORECASE)
_GENERIC = re.compile(r"(20\d{6})[_-](\d{6})")
_CHUNK = 4 * 1024 * 1024


def fingerprint(path: Path) -> str:
    """Schneller Inhalts-Fingerabdruck (Größe + Anfang + Ende), erkennt „clip 2.MP4“-Doppel."""
    size = path.stat().st_size
    h = hashlib.sha1(str(size).encode())
    with path.open("rb") as fh:
        h.update(fh.read(_CHUNK))
        if size > _CHUNK:
            fh.seek(max(0, size - _CHUNK))
            h.update(fh.read(_CHUNK))
    return h.hexdigest()


def _creation_time(path: Path) -> str | None:
    """Aufnahmezeit aus den Metadaten (iPhone: com.apple.quicktime.creationdate)."""
    try:
        from ..ffmpeg import _require

        proc = subprocess.run([_require("ffprobe"), "-v", "error", "-print_format", "json", "-show_format", str(path)],
                              capture_output=True, text=True, timeout=30)
        tags = json.loads(proc.stdout or "{}").get("format", {}).get("tags", {})
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    for key in ("com.apple.quicktime.creationdate", "creation_time"):
        val = tags.get(key)
        if val:
            try:
                return datetime.fromisoformat(val.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
            except ValueError:
                continue
    return None


def recorded_at(path: Path, original_name: str, last_modified_ms: float | None = None) -> tuple[str, str]:
    """(Zeitstempel, Quelle) – Reihenfolge der Clips im Video.

    Vorrang: DJI-Dateiname (Ortszeit, so hat Rashid es bisher sortiert) → anderer Zeitstempel im
    Namen → Metadaten der Datei → Änderungsdatum aus dem Browser → jetzt.
    """
    for pattern, source in ((_DJI, "dateiname"), (_GENERIC, "dateiname")):
        m = pattern.search(original_name)
        if m:
            try:
                ts = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
                return ts.isoformat(), source
            except ValueError:
                pass
    meta = _creation_time(path)
    if meta:
        # Metadaten sind UTC → in lokale Zeit wandeln, damit sie mit DJI-Namen (Ortszeit) vergleichbar sind
        local = datetime.fromisoformat(meta).astimezone().replace(tzinfo=None)
        return local.isoformat(timespec="seconds"), "metadaten"
    if last_modified_ms:
        ts = datetime.fromtimestamp(last_modified_ms / 1000)
        return ts.isoformat(timespec="seconds"), "dateidatum"
    return datetime.now().isoformat(timespec="seconds"), "upload"


def describe(path: Path) -> dict:
    try:
        info = probe(path)
    except FFmpegError as exc:
        raise ValueError(f"{path.name} ist kein lesbares Video: {exc}") from exc
    w, h = info.display_size
    return {"duration": round(info.duration, 2), "width": w, "height": h, "has_audio": info.has_audio,
            "video_index": info.video_index}


def thumbnail(video: Path, out: Path, at: float = 1.0) -> Path | None:
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        run(["ffmpeg", "-v", "error", "-y", "-ss", f"{at:.2f}", "-i", str(video), "-map", "0:V:0",
             "-frames:v", "1", "-vf", "scale=360:-2", "-q:v", "5", str(out)])
        return out
    except FFmpegError as exc:
        log.warning("Kein Vorschaubild für %s: %s", video.name, exc)
        return None
