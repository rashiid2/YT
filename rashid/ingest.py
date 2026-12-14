"""Ingest: Clips prüfen, sortieren und Audio für die Analyse extrahieren."""

from __future__ import annotations

import hashlib
from pathlib import Path

from .ffmpeg import MediaInfo, probe, run
from .log import get_logger

log = get_logger("ingest")

VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv"}


def collect_inputs(inputs: list[Path]) -> list[Path]:
    """Dateien und Ordner auflösen; Ordnerinhalte nach Dateiname (= Aufnahmezeit bei DJI/iPhone) sortieren."""
    files: list[Path] = []
    for item in inputs:
        if item.is_dir():
            files.extend(sorted(p for p in item.iterdir() if p.suffix.lower() in VIDEO_EXTS))
        elif item.is_file():
            files.append(item)
        else:
            raise FileNotFoundError(f"Eingabe nicht gefunden: {item}")
    if not files:
        raise ValueError("Keine Videodateien gefunden")
    return files


def clip_id(path: Path) -> str:
    """Stabiler Cache-Schlüssel aus Name, Größe und Änderungszeit."""
    st = path.stat()
    raw = f"{path.resolve()}|{st.st_size}|{int(st.st_mtime)}".encode()
    return f"{path.stem[:40]}-{hashlib.sha1(raw).hexdigest()[:8]}"


def probe_all(files: list[Path]) -> list[MediaInfo]:
    infos = []
    for f in files:
        info = probe(f)
        log.info("%s: %dx%d @ %.2f fps, %.1f s%s", f.name, *info.display_size, info.fps, info.duration,
                 "" if info.has_audio else " (KEIN AUDIO)")
        if not info.has_audio:
            raise ValueError(f"{f.name} hat keine Tonspur – Rashid schneidet anhand der Sprache")
        infos.append(info)
    return infos


def extract_audio(info: MediaInfo, work_dir: Path) -> Path:
    """16-kHz-Mono-WAV für Whisper/Stille-Erkennung (gecacht)."""
    out = work_dir / f"{clip_id(info.path)}.wav"
    if out.exists():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.wav")
    run(["ffmpeg", "-v", "error", "-y", "-i", str(info.path), "-map", "0:a:0", "-vn",
         "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(tmp)])
    tmp.replace(out)
    return out
