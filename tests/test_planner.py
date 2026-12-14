from pathlib import Path

from rashid.config import Cutting
from rashid.edl import Word
from rashid.planner import map_words_to_output, plan_from_words

SRC = Path("clip.mp4")
CFG = Cutting(filler_words=["ähm", "äh", "hmm"], max_pause=0.3, pad_before=0.05, pad_after=0.1, min_segment=0.2)


def w(text, start, end):
    return Word(text=text, start=start, end=end)


def test_keeps_continuous_speech_in_one_segment():
    words = [w("Hallo", 1.0, 1.4), w("Leute,", 1.5, 1.9), w("bro", 2.0, 2.3)]
    segs = plan_from_words(SRC, words, 10.0, CFG)
    assert len(segs) == 1
    assert segs[0].src_in == 0.95 and segs[0].src_out == 2.4


def test_long_pause_is_cut():
    words = [w("Hallo", 1.0, 1.4), w("Leute", 3.0, 3.4)]
    segs = plan_from_words(SRC, words, 10.0, CFG)
    assert [(s.src_in, s.src_out) for s in segs] == [(0.95, 1.5), (2.95, 3.5)]


def test_filler_forces_cut_even_without_pause():
    words = [w("Das", 1.0, 1.2), w("ähm,", 1.25, 1.6), w("ist", 1.62, 1.8)]
    segs = plan_from_words(SRC, words, 10.0, CFG)
    assert [(s.src_in, s.src_out) for s in segs] == [(0.95, 1.3), (1.57, 1.9)]


def test_filler_with_room_is_removed():
    words = [w("Das", 1.0, 1.2), w("ähm", 1.4, 2.2), w("ist", 2.4, 2.6)]
    segs = plan_from_words(SRC, words, 10.0, CFG)
    assert [(s.src_in, s.src_out) for s in segs] == [(0.95, 1.3), (2.35, 2.7)]


def test_english_fillers_stay():
    words = [w("i", 1.0, 1.1), w("guess", 1.15, 1.4), w("maybe", 1.5, 1.8)]
    segs = plan_from_words(SRC, words, 10.0, CFG)
    caps = map_words_to_output(segs, {SRC: words}, CFG.filler_words)
    assert [c.text for c in caps] == ["i", "guess", "maybe"]


def test_words_are_mapped_to_output_timeline():
    words = [w("Hallo", 1.0, 1.4), w("ähm", 1.8, 2.6), w("Leute", 3.0, 3.4)]
    segs = plan_from_words(SRC, words, 10.0, CFG)
    caps = map_words_to_output(segs, {SRC: words}, CFG.filler_words)
    assert [c.text for c in caps] == ["Hallo", "Leute"]
    first_len = segs[0].duration
    assert abs(caps[1].start - (first_len + 0.05)) < 1e-6


def test_corrections_merge_multiword_and_keep_punctuation():
    from rashid.vocab import apply_corrections

    words = [w("nach", 0.0, 0.2), w("Ivo", 0.3, 0.5), w("Land,", 0.5, 0.8), w("Blog", 1.0, 1.2)]
    out = apply_corrections(words, {"Ivo Land": "EVO Land", "blog": "Vlog"})
    assert [x.text for x in out] == ["nach", "EVO Land,", "Vlog"]
    assert out[1].start == 0.3 and out[1].end == 0.8
