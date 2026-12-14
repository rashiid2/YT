from pathlib import Path

from rashid.config import Zoom
from rashid.edl import Segment
from rashid.faces import FaceSample
from rashid.zoom import plan_zooms

SRC = Path("a.mp4")


def test_alternating_punch_in_centered_on_face():
    segs = [Segment(source=SRC, src_in=i * 3.0, src_out=i * 3.0 + 2.0) for i in range(4)]
    faces = {SRC: [FaceSample(t=i * 0.5, cx=0.6, cy=0.4, h=0.3) for i in range(24)]}
    plan_zooms(segs, faces, Zoom(punch_in=1.12, min_segment=1.2))
    assert [s.zoom for s in segs] == [1.0, 1.12, 1.0, 1.12]
    assert segs[1].focus_x == 0.6


def test_big_face_limits_zoom():
    segs = [Segment(source=SRC, src_in=0, src_out=2), Segment(source=SRC, src_in=3, src_out=5)]
    faces = {SRC: [FaceSample(t=4.0, cx=0.5, cy=0.5, h=0.6)]}
    plan_zooms(segs, faces, Zoom(punch_in=1.2, max_face_height=0.63))
    assert segs[1].zoom == 1.05
