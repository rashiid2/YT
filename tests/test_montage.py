from pathlib import Path

from rashid.config import Cutting
from rashid.montage import build, section_span, splice
from rashid.edl import Segment


def test_montage_cuts_land_on_beats():
    beats = [0.5 + 0.86 * i for i in range(60)]
    f = Path("clip_153926.mp4")
    spec = {"parts": [{"clip": "153926", "from": 10, "to": 30, "beats": 2}]}
    segs = build(spec, [f], {f: 60.0}, {}, Cutting(), beats, 0.0, 30)
    assert segs and all(s.mute and s.group == "montage" for s in segs)
    t = 0.0
    for s in segs:
        t += s.duration
        assert min(abs(t - b) for b in beats) <= 1 / 30 + 1e-6


def test_splice_and_span():
    a, m = Path("a_1.mp4"), Path("m_153926.mp4")
    segs = [Segment(source=a, src_in=0, src_out=5), Segment(source=m, src_in=0, src_out=3)]
    sec = [Segment(source=m, src_in=1, src_out=2, mute=True, group="montage")]
    out = splice(segs, sec, {"153926"})
    assert [s.source for s in out] == [a, m] and out[1].mute
    assert section_span(out) == (5.0, 6.0)
