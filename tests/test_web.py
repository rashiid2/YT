import json
import shutil
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

from rashid.brain import Brain, prompt_block  # noqa: E402
from rashid.config import Config  # noqa: E402
from rashid.web.server import create_app  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg fehlt")


def _cfg(tmp: Path, pin: str = "") -> Config:
    cfg = Config()
    cfg.web.data_dir = tmp / "data"
    cfg.web.pin = pin
    cfg.brain.file = tmp / "brain" / "regeln.yaml"
    cfg.paths.music_dir = tmp / "music"
    cfg.sfx.user_dir = tmp / "sfx"
    cfg.images.user_dir = tmp / "images"
    return cfg


def _video(path: Path, seconds: float = 2.0, freq: int = 440) -> Path:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size=320x180:rate=30:duration={seconds}",
                    "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}", "-shortest",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True)
    return path


def _upload(client: TestClient, src: Path, name: str, **target) -> dict:
    data = src.read_bytes()
    up = client.post("/api/uploads", json={**target, "filename": name, "size": len(data)}).json()
    half = len(data) // 2
    assert client.put(f"/api/uploads/{up['id']}?offset=0", content=data[:half]).json()["offset"] == half
    # falscher Versatz → Server nennt den richtigen (Fortsetzen nach Funkloch)
    r = client.put(f"/api/uploads/{up['id']}?offset=0", content=data[half:])
    assert r.status_code == 409 and r.json()["offset"] == half
    assert client.put(f"/api/uploads/{up['id']}?offset={half}", content=data[half:]).json()["offset"] == len(data)
    res = client.post(f"/api/uploads/{up['id']}/finish")
    assert res.status_code == 200, res.text
    return res.json()


def test_brain_seed_and_proposals(tmp_path):
    brain = Brain(tmp_path / "regeln.yaml")
    seeded = brain.rules()
    assert any("Konohamaru" in r.text for r in seeded)
    r = brain.add("Bei Essen immer Bildkarte", "grafik", status="vorschlag")
    assert brain.add("bei essen immer bildkarte").id == r.id  # keine Dubletten
    assert "Bei Essen immer Bildkarte" not in prompt_block(brain.rules())
    brain.update(r.id, status="aktiv")
    assert "Bei Essen immer Bildkarte" in prompt_block(brain.rules())
    brain.delete(r.id)
    assert all(x.id != r.id for x in brain.rules())


def test_pin_protects_api(tmp_path):
    client = TestClient(create_app(_cfg(tmp_path, pin="4711"), start_worker=False))
    assert client.get("/api/projects").status_code == 401
    assert client.get("/api/session").json() == {"pin_required": True, "ok": False}
    assert client.post("/api/login", json={"pin": "0000"}).status_code == 401
    assert client.post("/api/login", json={"pin": "4711"}).status_code == 200
    assert client.get("/api/projects").status_code == 200
    assert client.get("/").status_code == 200  # Oberfläche selbst ist frei (zeigt PIN-Eingabe)


@needs_ffmpeg
def test_clip_upload_sorts_by_recording_time_and_skips_duplicates(tmp_path):
    client = TestClient(create_app(_cfg(tmp_path), start_worker=False))
    pid = client.post("/api/projects", json={"name": "Köln"}).json()["id"]
    late = _video(tmp_path / "a.mp4", freq=300)
    early = _video(tmp_path / "b.mp4", freq=600)
    _upload(client, late, "dji_mimo_20261205_153348_20261205153311_1_video.MP4", target="clip", project_id=pid)
    _upload(client, early, "dji_mimo_20261205_104834_20261205104723_1_video.MP4", target="clip", project_id=pid)
    dup = _upload(client, early, "dji_mimo_20261205_104834_20261205104723_1_video 2.MP4", target="clip", project_id=pid)
    assert dup["duplicate"] is True
    p = client.get(f"/api/projects/{pid}").json()
    assert [c["original_name"][9:24] for c in p["clips"]] == ["20261205_104834", "20261205_153348"]
    assert all(c["time_source"] == "dateiname" for c in p["clips"])
    thumb = client.get(f"/media/projects/{pid}/thumbs/{p['clips'][0]['id']}.jpg")
    assert thumb.status_code == 200 and thumb.content[:2] == b"\xff\xd8"
    # Pfade aus dem Projektordner heraus sind gesperrt
    assert client.get(f"/media/projects/{pid}/../../rashid.db").status_code == 404


@needs_ffmpeg
def test_library_music_tags(tmp_path):
    client = TestClient(create_app(_cfg(tmp_path), start_worker=False))
    song = tmp_path / "s.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=duration=1", str(song)], check=True)
    res = _upload(client, song, "Naruto – Konohamaru's Theme.mp3", target="music")
    file = res["file"]
    assert "/" not in file and file.endswith(".mp3")
    client.patch(f"/api/library/music/{file}", json={"title": "Konohamaru", "moods": ["default", "Nostalgic"],
                                                     "notiz": "Standard"})
    lib = client.get("/api/library").json()
    assert lib["music"][0]["moods"] == ["default", "nostalgic"]
    assert "Konohamaru" in (tmp_path / "music" / "music.yaml").read_text(encoding="utf-8")
    assert client.post("/api/uploads", json={"target": "music", "filename": "x.exe", "size": 1}).status_code == 400


