"""Dünne, fehlerresistente Hülle um ffmpeg/ffprobe-Subprozesse."""

from __future__ import annotations

import functools
import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .log import get_logger

log = get_logger("ffmpeg")


class FFmpegError(RuntimeError):
    pass


# Homebrews normales "ffmpeg" ist seit 2025 schlank gebaut – ohne libass, also ohne Untertitel-Filter.
# "ffmpeg-full" hat alles (libass, VideoToolbox) und wird bevorzugt, auch wenn es nicht verlinkt ist.
_PREFERRED_DIRS = ("/opt/homebrew/opt/ffmpeg-full/bin", "/usr/local/opt/ffmpeg-full/bin")
FFMPEG_FIX = "brew install ffmpeg-full   (oder ./scripts/update_mac.sh)"


@functools.cache
def _require(binary: str) -> str:
    import os

    dirs = [d for d in (os.environ.get("RASHID_FFMPEG_DIR"), *_PREFERRED_DIRS) if d]
    for d in dirs:
        cand = Path(d) / binary
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    path = shutil.which(binary)
    if path is None:
        raise FFmpegError(f"'{binary}' nicht gefunden. Auf dem Mac: {FFMPEG_FIX}")
    return path


@functools.cache
def has_filter(name: str) -> bool:
    proc = subprocess.run([_require("ffmpeg"), "-hide_banner", "-filters"], capture_output=True, text=True,
                          errors="replace")
    return any(len(parts) >= 2 and parts[1] == name for parts in (ln.split() for ln in proc.stdout.splitlines()))


def check_subtitles() -> None:
    """Früh abbrechen statt nach 40 Minuten Vorarbeit: Untertitel brauchen den ass-Filter (libass)."""
    if not has_filter("ass"):
        raise FFmpegError(f"Dein FFmpeg ({_require('ffmpeg')}) kann keine Untertitel einbrennen (libass fehlt). "
                          f"Reparatur: {FFMPEG_FIX}")


def run(args: list[str], *, capture: bool = False) -> subprocess.CompletedProcess[str]:
    """Startet ffmpeg/ffprobe; wirft FFmpegError mit dem Ende von stderr bei Fehlern."""
    cmd = [_require(args[0]), *args[1:]]
    log.debug("exec: %s", " ".join(cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-15:])
        raise FFmpegError(f"{args[0]} fehlgeschlagen (Code {proc.returncode}):\n{tail}")
    return proc


@dataclass(frozen=True)
class MediaInfo:
    path: Path
    duration: float
    width: int
    height: int
    fps: float
    rotation: int
    has_audio: bool
    video_index: int  # Index des echten Videostreams (DJI hängt ein MJPEG-Thumbnail an)

    @property
    def display_size(self) -> tuple[int, int]:
        if self.rotation in (90, 270):
            return self.height, self.width
        return self.width, self.height


def _parse_rate(rate: str) -> float:
    num, _, den = rate.partition("/")
    try:
        return float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0


def probe(path: Path) -> MediaInfo:
    proc = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    data = json.loads(proc.stdout)
    streams = data.get("streams", [])
    video = [
        s for s in streams
        if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")
        and s.get("codec_name") not in ("mjpeg", "png")
    ]
    if not video:
        raise FFmpegError(f"Kein Videostream in {path}")
    v = video[0]
    rotation = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rotation = int(abs(float(sd["rotation"]))) % 360
    if "rotate" in v.get("tags", {}):
        rotation = int(v["tags"]["rotate"]) % 360
    v_index = [s for s in streams if s.get("codec_type") == "video"].index(v)
    return MediaInfo(
        path=path,
        duration=float(data["format"].get("duration") or v.get("duration") or 0.0),
        width=int(v["width"]),
        height=int(v["height"]),
        fps=_parse_rate(v.get("avg_frame_rate") or v.get("r_frame_rate") or "0/1"),
        rotation=rotation,
        has_audio=any(s.get("codec_type") == "audio" for s in streams),
        video_index=v_index,
    )


@functools.cache
def available_encoders() -> frozenset[str]:
    proc = run(["ffmpeg", "-hide_banner", "-encoders"])
    names = set()
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and len(parts[0]) == 6:
            names.add(parts[1])
    return frozenset(names)


def probe_audio_duration(path: Path) -> float:
    proc = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)])
    try:
        return float(proc.stdout.strip())
    except ValueError as exc:
        raise FFmpegError(f"Dauer von {path} nicht lesbar") from exc
