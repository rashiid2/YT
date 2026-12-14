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
