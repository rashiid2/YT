from rashid.captions import build_ass, group_words
from rashid.config import Captions
from rashid.edl import Word


def test_grouping_respects_limits_and_sentence_end():
    cfg = Captions(max_words=3, max_chars=18)
    words = [Word(text=t, start=i * 0.3, end=i * 0.3 + 0.25)
             for i, t in enumerate(["Was", "geht", "ab", "Leute.", "Heute", "zeig", "ich"])]
    groups = [[w.text for w in g] for g in group_words(words, cfg)]
    assert groups == [["Was", "geht", "ab"], ["Leute."], ["Heute", "zeig", "ich"]]


def test_ass_highlights_each_word_once():
    cfg = Captions()
    words = [Word(text="Hallo", start=0.0, end=0.4), Word(text="bro", start=0.45, end=0.8)]
    ass = build_ass(words, cfg, 1080, 1920, "short")
    events = [l for l in ass.splitlines() if l.startswith("Dialogue:")]
    assert len(events) == 2
    assert cfg.highlight_color in events[0] and "Hallo" in events[0]
    assert "PlayResY: 1920" in ass
