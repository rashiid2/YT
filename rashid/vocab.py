"""Eigene Wörter: Namen/Begriffe für Whisper vorschlagen und typische Fehler korrigieren."""

from __future__ import annotations

import re

from .edl import Word
from .planner import normalize

_TRAILING = re.compile(r"[.,!?…:;]+$")


def build_prompt(base: str, vocabulary: list[str]) -> str:
    """Hängt Rashids Begriffe an den Initial-Prompt, damit Whisper sie richtig schreibt."""
    if not vocabulary:
        return base
    return f"{base} {', '.join(vocabulary)}.".strip()


def apply_corrections(words: list[Word], corrections: dict[str, str]) -> list[Word]:
    """Ersetzt (auch mehrteilige) Fehltranskriptionen, z. B. "Ivo Land" → "EVO Land".

    Vergleich ohne Groß-/Kleinschreibung und Satzzeichen; Zeitstempel bleiben erhalten,
    Satzzeichen am letzten Wort werden übernommen.
    """
    if not corrections:
        return words
    patterns = sorted(
        ((tuple(normalize(t) for t in src.split()), dst) for src, dst in corrections.items()),
        key=lambda p: -len(p[0]),
    )
    out: list[Word] = []
    i = 0
    while i < len(words):
        for tokens, dst in patterns:
            n = len(tokens)
            window = words[i:i + n]
            if len(window) == n and tuple(normalize(w.text) for w in window) == tokens:
                trail = _TRAILING.search(window[-1].text)
                out.append(Word(text=dst + (trail.group(0) if trail else ""), start=window[0].start,
                                end=window[-1].end, prob=min(w.prob for w in window)))
                i += n
                break
        else:
            out.append(words[i])
            i += 1
    return out
