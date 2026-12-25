import json
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from rashid import faces
from rashid.config import LLM
from rashid.ffmpeg import MediaInfo
from rashid.llm import _context_size, chat_json


def test_faces_fall_back_without_haar_cascades(tmp_path, monkeypatch):
    """OpenCV 5 (von mflux nachgezogen) hat keinen CascadeClassifier – Schnitt darf nicht abbrechen."""
    fake = types.ModuleType("cv2")
    fake.__version__ = "5.1.0"
    monkeypatch.setitem(sys.modules, "cv2", fake)
    ok, detail = faces.opencv_status()
    assert not ok and "5.1.0" in detail
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x")
    info = MediaInfo(path=clip, duration=1, width=640, height=360, fps=30, rotation=0, has_audio=True, video_index=0)
    assert faces.track_faces(info, tmp_path / "faces") == []
    assert not list((tmp_path / "faces").glob("*")) if (tmp_path / "faces").exists() else True


def test_context_grows_with_transcript():
    cfg = LLM()
    assert _context_size("s", "x" * 1000, cfg) == 8192
    long = "x" * 60000          # ~20k Tokens ≈ 40-Minuten-Video
    size = _context_size("s" * 6000, long, cfg)
    assert 22000 < size <= 32768 and size % 4096 == 0


def test_ollama_native_sends_num_ctx_and_unloads():
    seen = {}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            seen["path"] = self.path
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            out = json.dumps({"message": {"content": '{"graphics": []}'}}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        # Ollama wird an Port 11434 oder "ollama" in der Adresse erkannt
        cfg = LLM(base_url=f"http://127.0.0.1:{srv.server_port}/ollama/v1", model="qwen3:8b")
        assert chat_json("sys", "user", cfg) == {"graphics": []}
        assert seen["path"] == "/ollama/api/chat"
        assert seen["body"]["options"]["num_ctx"] >= 8192
        assert seen["body"]["keep_alive"] == 0
    finally:
        srv.shutdown()


def test_long_transcript_is_planned_in_parts(monkeypatch, tmp_path):
    from rashid import regie
    from rashid.brain import Brain
    from rashid.config import Config

    lines, n = [], 0
    for c in range(12):
        lines.append(f"== Clip {100000 + c} (clip{c}.mp4, Rohlänge 60 s) ==")
        for _ in range(30):
            n += 1
            lines.append(f"[{n}] ({n * 2.0:.1f}s) Heute sind wir beim Turnier in Frankfurt und es ist richtig laut hier, bro.")
    transcript = "\n".join(lines)
    cfg = Config()
    cfg.paths.music_dir = tmp_path / "m"
    cfg.images.user_dir = tmp_path / "i"
    cfg.sfx.user_dir = tmp_path / "s"
    cfg.llm.chunk_tokens = 3000
    calls = []

    def fake(system, user, llm):
        calls.append(user)
        ids = [int(x) for x in __import__("re").findall(r"^\[(\d+)\]", user.split("Transkript:\n")[-1], __import__("re").M)]
        assert "(2.0s)" not in user  # Zeitangaben entfernt
        return {"regie": {"cut": [ids[0], 99999], "captions": [ids[-1]],
                          "graphics": [{"type": "kinetic", "sentence": ids[1], "words": ["LAUT"]}]},
                "antwort": "ok", "regeln": [{"bereich": "schnitt", "text": "Turniere kurz halten"}]}

    monkeypatch.setattr(regie, "chat_json", fake)
    res = regie.plan(transcript, cfg, Brain(tmp_path / "b.yaml"))
    assert len(calls) > 1
    assert all("Überblick über das ganze Video" in c for c in calls)
    assert 99999 not in res.regie["cut"]                       # fremde Satznummern verworfen
    assert len(res.regie["graphics"]) == len(calls)
    assert len(res.regeln) == 1                                 # Regelvorschläge nicht doppelt
    prev = res.regie
    res2 = regie.revise(transcript, prev, "Mehr Grafiken", cfg, Brain(tmp_path / "b.yaml"))
    assert "Aktuelle Regie für diesen Teil" in calls[-1]


def test_split_parts_respects_limit():
    from rashid.regie import split_parts
    from rashid.llm import estimate_tokens

    t = "\n".join(["== Clip 1 (a, Rohlänge 9 s) =="] + [f"[{i}] Satz Nummer {i} mit etwas Text dran." for i in range(1, 400)])
    parts = split_parts(t, 1500)
    assert len(parts) > 2
    assert all(estimate_tokens(p.text) < 1500 * 1.2 for p in parts)
    assert parts[1].text.startswith("== Clip 1") and parts[1].clips == ["1"]
    assert [p.first for p in parts] == sorted(p.first for p in parts)


def test_job_error_shows_real_ffmpeg_reason(tmp_path):
    from rashid.web.jobs import _last_error

    log = tmp_path / "j.log"
    log.write_text("13:20:01 INFO    rashid.render: Rendere v1_long.mp4 …\n"
                   "13:20:01 ERROR   rashid.cli: ffmpeg fehlgeschlagen (Code 8):\nNo such filter: 'ass'\n"
                   "Error opening output files: Filter not found\n", encoding="utf-8")
    assert "No such filter: 'ass'" in _last_error(log)


def test_preflight_fails_fast_without_subtitle_filter(tmp_path, monkeypatch):
    from rashid import ffmpeg
    from rashid.brain import Brain
    from rashid.config import Config
    from rashid.web.jobs import Worker
    from rashid.web.store import Store

    monkeypatch.setattr(ffmpeg, "has_filter", lambda name: False)
    store = Store(tmp_path / "data")
    pid = store.create_project("X")["id"]
    store.add_clip(pid, filename="c.mp4", original_name="c.mp4", size=1, fingerprint="f", recorded_at="2026",
                   time_source="upload")
    worker = Worker(store, Config(), Brain(tmp_path / "b.yaml"))
    called = []
    monkeypatch.setattr(Worker, "_exec", lambda *a, **k: called.append(a))
    job = store.add_job(pid, "erste_version", {}, version=1)
    worker._run(job)
    j = store.job(job["id"])
    assert j["status"] == "failed" and "brew install ffmpeg-full" in j["error"]
    assert not called  # keine 40 Minuten Vorarbeit für nichts
