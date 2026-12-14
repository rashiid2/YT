from pathlib import Path

from rashid.config import Config
from rashid.director import split_sentences, to_cues
from rashid.edl import Segment, Word


def _words():
    text = "Wir fahren heute nach Köln. Erst Training, dann Chicken, dann Freunde. Das wird geisteskrank!"
    out, t = [], 0.0
    for tok in text.split():
        out.append(Word(text=tok, start=t, end=t + 0.4))
        t += 0.5
    return out


def test_split_sentences():
    s = split_sentences(_words())
    assert [x.idx for x in s] == [1, 2, 3]
    assert s[1].text.startswith("Erst")


def test_to_cues_validates_and_spaces():
    words = _words()
    sents = split_sentences(words)
    segs = [Segment(source=Path("a.mp4"), src_in=0, src_out=20, focus_x=0.3)]
    raw = {"graphics": [
        {"type": "badge", "sentence": 1, "icon": "📍", "label": "Köln"},
        {"type": "list", "sentence": 2, "until_sentence": 2, "title": "Plan",
         "items": [{"icon": "🏋️", "text": "Training"}, {"icon": "🍗", "text": "Chicken"}]},
        {"type": "kinetic", "sentence": 3, "words": ["geisteskrank"], "accent": 5},
        {"type": "unknown", "sentence": 1},
    ]}
    cfg = Config()
    cfg.graphics.min_gap = 1.0
    cues = to_cues(raw, sents, segs, 20.0, cfg)
    kinds = [c.kind for c in cues]
    assert kinds[0] == "BadgeCard"
    assert all(c.props["side"] == "right" for c in cues)  # Gesicht links → Grafik rechts
    for a, b in zip(cues, cues[1:]):
        assert b.start >= a.start + a.duration
    k = [c for c in cues if c.kind == "KineticText"]
    if k:
        assert k[0].props["words"] == ["GEISTESKRANK"] and k[0].props["accent"] == 0


def test_highlights_heuristic_and_blocking():
    from rashid.director import heuristic_highlights, select_captions
    from rashid.edl import GraphicCue

    words = _words()
    sents = split_sentences(words)
    ids = heuristic_highlights(sents, every=10)
    assert ids and all(1 <= i <= 3 for i in ids)
    block = [GraphicCue(kind="KineticText", start=sents[2].start, duration=1.0)]
    sel = select_captions(words, sents, [1, 3], block)
    assert sel and all(w.start <= sents[0].end for w in sel)
