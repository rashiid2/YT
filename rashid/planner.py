"""Schnitt-Planer (Phase 1, regelbasiert): Füllwörter raus, lange Pausen kürzen.

Ab Phase 3 ergänzt ein lokales LLM diese Entscheidungen (Takes, Zooms, Highlights).
"""

from __future__ import annotations

import re
from pathlib import Path

from .config import Cutting
from .edl import Segment, Word
from .ffmpeg import run
from .log import get_logger

log = get_logger("planner")

_PUNCT = re.compile(r"[^\wäöüß']+", re.IGNORECASE)


def normalize(word: str) -> str:
    return _PUNCT.sub("", word.lower())


def is_filler(word: Word, fillers: set[str]) -> bool:
    return normalize(word.text) in fillers


def plan_from_words(source: Path, words: list[Word], duration: float, cfg: Cutting) -> list[Segment]:
    """Behält Sprache, entfernt Füllwörter und kürzt Pausen > ``max_pause``."""
    fillers = {normalize(f) for f in cfg.filler_words}
    intervals: list[list[float]] = []
    prev_end: float | None = None
    force_cut = False
    removed = 0
    for w in words:
        if is_filler(w, fillers):
            force_cut = True
            removed += 1
            continue
        if prev_end is None or force_cut or (w.start - prev_end) > cfg.max_pause:
            if intervals:
                intervals[-1][1] = prev_end + cfg.pad_after
            intervals.append([w.start - cfg.pad_before, w.end])
        prev_end = w.end
        intervals[-1][1] = w.end
        force_cut = False
    if intervals and prev_end is not None:
        intervals[-1][1] = prev_end + cfg.pad_after
    log.info("%s: %d Füllwörter entfernt", source.name, removed)
    return _finalize(source, intervals, duration, cfg)


def detect_silences(audio: Path, cfg: Cutting) -> list[tuple[float, float]]:
    proc = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(audio), "-af",
                f"silencedetect=noise={cfg.silence_db}dB:d={cfg.silence_min}", "-f", "null", "-"])
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", proc.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", proc.stderr)]
    return list(zip(starts, ends + [float("inf")] * (len(starts) - len(ends))))


def plan_from_silence(source: Path, audio: Path, duration: float, cfg: Cutting) -> list[Segment]:
    """Fallback ohne Transkript: alles außer Stille behalten (keine Füllwort-Erkennung)."""
    intervals: list[list[float]] = []
    cursor = 0.0
    for s_start, s_end in detect_silences(audio, cfg):
        if s_start > cursor:
            intervals.append([cursor - cfg.pad_before, s_start + cfg.pad_after])
        cursor = s_end
    if cursor < duration:
        intervals.append([cursor - cfg.pad_before, duration])
    return _finalize(source, intervals, duration, cfg)


def _finalize(source: Path, intervals: list[list[float]], duration: float, cfg: Cutting) -> list[Segment]:
    segments: list[Segment] = []
    for start, end in intervals:
        start, end = max(0.0, start), min(duration, end)
        if segments and start <= segments[-1].src_out:  # Überlappung durch Padding → zusammenführen
            segments[-1].src_out = max(segments[-1].src_out, end)
            continue
        segments.append(Segment(source=source, src_in=round(start, 3), src_out=round(end, 3)))
    kept = [s for s in segments if s.duration >= cfg.min_segment]
    total = sum(s.duration for s in kept)
    log.info("%s: %.1f s → %.1f s (%d Abschnitte)", source.name, duration, total, len(kept))
    return kept


def map_words_to_output(segments: list[Segment], words_by_source: dict[Path, list[Word]],
                        fillers: list[str]) -> list[Word]:
    """Rechnet Wortzeiten von Quell- auf Ausgabe-Timeline um (für Untertitel)."""
    filler_set = {normalize(f) for f in fillers}
    out: list[Word] = []
    offset = 0.0
    for seg in segments:
        if seg.mute:
            offset += seg.duration
            continue
        for w in words_by_source.get(seg.source, []):
            mid = (w.start + w.end) / 2
            if seg.src_in <= mid <= seg.src_out and not is_filler(w, filler_set):
                start = offset + max(w.start, seg.src_in) - seg.src_in
                end = offset + min(w.end, seg.src_out) - seg.src_in
                out.append(Word(text=w.text, start=round(start, 3), end=round(end, 3), prob=w.prob))
        offset += seg.duration
    return out
