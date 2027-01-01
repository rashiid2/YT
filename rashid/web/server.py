"""Web-App: Rashid im Browser und als App auf dem Handy (PWA).

Start: ``rashid web`` → http://<mac>:8765. Von unterwegs über Tailscale (siehe docs/WEBAPP.md).
"""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..brain import AREAS, Brain
from ..config import REPO_ROOT, Config
from ..log import get_logger
from . import library, media
from .jobs import Worker
from .store import Store, new_id

log = get_logger("web")

STATIC = Path(__file__).parent / "static"
COOKIE = "rashid_session"
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv"}


def _resolve(p: Path) -> Path:
    return p if p.is_absolute() else REPO_ROOT / p


# -- Eingabe-Modelle ---------------------------------------------------------------
class ProjectIn(BaseModel):
    name: str = "Neues Video"
    wishes: str = ""


class ProjectPatch(BaseModel):
    name: str | None = None
    wishes: str | None = None


class FeedbackIn(BaseModel):
    text: str


class ShortsIn(BaseModel):
    count: int = Field(default=3, ge=1, le=8)
    wishes: str = ""


class RegieIn(BaseModel):
    regie: dict


class RuleIn(BaseModel):
    text: str
    bereich: str = "sonstiges"
    status: str = "aktiv"


class RulePatch(BaseModel):
    text: str | None = None
    bereich: str | None = None
    status: str | None = None


class MusicPatch(BaseModel):
    title: str | None = None
    moods: list[str] | None = None
    notiz: str | None = None
    offset: float | None = None
    gain_db: float | None = None


class UploadIn(BaseModel):
    target: str                 # clip | music | sfx | images
    filename: str
    size: int
    project_id: str | None = None
    last_modified: float | None = None


class LoginIn(BaseModel):
    pin: str


