"""Inhaltliche Kürzung: ganze Sätze aus dem Video entfernen.

Die Regie-Datei kann unter ``"cut"`` Satznummern (wie im Transkript ``[n]``) nennen,
z. B. ``"cut": [5, 7, "19-20"]``. Die Sätze werden aus der Ausgabe-Timeline
herausgeschnitten; alle übrigen Sätze behalten ihre Nummer, damit Grafiken und
Untertitel in derselben Regie-Datei weiter auf die gleichen Sätze zeigen.
"""

from __future__ import annotations

from .director import Sentence
from .edl import Segment, Word
from .log import get_logger

log = get_logger("trim")

MIN_PIECE = 0.12  # kürzere Reste eines Segments fallen weg


def parse_ids(items) -> set[int]:
    """``[3, "5-7", "9"]`` → ``{3, 5, 6, 7, 9}``."""
    out: set[int] = set()
    for item in items or []:
        s = str(item).strip()
        if "-" in s:
            a, b = (p.strip() for p in s.split("-", 1))
            if a.isdigit() and b.isdigit():
                out.update(range(int(a), int(b) + 1))
        elif s.isdigit():
            out.add(int(s))
    return out


def cut_ranges(sentences: list[Sentence], ids: set[int], total: float) -> list[tuple[float, float]]:
    """Zeitbereiche (Ausgabe-Timeline), die für die genannten Sätze wegfallen."""
    ranges: list[tuple[float, float]] = []
    for i, s in enumerate(sentences):
        if s.idx not in ids:
            continue
        prev_end = sentences[i - 1].end if i > 0 else 0.0
        a = 0.0 if i == 0 else max(prev_end + 0.04, s.start - 0.12)
        # nur die Sprechzeit + kurze Pause: stumme Bildteile (Extra, Musik-Edit) dazwischen bleiben
        b = min(sentences[i + 1].start - 0.06, s.end + 0.3) if i + 1 < len(sentences) else min(total, s.end + 0.3)
        if b > a:
            ranges.append((a, b))
    ranges.sort()
    merged: list[tuple[float, float]] = []
    for a, b in ranges:
        if merged and a <= merged[-1][1] + 0.05:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def _inside(t: float, ranges: list[tuple[float, float]]) -> bool:
    return any(a <= t < b for a, b in ranges)


def shift(t: float, ranges: list[tuple[float, float]]) -> float:
    """Neue Zeit nach dem Entfernen der Bereiche."""
    return t - sum(min(max(t - a, 0.0), b - a) for a, b in ranges)


def cut_segments(segments: list[Segment], ranges: list[tuple[float, float]]) -> list[Segment]:
    out: list[Segment] = []
    offset = 0.0
    for seg in segments:
        o0, o1 = offset, offset + seg.duration
        offset = o1
        pieces = [(o0, o1)]
        for a, b in ranges:
            nxt = []
            for p0, p1 in pieces:
                if b <= p0 or a >= p1:
                    nxt.append((p0, p1))
                    continue
                if a > p0:
                    nxt.append((p0, a))
                if b < p1:
                    nxt.append((b, p1))
            pieces = nxt
        for p0, p1 in pieces:
            if p1 - p0 < MIN_PIECE:
                continue
            out.append(seg.model_copy(update={"src_in": round(seg.src_in + p0 - o0, 6),
                                              "src_out": round(seg.src_in + p1 - o0, 6)}))
    return out


def apply_cuts(segments: list[Segment], captions: list[Word], sentences: list[Sentence], ids: set[int],
               total: float) -> tuple[list[Segment], list[Word], list[Sentence], list[Sentence]]:
    """Gibt (Segmente, Untertitel-Wörter, verbleibende Sätze, entfernte Sätze) zurück."""
    removed = [s for s in sentences if s.idx in ids]
    if not removed:
        return segments, captions, sentences, []
    ranges = cut_ranges(sentences, ids, total)
    segs = cut_segments(segments, ranges)
    words = [w.model_copy(update={"start": round(shift(w.start, ranges), 3), "end": round(shift(w.end, ranges), 3)})
             for w in captions if not _inside((w.start + w.end) / 2, ranges)]
    kept = [Sentence(s.idx, round(shift(s.start, ranges), 3), round(shift(s.end, ranges), 3), s.text)
            for s in sentences if s.idx not in ids]
    cut_len = sum(b - a for a, b in ranges)
    log.info("Inhaltlich gekürzt: %d Sätze, %.1f s raus", len(removed), cut_len)
    for s in removed:
        log.info("  raus [%d] %s", s.idx, s.text)
    return segs, words, kept, removed


def add_extra(segments: list[Segment], extras: list[dict], files: list) -> list[Segment]:
    """Zusätzliche Bildabschnitte ohne Sprache behalten (z. B. Losfahren, Landschaft).

    ``{"clip": "112830", "from": 0, "to": 6}`` – ``clip`` ist ein Teil des Dateinamens,
    Zeiten in Sekunden der Rohdatei.
    """
    if not extras:
        return segments
    segs = list(segments)
    for e in extras:
        src = next((f for f in files if str(e.get("clip", "")) and str(e["clip"]) in f.name), None)
        if src is None:
            log.warning("Extra-Abschnitt: kein Clip passt zu %r", e.get("clip"))
            continue
        a, b = float(e.get("from", 0)), float(e.get("to", 0))
        if b - a < MIN_PIECE:
            continue
        segs.append(Segment(source=src, src_in=a, src_out=b))
        log.info("Extra-Abschnitt behalten: %s %.1f–%.1f s", src.name, a, b)
    order = {f: i for i, f in enumerate(files)}
    segs.sort(key=lambda s: (order.get(s.source, 0), s.src_in))
    merged: list[Segment] = []
    for s in segs:
        last = merged[-1] if merged else None
        if last is not None and last.source == s.source and s.src_in <= last.src_out + 0.05:
            merged[-1] = last.model_copy(update={"src_out": max(last.src_out, s.src_out)})
        else:
            merged.append(s)
    return merged


def music_off_ranges(items, sentences: list[Sentence], clip_changes: list[float]) -> list[tuple[float, float]]:
    """``"music_off": ["53-54"]`` → Zeitbereiche ohne Musik.

    Endet am Ende des letzten Satzes, spätestens aber am nächsten Clipwechsel.
    """
    by_idx = {s.idx: s for s in sentences}
    out = []
    for item in items or []:
        ids = sorted(i for i in parse_ids([item]) if i in by_idx)
        if not ids:
            continue
        a = max(0.0, by_idx[ids[0]].start - 0.3)
        b = by_idx[ids[-1]].end + 0.3
        b = min([b] + [c for c in clip_changes if c > a + 1.0])
        out.append((round(a, 3), round(b, 3)))
    return out


def extract_sentences(segments: list[Segment], sentences: list[Sentence], ids: set[int]) -> list[Segment]:
    """Kopien der Segment-Stücke, die die genannten Sätze abdecken (in der Reihenfolge von ``ids``)."""
    out: list[Segment] = []
    by_idx = {s.idx: s for s in sentences}
    for i in ids if isinstance(ids, list) else sorted(ids):
        s = by_idx.get(i)
        if s is None:
            continue
        a, b = s.start - 0.08, s.end + 0.15
        offset = 0.0
        for seg in segments:
            o0, o1 = offset, offset + seg.duration
            offset = o1
            lo, hi = max(a, o0), min(b, o1)
            if hi - lo >= MIN_PIECE:
                out.append(seg.model_copy(update={"src_in": round(seg.src_in + lo - o0, 6),
                                                  "src_out": round(seg.src_in + hi - o0, 6)}))
    return out
