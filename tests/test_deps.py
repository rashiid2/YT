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