def create_app(cfg: Config, config_file: Path | None = None, start_worker: bool = True) -> FastAPI:
    data_dir = _resolve(cfg.web.data_dir)
    store = Store(data_dir)
    brain = Brain(_resolve(cfg.brain.file))
    brain.rules()  # legt das Gedächtnis mit Rashids Startregeln an, falls es fehlt
    worker = Worker(store, cfg, brain, config_file)
    uploads_dir = data_dir / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    pin = (cfg.web.pin or os.environ.get("RASHID_PIN", "")).strip()
    token = hmac.new(pin.encode(), b"rashid-session-v1", hashlib.sha256).hexdigest() if pin else ""

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if start_worker:
            worker.start()
        yield
        worker.stop()

    app = FastAPI(title="Rashid", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.store, app.state.worker, app.state.brain = store, worker, brain

    # -- Zugangsschutz -----------------------------------------------------------------
    @app.middleware("http")
    async def auth(request: Request, call_next):
        path = request.url.path
        protected = path.startswith("/api/") or path.startswith("/media/")
        if pin and protected and path not in ("/api/login", "/api/session"):
            if not hmac.compare_digest(request.cookies.get(COOKIE, ""), token):
                return JSONResponse({"detail": "PIN nötig"}, status_code=401)
        return await call_next(request)

    @app.get("/api/session")
    def session(request: Request):
        return {"pin_required": bool(pin), "ok": not pin or hmac.compare_digest(request.cookies.get(COOKIE, ""), token)}

    @app.post("/api/login")
    def login(body: LoginIn):
        if not pin or not hmac.compare_digest(body.pin.strip(), pin):
            raise HTTPException(401, "Falsche PIN")
        resp = JSONResponse({"ok": True})
        resp.set_cookie(COOKIE, token, max_age=60 * 60 * 24 * 365, httponly=True, samesite="lax")
        return resp

    # -- System ------------------------------------------------------------------------
    @app.get("/api/system")
    def system():
        return system_status(cfg, data_dir, brain)

    # -- Projekte ----------------------------------------------------------------------
    @app.get("/api/projects")
    def projects():
        return store.projects()

    @app.post("/api/projects")
    def create_project(body: ProjectIn):
        return store.create_project(body.name, body.wishes)

    def _project_or_404(pid: str) -> dict:
        try:
            return store.project(pid)
        except KeyError:
            raise HTTPException(404, "Projekt nicht gefunden") from None

    @app.get("/api/projects/{pid}")
    def project(pid: str):
        p = _project_or_404(pid)
        p["clips"] = store.clips(pid)
        p["versions"] = store.versions(pid)
        p["shorts"] = store.shorts(pid)
        p["jobs"] = store.jobs(pid, limit=10)
        p["active_job"] = store.active_job(pid)
        return p

    @app.patch("/api/projects/{pid}")
    def patch_project(pid: str, body: ProjectPatch):
        _project_or_404(pid)
        return store.update_project(pid, name=body.name, wishes=body.wishes)

    @app.delete("/api/projects/{pid}")
    def delete_project(pid: str):
        _project_or_404(pid)
        if store.active_job(pid):
            raise HTTPException(409, "Erst den laufenden Auftrag abbrechen")
        store.delete_project(pid)
        shutil.rmtree(store.project_dir(pid), ignore_errors=True)
        return {"ok": True}

    @app.delete("/api/clips/{cid}")
    def delete_clip(cid: str):
        try:
            clip = store.delete_clip(cid)
        except KeyError:
            raise HTTPException(404, "Clip nicht gefunden") from None
        pdir = store.project_dir(clip["project_id"])
        (pdir / "clips" / clip["filename"]).unlink(missing_ok=True)
        (pdir / "thumbs" / f"{clip['id']}.jpg").unlink(missing_ok=True)
        return {"ok": True}

    def _enqueue(pid: str, kind: str, params: dict) -> dict:
        if not store.clips(pid):
            raise HTTPException(400, "Erst Clips hochladen")
        if store.active_job(pid):
            raise HTTPException(409, "In diesem Projekt läuft schon ein Auftrag")
        job = store.add_job(pid, kind, params, version=store.next_version(pid))
        worker.notify()
        return job

    @app.post("/api/projects/{pid}/start")
    def start(pid: str):
        _project_or_404(pid)
        return _enqueue(pid, "erste_version", {})

    @app.post("/api/projects/{pid}/shorts")
    def make_shorts(pid: str, body: ShortsIn):
        _project_or_404(pid)
        return _enqueue(pid, "shorts", {"count": body.count, "wishes": body.wishes.strip()})

    @app.post("/api/projects/{pid}/versions/{n}/feedback")
    def feedback(pid: str, n: int, body: FeedbackIn):
        _project_or_404(pid)
        if not body.text.strip():
            raise HTTPException(400, "Feedback ist leer")
        try:
            store.version(pid, n)
        except KeyError:
            raise HTTPException(404, "Version nicht gefunden") from None
        store.set_feedback(pid, n, body.text.strip())
        return _enqueue(pid, "feedback", {"from_version": n, "feedback": body.text.strip()})

    @app.get("/api/projects/{pid}/versions/{n}/regie")
    def get_regie(pid: str, n: int):
        try:
            v = store.version(pid, n)
        except KeyError:
            raise HTTPException(404, "Version nicht gefunden") from None
        if not v["regie"]:
            return {}
        return json.loads((store.project_dir(pid) / v["regie"]).read_text(encoding="utf-8"))

    @app.post("/api/projects/{pid}/rerender")
    def rerender(pid: str, body: RegieIn):
        _project_or_404(pid)
        return _enqueue(pid, "neu_rendern", {"regie": body.regie})

    @app.get("/api/projects/{pid}/versions/{n}/transcript", response_class=PlainTextResponse)
    def transcript(pid: str, n: int):
        try:
            v = store.version(pid, n)
        except KeyError:
            raise HTTPException(404, "Version nicht gefunden") from None
        if not v["transcript"]:
            return ""
        return (store.project_dir(pid) / v["transcript"]).read_text(encoding="utf-8")

    # -- Aufträge ----------------------------------------------------------------------
    @app.get("/api/jobs")
    def jobs(project: str | None = None):
        return store.jobs(project, limit=30)

    @app.get("/api/jobs/{jid}/log")
    def job_log(jid: str, offset: int = 0):
        try:
            job = store.job(jid)
        except KeyError:
            raise HTTPException(404, "Auftrag nicht gefunden") from None
        f = worker.log_path(job)
        if not f.exists():
            return {"job": job, "offset": 0, "text": ""}
        with f.open("rb") as fh:
            fh.seek(max(0, offset))
            chunk = fh.read(256 * 1024)
        return {"job": job, "offset": offset + len(chunk), "text": chunk.decode("utf-8", errors="replace")}

    @app.post("/api/jobs/{jid}/cancel")
    def cancel(jid: str):
        try:
            return {"ok": worker.cancel(jid)}
        except KeyError:
            raise HTTPException(404, "Auftrag nicht gefunden") from None

    # -- Gedächtnis ----------------------------------------------------------------------
    @app.get("/api/brain")
    def get_brain():
        return {"rules": [r.model_dump() for r in brain.rules()], "areas": list(AREAS)}

    @app.post("/api/brain")
    def add_rule(body: RuleIn):
        try:
            return brain.add(body.text, body.bereich, body.status if body.status in ("aktiv", "vorschlag", "aus")
                             else "aktiv", quelle="Von Rashid in der App").model_dump()
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.patch("/api/brain/{rid}")
    def patch_rule(rid: str, body: RulePatch):
        try:
            return brain.update(rid, text=body.text, bereich=body.bereich, status=body.status).model_dump()
        except KeyError:
            raise HTTPException(404, "Regel nicht gefunden") from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.delete("/api/brain/{rid}")
    def delete_rule(rid: str):
        try:
            brain.delete(rid)
        except KeyError:
            raise HTTPException(404, "Regel nicht gefunden") from None
        return {"ok": True}

    # -- Bibliothek ----------------------------------------------------------------------
    @app.get("/api/library")
    def get_library():
        return library.listing(cfg)

    @app.patch("/api/library/music/{file}")
    def patch_music(file: str, body: MusicPatch):
        try:
            return library.update_music(cfg, Path(file).name, **body.model_dump())
        except KeyError:
            raise HTTPException(404, "Track nicht gefunden") from None

    @app.delete("/api/library/{kind}/{file}")
    def delete_library(kind: str, file: str):
        if kind not in library.KINDS:
            raise HTTPException(404, "Unbekannte Bibliothek")
        try:
            library.remove(cfg, kind, file)
        except KeyError:
            raise HTTPException(404, "Datei nicht gefunden") from None
        return {"ok": True}

    # -- Uploads (in Stücken, fortsetzbar – wichtig für große Clips übers Handy) -------------
    def _upload_meta(uid: str) -> dict:
        f = uploads_dir / f"{Path(uid).name}.json"
        if not f.exists():
            raise HTTPException(404, "Upload nicht gefunden")
        return json.loads(f.read_text(encoding="utf-8"))

    @app.post("/api/uploads")
    def upload_init(body: UploadIn):
        ext = Path(body.filename).suffix.lower()
        if body.target == "clip":
            _project_or_404(body.project_id or "")
            if ext not in VIDEO_EXTS:
                raise HTTPException(400, f"{body.filename}: nur Videos ({', '.join(sorted(VIDEO_EXTS))})")
        elif body.target in library.KINDS:
            if ext not in library.allowed_exts(body.target):
                raise HTTPException(400, f"{body.filename}: Dateityp passt nicht in diese Bibliothek")
        else:
            raise HTTPException(400, "Unbekanntes Ziel")
        free = shutil.disk_usage(data_dir).free
        if body.size > free - 2 * 1024**3:
            raise HTTPException(507, "Zu wenig Speicherplatz auf dem Mac")
        uid = new_id()
        meta = body.model_dump()
        (uploads_dir / f"{uid}.json").write_text(json.dumps(meta), encoding="utf-8")
        (uploads_dir / f"{uid}.part").touch()
        return {"id": uid, "offset": 0}

    @app.get("/api/uploads/{uid}")
    def upload_status(uid: str):
        _upload_meta(uid)
        return {"id": uid, "offset": (uploads_dir / f"{Path(uid).name}.part").stat().st_size}

    @app.put("/api/uploads/{uid}")
    async def upload_chunk(uid: str, request: Request, offset: int = 0):
        meta = _upload_meta(uid)
        part = uploads_dir / f"{Path(uid).name}.part"
        current = part.stat().st_size
        if offset != current:
            return JSONResponse({"offset": current, "detail": "Versatz passt nicht"}, status_code=409)
        with part.open("ab") as fh:
            async for chunk in request.stream():
                fh.write(chunk)
                if fh.tell() > meta["size"]:
                    raise HTTPException(400, "Mehr Daten als angekündigt")
        return {"offset": part.stat().st_size}

    @app.post("/api/uploads/{uid}/finish")
    def upload_finish(uid: str):
        meta = _upload_meta(uid)
        part = uploads_dir / f"{Path(uid).name}.part"
        if part.stat().st_size != meta["size"]:
            raise HTTPException(400, "Upload unvollständig")
        try:
            if meta["target"] == "clip":
                return _finish_clip(meta, part)
            dest_dir = library.kind_dir(cfg, meta["target"])
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / library.safe_name(meta["filename"])
            if dest.exists():
                dest = dest.with_name(f"{dest.stem}_{uid[:4]}{dest.suffix}")
            shutil.move(part, dest)
            return {"ok": True, "file": dest.name}
        finally:
            part.unlink(missing_ok=True)
            (uploads_dir / f"{Path(uid).name}.json").unlink(missing_ok=True)

    def _finish_clip(meta: dict, part: Path) -> dict:
        pid = meta["project_id"]
        pdir = store.project_dir(pid)
        fp = media.fingerprint(part)
        dup = store.find_duplicate(pid, fp)
        if dup:
            return {"ok": True, "duplicate": True, "of": dup["original_name"]}
        try:
            info = media.describe(part)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        if not info["has_audio"]:
            raise HTTPException(400, f"{meta['filename']} hat keinen Ton – Rashid schneidet anhand der Sprache")
        rec, source = media.recorded_at(part, meta["filename"], meta.get("last_modified"))
        name = library.safe_name(meta["filename"])
        dest = pdir / "clips" / name
        if dest.exists():
            dest = dest.with_name(f"{dest.stem}_{new_id()[:4]}{dest.suffix}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(part, dest)
        clip = store.add_clip(pid, filename=dest.name, original_name=meta["filename"], size=meta["size"],
                              fingerprint=fp, duration=info["duration"], width=info["width"],
                              height=info["height"], recorded_at=rec, time_source=source)
        media.thumbnail(dest, pdir / "thumbs" / f"{clip['id']}.jpg", at=min(1.0, info["duration"] / 2))
        return {"ok": True, "clip": clip}

    # -- Dateien -------------------------------------------------------------------------
    @app.get("/media/projects/{pid}/{path:path}")
    def project_media(pid: str, path: str):
        base = store.project_dir(Path(pid).name).resolve()
        f = (base / path).resolve()
        if not f.is_relative_to(base) or not f.is_file():
            raise HTTPException(404, "Datei nicht gefunden")
        return FileResponse(f)

    @app.get("/media/library/{kind}/{file}")
    def library_media(kind: str, file: str):
        if kind not in library.KINDS:
            raise HTTPException(404)
        f = library.kind_dir(cfg, kind) / Path(file).name
        if not f.is_file():
            raise HTTPException(404, "Datei nicht gefunden")
        return FileResponse(f)

    # -- Oberfläche -------------------------------------------------------------------------
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/sw.js")
    def service_worker():
        return FileResponse(STATIC / "sw.js", media_type="text/javascript",
                            headers={"Service-Worker-Allowed": "/"})

    @app.get("/manifest.webmanifest")
    def manifest():
        return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")

    @app.get("/{rest:path}")
    def index(rest: str = ""):
        if rest.startswith(("api/", "media/")):
            raise HTTPException(404)
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    return app


# -- Systemstatus ------------------------------------------------------------------------------
def _cmd(args: list[str], timeout: float = 3) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _addresses(port: int) -> list[dict]:
    out = [{"label": "Auf diesem Mac", "url": f"http://localhost:{port}"}]
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        out.append({"label": "Im gleichen WLAN", "url": f"http://{s.getsockname()[0]}:{port}"})
        s.close()
    except OSError:
        pass
    ts = shutil.which("tailscale") or ("/Applications/Tailscale.app/Contents/MacOS/Tailscale"
                                       if Path("/Applications/Tailscale.app").exists() else None)
    if ts:
        ip = _cmd([ts, "ip", "-4"]).splitlines()
        if ip:
            out.append({"label": "Von überall (Tailscale)", "url": f"http://{ip[0]}:{port}"})
    return out


def system_status(cfg: Config, data_dir: Path, brain: Brain) -> dict:
    checks = []

    def add(name: str, ok: bool, detail: str, fix: str = "") -> None:
        checks.append({"name": name, "ok": ok, "detail": detail, "fix": fix if not ok else ""})

    from ..ffmpeg import FFMPEG_FIX, FFmpegError, _require, has_filter
    try:
        ff = _require("ffmpeg")
    except FFmpegError:
        ff = None
    if ff:
        encs = _cmd([ff, "-hide_banner", "-encoders"], timeout=5)
        enc = "Hardware (VideoToolbox)" if "h264_videotoolbox" in encs else "Software (x264)"
        subs = has_filter("ass")
        add("FFmpeg", subs, f"Encoder: {enc}, Untertitel: {'ja' if subs else 'NEIN (libass fehlt)'}", FFMPEG_FIX)
    else:
        add("FFmpeg", False, "fehlt", FFMPEG_FIX)

    whisper = ("mlx-whisper" if importlib.util.find_spec("mlx_whisper")
               else "faster-whisper" if importlib.util.find_spec("faster_whisper") else "")
    add("Spracherkennung", bool(whisper), whisper or "kein Whisper installiert", "./scripts/setup_mac.sh")

    from ..faces import OPENCV_FIX, opencv_status
    cv_ok, cv_detail = opencv_status()
    add("Gesichtserkennung", cv_ok, cv_detail, OPENCV_FIX)

    if cfg.llm.backend == "claude-cli":
        exe = shutil.which("claude")
        add("Regisseur (Claude)", bool(exe), f"Claude Code, Modell {cfg.llm.claude_model}" if exe else "Claude Code fehlt",
            "npm install -g @anthropic-ai/claude-code, dann einmal `claude` starten und anmelden")
    else:
        ok = False
        try:
            with urllib.request.urlopen(cfg.llm.base_url.rstrip("/") + "/models", timeout=2) as r:
                ok = r.status == 200
        except Exception:  # noqa: BLE001
            ok = False
        add("Regisseur (lokales Modell)", ok, f"{cfg.llm.model} über {cfg.llm.base_url}" if ok else "nicht erreichbar",
            f"ollama serve && ollama pull {cfg.llm.model} – oder in config/local.yaml llm.backend: claude-cli")

    lib = library.listing(cfg)
    add("Musikbibliothek", bool(lib["music"]), f"{len(lib['music'])} Tracks",
        "In der App unter Bibliothek → Musik deine Tracks hochladen und Stimmungen setzen (default = Standard)")

    if cfg.images.enabled:
        from ..imagegen import _backend
        backend = _backend(cfg.images)
        img_ok = backend == "mflux" or bool(importlib.util.find_spec("diffusers"))
        add("Bildgenerierung", img_ok, backend if img_ok else "nicht installiert",
            "pip install -e '.[images-mac]'   (oder ./scripts/update_mac.sh)")

    node_ok = bool(shutil.which("node")) and (_resolve(cfg.graphics.node_dir) / "node_modules").is_dir()
    add("Grafiken (Remotion)", node_ok, "bereit" if node_ok else "Node oder node_modules fehlt",
        "cd graphics && npm install")

    du = shutil.disk_usage(data_dir)
    free_gb = du.free / 1024**3
    add("Speicherplatz", free_gb > 20, f"{free_gb:.0f} GB frei", "Alte Projekte in der App löschen")

    rules = brain.rules()
    return {
        "checks": checks,
        "addresses": _addresses(cfg.web.port),
        "brain": {"aktiv": sum(r.status == "aktiv" for r in rules),
                  "vorschlag": sum(r.status == "vorschlag" for r in rules)},
        "version": _cmd(["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"]),
        "llm_backend": cfg.llm.backend,
    }


def serve(cfg: Config, host: str | None = None, port: int | None = None, config_file: Path | None = None) -> None:
    import uvicorn

    host = host or cfg.web.host
    port = port or cfg.web.port
    app = create_app(cfg, config_file)
    if not (cfg.web.pin or os.environ.get("RASHID_PIN")):
        log.warning("Keine PIN gesetzt – jeder im Netzwerk kann die App öffnen. Tipp: RASHID_PIN=1234 rashid web")
    for a in _addresses(port):
        log.info("%s: %s", a["label"], a["url"])
    uvicorn.run(app, host=host, port=port, log_level="warning")
