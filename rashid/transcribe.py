"""Transkription mit Wort-Zeitstempeln (lokal, kostenlos).

Backends:
- ``mlx``: mlx-whisper, nativ auf Apple Silicon (M1–M4) – Standard auf dem Mac.
- ``faster-whisper``: CPU-Fallback auf jeder Plattform.
"""

from __future__ import annotations

import json
import platform
from pathlib import Path

from .config import Transcription
from .edl import Word
from .log import get_logger
from .vocab import apply_corrections, build_prompt

log = get_logger("transcribe")


class TranscriptionUnavailable(RuntimeError):
    pass


def _pick_backend(cfg: Transcription) -> str:
    if cfg.backend != "auto":
        return cfg.backend
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        try:
            import mlx_whisper  # noqa: F401
            return "mlx"
        except ImportError:
            log.warning("mlx-whisper nicht installiert – versuche faster-whisper (langsamer)")
    return "faster-whisper"


def _transcribe_mlx(audio: Path, cfg: Transcription) -> list[Word]:
    import mlx_whisper

    result = mlx_whisper.transcribe(
        str(audio),
        path_or_hf_repo=cfg.mlx_model,
        language=cfg.language,
        word_timestamps=True,
        initial_prompt=build_prompt(cfg.initial_prompt, cfg.vocabulary) or None,
        condition_on_previous_text=False,
    )
    return [
        Word(text=w["word"].strip(), start=float(w["start"]), end=float(w["end"]),
             prob=float(w.get("probability", 1.0)))
        for seg in result.get("segments", []) for w in seg.get("words", [])
        if w["word"].strip()
    ]


def _load_wav(audio: Path):
    """16-kHz-Mono-WAV als float32-Array (umgeht PyAV-Versionsprobleme in faster-whisper)."""
    import wave

    import numpy as np

    with wave.open(str(audio), "rb") as wf:
        if wf.getframerate() != 16000 or wf.getnchannels() != 1 or wf.getsampwidth() != 2:
            raise ValueError(f"{audio} ist kein 16-kHz-Mono-PCM16-WAV")
        pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
    return pcm.astype(np.float32) / 32768.0


def _transcribe_faster_whisper(audio: Path, cfg: Transcription) -> list[Word]:
    from faster_whisper import WhisperModel

    model = WhisperModel(cfg.faster_whisper_model, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(
        _load_wav(audio),
        language=cfg.language,
        word_timestamps=True,
        initial_prompt=build_prompt(cfg.initial_prompt, cfg.vocabulary) or None,
        condition_on_previous_text=False,
    )
    return [
        Word(text=w.word.strip(), start=float(w.start), end=float(w.end), prob=float(w.probability))
        for seg in segments for w in (seg.words or []) if w.word.strip()
    ]


def transcribe(audio: Path, cfg: Transcription, cache: Path) -> list[Word]:
    """Transkribiert ``audio`` und cacht das Ergebnis als JSON unter ``cache``."""
    if cache.exists():
        log.info("Transkript aus Cache: %s", cache.name)
        words = [Word.model_validate(w) for w in json.loads(cache.read_text(encoding="utf-8"))]
        return apply_corrections(words, cfg.corrections)

    backend = _pick_backend(cfg)
    log.info("Transkribiere %s mit %s …", audio.name, backend)
    try:
        words = _transcribe_mlx(audio, cfg) if backend == "mlx" else _transcribe_faster_whisper(audio, cfg)
    except ImportError as exc:
        raise TranscriptionUnavailable(
            "Kein Whisper-Backend installiert. Auf dem Mac: `pip install -e '.[mac]'`"
        ) from exc
    log.info("%d Wörter erkannt", len(words))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps([w.model_dump() for w in words], ensure_ascii=False, indent=1), encoding="utf-8")
    return apply_corrections(words, cfg.corrections)
