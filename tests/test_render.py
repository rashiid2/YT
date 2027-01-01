from pathlib import Path

from rashid.edl import EDL, Segment
from rashid.render import _runs, _select_expr, snap_to_frames


def test_snap_and_runs():
    a, b = Path("a.mp4"), Path("b.mp4")
    edl = EDL(format="short", segments=[
        Segment(source=a, src_in=1.01, src_out=2.0), Segment(source=a, src_in=3.0, src_out=4.02),
        Segment(source=b, src_in=0.0, src_out=1.0), Segment(source=a, src_in=0.5, src_out=0.9),
    ])
    snap_to_frames(edl, 30)
    assert edl.segments[0].src_in == 30 / 30 and edl.segments[1].src_out == round(4.02 * 30) / 30
    runs = _runs(edl.segments)
    assert [(r.source.name, len(r.segments)) for r in runs] == [("a.mp4", 2), ("b.mp4", 1), ("a.mp4", 1)]
    assert _select_expr(runs[0]).count("between") == 2


def test_split_edl_at_cuts_but_not_inside_graphics():
    from rashid.edl import Transition
    from rashid.render import split_edl

    a = Path("a.mp4")
    edl = EDL(format="long", segments=[Segment(source=a, src_in=i * 10, src_out=i * 10 + 5) for i in range(8)],
              transitions=[Transition(at=20.0)])
    parts = split_edl(edl, 10, busy=[(9.0, 12.0)])   # Schnitt bei 10 s liegt in einer Grafik
    assert [start for start, _ in parts] == [0.0, 15.0, 25.0, 35.0]
    assert sum(p.duration for _, p in parts) == edl.duration
    assert parts[1][1].transitions[0].at == 5.0


def test_exposure_only_lifts_dark_segments():
    from rashid.config import Look
    from rashid.exposure import plan_exposure
    from rashid.render import _gamma_filter

    a = Path("a.mp4")
    segs = [Segment(source=a, src_in=0, src_out=3), Segment(source=a, src_in=10, src_out=12)]
    plan_exposure(segs, {a: [(0.0, 0.5), (1.0, 0.5), (2.0, 0.5), (10.0, 0.08), (11.0, 0.08)]}, Look())
    assert segs[0].gamma == 1.0 and segs[1].gamma == Look().max_gamma
    expr = _gamma_filter(_runs(segs)[0], 30)
    assert expr.count("between") == 1 and "between(t,2.98" in expr