def test_feedback_job_registers_version_and_rule_proposals(tmp_path, monkeypatch):
    """Worker-Ablauf ohne echtes Rendern: Schritte werden simuliert."""
    from rashid.web.jobs import Worker

    cfg = _cfg(tmp_path)
    app = create_app(cfg, start_worker=False)
    store, brain = app.state.store, app.state.brain
    p = store.create_project("Test")
    pid = p["id"]
    store.add_clip(pid, filename="c.mp4", original_name="c.mp4", size=1, fingerprint="x", recorded_at="2026",
                   time_source="upload")
    out = store.project_dir(pid) / "output"

    def fake_exec(self, job, logf, step, args):
        if step == "transkript":
            (out / "basis.transcript.txt").write_text("== Clip c ==\n[1] (0.0s) Hallo.\n", encoding="utf-8")
        elif step == "regie":
            target = Path(args[args.index("-o") + 1])
            target.write_text(json.dumps({"cut": [1]}), encoding="utf-8")
            target.with_suffix(".info.json").write_text(json.dumps({
                "antwort": "Satz 1 ist raus.", "fragen": [],
                "regeln": [{"bereich": "schnitt", "text": "Begrüßungen immer rausschneiden"}]
                if "--previous" in args else []}), encoding="utf-8")
        elif step == "render":
            n = args[args.index("--name") + 1]
            (out / f"{n}_long.mp4").write_bytes(b"x")
            (out / f"{n}.regie.json").write_text(json.dumps({"cut": [1]}), encoding="utf-8")

    monkeypatch.setattr(Worker, "_exec", fake_exec)
    worker = app.state.worker
    job = store.add_job(pid, "erste_version", {}, version=1)
    worker._run(job)
    assert store.job(job["id"])["status"] == "done", store.job(job["id"])["error"]
    store.set_feedback(pid, 1, "Begrüßung nervt")
    job2 = store.add_job(pid, "feedback", {"from_version": 1, "feedback": "Begrüßung nervt"}, version=2)
    worker._run(job2)
    assert store.job(job2["id"])["status"] == "done", store.job(job2["id"])["error"]
    v2 = store.version(pid, 2)
    assert v2["antwort"] == "Satz 1 ist raus." and v2["video"] == "output/v2_long.mp4"
    proposals = brain.rules("vorschlag")
    assert [r.text for r in proposals] == ["Begrüßungen immer rausschneiden"]
    assert "Feedback zu „Test“ v1" in proposals[0].quelle


def test_shorts_job_lists_clips_and_reuses_previous_plan(tmp_path, monkeypatch):
    from rashid.web.jobs import Worker

    app = create_app(_cfg(tmp_path), start_worker=False)
    client = TestClient(app)
    store = app.state.store
    pid = store.create_project("Test")["id"]
    assert client.post(f"/api/projects/{pid}/shorts", json={}).status_code == 400  # erst Clips hochladen
    store.add_clip(pid, filename="c.mp4", original_name="c.mp4", size=1, fingerprint="x", recorded_at="2026",
                   time_source="upload")
    out = store.project_dir(pid) / "output"
    calls = []

    def fake_exec(self, job, logf, step, args):
        calls.append(args)
        name = args[args.index("--name") + 1]
        (out / f"{name}.plan.json").write_text("{}", encoding="utf-8")
        (out / f"{name}_1_a.mp4").write_bytes(b"x")
        (out / f"{name}.shorts.json").write_text(json.dumps({"antwort": "Zwei Lacher.", "shorts": [
            {"file": f"{name}_1_a.mp4", "title": "95 KILO", "post": "Text #gym", "duration": 15.0}]}), encoding="utf-8")

    monkeypatch.setattr(Worker, "_exec", fake_exec)
    for wishes in ("", "noch kürzer"):
        res = client.post(f"/api/projects/{pid}/shorts", json={"count": 2, "wishes": wishes})
        assert res.status_code == 200, res.text
        app.state.worker._run(store.job(res.json()["id"]))
        assert store.job(res.json()["id"])["status"] == "done", store.job(res.json()["id"])["error"]
    assert "--previous" not in calls[0] and calls[1][calls[1].index("--previous") + 1].endswith("shorts1.plan.json")
    batches = client.get(f"/api/projects/{pid}").json()["shorts"]
    assert [b["batch"] for b in batches] == [2, 1] and batches[0]["wishes"] == "noch kürzer"
    assert client.get(f"/media/projects/{pid}/{batches[0]['items'][0]['video']}").status_code == 200
