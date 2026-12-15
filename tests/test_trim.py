from pathlib import Path

from rashid.director import split_sentences
from rashid.edl import Segment, Word
from rashid.trim import apply_cuts, parse_ids


def _words():
    out, t = [], 0.0
    for tok in "Eins zwei. Drei vier. Fünf sechs.".split():
        out.append(Word(text=tok, start=t, end=t + 0.4))
        t += 0.5
    return out


def test_parse_ids():
    assert parse_ids([3, "5-7", "x", "9"]) == {3, 5, 6, 7, 9}


def test_cut_middle_sentence_keeps_numbers():
    words = _words()
    sents = split_sentences(words)
    segs = [Segment(source=Path("a.mp4"), src_in=10.0, src_out=13.0)]
    segs2, words2, kept, removed = apply_cuts(segs, words, sents, {2}, 3.0)
    assert [s.idx for s in kept] == [1, 3]
    assert [r.idx for r in removed] == [2]
    assert [w.text for w in words2] == ["Eins", "zwei.", "Fünf", "sechs."]
    assert len(segs2) == 2 and segs2[0].src_in == 10.0 and segs2[1].src_out == 13.0
    total = sum(s.duration for s in segs2)
    assert 1.8 < total < 2.2
    # Wörter liegen nach der Kürzung lückenlos auf der neuen Timeline
    assert abs(words2[2].start - (kept[1].start)) < 1e-6
    assert words2[-1].end <= total + 1e-6
