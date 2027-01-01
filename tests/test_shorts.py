from pathlib import Path

from rashid.config import Captions, Shorts
from rashid.director import Sentence
from rashid.edl import Segment, Word
from rashid.faces import FaceSample
from rashid.shorts import Short, build_text, frame_shots, parse_plan, sentence_segments, split_shots, wrap_title

A, B = Path("a_104834_x.mp4"), Path("b_153926_x.mp4")


def test_plan_keeps_order_and_drops_invalid():
    plan = {"shorts": [
        {"name": "ok", "title": ["EINE", "ZEILE"], "parts": [{"sentences": [9, "3-4"]}, {"clip": 153926, "from": 1, "to": 3}]},
        {"name": "leer", "parts": []},
        {"name": "verkehrt", "parts": [{"clip": "153926", "from": 5, "to": 2}]},
    ]}
    shorts = parse_plan(plan)
    assert [s.name for s in shorts] == ["ok"]
    assert shorts[0].parts[0].sentences == [9, 3, 4]
    assert shorts[0].parts[1].clip == "153926" and shorts[0].title == "EINE ZEILE"


def test_sentences_map_to_source_without_neighbour_words():
    segs = [Segment(source=A, src_in=10.0, src_out=14.0), Segment(source=B, src_in=50.0, src_out=53.0)]
    sents = [Sentence(1, 0.1, 1.95, "eins"), Sentence(2, 2.0, 3.9, "zwei"), Sentence(3, 4.1, 6.5, "drei")]
    out = sentence_segments([3, 2], segs, sents)
    assert [s.source for s in out] == [B, A]                     # Hook zuerst: Reihenfolge des Plans
    assert out[1].src_in == 11.95 and out[1].src_out == 14.0     # beginnt nach Satz 1, endet vor dem Clipwechsel
    assert len(sentence_segments([2, 99], segs, sents)) == 1     # unbekannte Nummer stört nicht


def test_split_shots_cuts_on_words_without_gaps():
    words = [Word(text="w", start=t, end=t + 0.3) for t in (0.0, 1.9, 2.6, 4.1, 5.2)]
    out = split_shots(Segment(source=A, src_in=0.0, src_out=6.0), words, 2.6)
    assert len(out) == 3
    assert all(x.src_out == y.src_in for x, y in zip(out, out[1:]))
    assert {s.src_in for s in out[1:]} <= {w.start for w in words}


def test_text_has_handle_hook_and_captions():
    short = Short(title="95 Kilo ohne Aufwärmen? 😳", parts=[{"sentences": [1]}])
    ass = build_text(short, [Word(text="Bruder", start=0.2, end=0.6)], Captions(), Shorts(handle="YT: rashiidKT"),
                     1080, 1920, 10.0)
    assert "YT: rashiidKT" in ass and "95 Kilo ohne Aufwärmen?\n" in ass and "BRUDER" in ass
    assert ass.index("Style: Hook") < ass.index("[Events]")
    assert wrap_title("Er hoffte, nicht aus der Kurve zu fliegen") == ["Er hoffte, nicht aus", "der Kurve zu fliegen"]


def test_layout_and_zoom_per_shot():
    part, gag = Short(parts=[{"sentences": [1]}, {"clip": "a", "from": 0, "to": 1, "gag": True}]).parts
    shots = [(Segment(source=A, src_in=t, src_out=t + 2), p) for t, p in ((0, part), (2, part), (4, gag))]
    faces = {A: [FaceSample(t=t, cx=0.3, cy=0.4, h=0.5) for t in (1, 3)]}
    frame_shots(shots, faces, Shorts())
    assert [s.layout for s, _ in shots] == ["blur", "blur", "shrink"]
    assert shots[0][0].zoom == 1.0 and shots[1][0].zoom == 1.24   # großes Gesicht: weniger Zoom
    assert shots[1][0].focus_x == 0.3
