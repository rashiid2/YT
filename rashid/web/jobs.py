"""Auftrags-Worker: führt Schnitt-Aufträge nacheinander im Hintergrund aus.

Jeder Schritt läuft als eigener Prozess (`python -m rashid …`). Das hält den Server schlank,
gibt Speicher nach jedem Schritt zuverlässig frei (16 GB RAM!) und macht Abbrechen einfach.

Auftragsarten:
- ``erste_version``: Transkript → Regie planen (Sprachmodell + Gedächtnis) → rendern
- ``feedback``:      Transkript → Regie nach Feedback überarbeiten → rendern → Regelvorschläge ins Gedächtnis
- ``neu_rendern``:   von Hand bearbeitete Regie rendern
- ``shorts``:        Highlights aussuchen → mehrere kurze 9:16-Clips rendern
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

import yaml

from ..brain import Brain
from ..config import REPO_ROOT, Config
from ..log import get_logger
from .store import Store, now

log = get_logger("web.jobs")

STEP_LABELS = {
    "transkript": "Transkribieren",
    "regie": "Regie planen",
    "render": "Video rendern",
    "shorts": "Shorts bauen",
}


class JobError(RuntimeError):
    pass


class Cancelled(JobError):
    pass


def _last_error(logf: Path) -> str:
    """Letzte Fehlerzeile aus dem Protokoll – damit Rashid in der App sofort sieht, was los ist."""
    try:
        with logf.open("rb") as fh:
            fh.seek(max(0, logf.stat().st_size - 20000))
            lines = fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return "Details im Protokoll"
    for i in range(len(lines) - 1, -1, -1):
        line = lines[i]
        if " ERROR " in line or line.startswith(("Traceback", "FEHLER")):
            msg = line.split(": ", 1)[-1].strip()
            # ffmpeg-Fehler: der eigentliche Grund steht in den Zeilen danach ("No such filter: 'ass'")
            follow = [ln.strip() for ln in lines[i + 1:i + 6] if ln.strip() and not ln.startswith(("---", "==="))]
            if follow and (msg.endswith(":") or len(msg) < 40):
                msg = f"{msg} {' / '.join(follow[:3])}"
            return msg[:500]
    return "Details im Protokoll"


def _child_env() -> dict:
    """Umgebung für Schritte: venv-Programme (mflux-generate …) und Homebrew immer im PATH.

    Per launchd gestartet ist der PATH minimal – dann fand Rashid z. B. mflux nicht und die
    Bildkarten fielen weg.
    """
    venv_bin = str(Path(sys.executable).parent)
    extra = [venv_bin, "/opt/homebrew/bin", "/usr/local/bin"]
    path = os.environ.get("PATH", "/usr/bin:/bin").split(os.pathsep)
    return {**os.environ, "PYTHONUNBUFFERED": "1",
            "PATH": os.pathsep.join(dict.fromkeys(extra + path))}


class Worker:
    def __init__(self, store: Store, cfg: Config, brain: Brain, config_file: Path | None = None):
        self.store = store
        self.cfg = cfg
        self.brain = brain
        self.config_file = config_file
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._procs: dict[str, subprocess.Popen] = {}
        self._cancelled: set[str] = set()
        self._thread: threading.Thread | None = None

    # -- Steuerung -------------------------------------------------------------
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="rashid-worker", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        for jid in list(self._procs):
            self.cancel(jid)

    def notify(self) -> None:
        self._wake.set()

    def cancel(self, jid: str) -> bool:
        job = self.store.job(jid)
        if job["status"] == "queued":
            self.store.update_job(jid, status="cancelled", finished=now(), error="Abgebrochen")
            return True
        if job["status"] != "running":
            return False
        self._cancelled.add(jid)
        proc = self._procs.get(jid)
        if proc and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                proc.terminate()
        return True

    def log_path(self, job: dict) -> Path:
        return self.store.project_dir(job["project_id"]) / "jobs" / f"{job['id']}.log"

    def _loop(self) -> None:
        while not self._stop.is_set():
            job = self.store.next_queued_job()
            if job is None:
                self._wake.wait(timeout=5)
                self._wake.clear()
                continue
            self._run(job)

    # -- Ausführung ----------------------------------------------------------------
    def _run(self, job: dict) -> None:
        jid = job["id"]
        self.store.update_job(jid, status="running", started=now(), step="Vorbereiten")
        logf = self.log_path(job)
        logf.parent.mkdir(parents=True, exist_ok=True)
        try:
            with logf.open("a", encoding="utf-8") as fh:
                fh.write(f"=== Auftrag {job['kind']} gestartet {now()} ===\n")
            self._preflight(job)
            handler = {"erste_version": self._first, "feedback": self._feedback,
                       "neu_rendern": self._rerender, "shorts": self._shorts}.get(job["kind"])
            if handler is None:
                raise JobError(f"Unbekannte Auftragsart {job['kind']}")
            handler(job, logf)
            self.store.update_job(jid, status="done", step="Fertig", finished=now())
        except Cancelled:
            self.store.update_job(jid, status="cancelled", step="Abgebrochen", finished=now(), error="Abgebrochen")
        except Exception as exc:  # noqa: BLE001 – Fehler landen sichtbar im Auftrag, Worker läuft weiter
            log.exception("Auftrag %s fehlgeschlagen", jid)
            self.store.update_job(jid, status="failed", finished=now(), error=str(exc)[:2000])
            with logf.open("a", encoding="utf-8") as fh:
                fh.write(f"\nFEHLER: {exc}\n")
        finally:
            self._procs.pop(jid, None)
            self._cancelled.discard(jid)

    def _preflight(self, job: dict) -> None:
        """Bekannte Stolpersteine VOR der langen Vorarbeit prüfen (sonst Abbruch erst nach ~40 Minuten)."""
        from ..faces import opencv_status
        from ..ffmpeg import FFmpegError, check_subtitles

        if job["kind"] == "neu_rendern" or self.cfg.captions.enabled:
            try:
                check_subtitles()
            except FFmpegError as exc:
                raise JobError(str(exc)) from exc
        ok, detail = opencv_status()
        if not ok:
            log.warning("Gesichtserkennung nicht verfügbar (%s) – Zooms ohne Gesichtsverfolgung", detail)

    def _exec(self, job: dict, logf: Path, step: str, args: list[str]) -> None:
        if job["id"] in self._cancelled:
            raise Cancelled()
        self.store.update_job(job["id"], step=STEP_LABELS.get(step, step))
        cmd = [sys.executable, "-m", "rashid", "--config", str(self._project_config(job["project_id"])), *args]
        with logf.open("a", encoding="utf-8") as fh:
            fh.write(f"\n--- {STEP_LABELS.get(step, step)} ---\n")
            fh.flush()
            proc = subprocess.Popen(cmd, cwd=REPO_ROOT, stdout=fh, stderr=subprocess.STDOUT,
                                    start_new_session=True, env=_child_env())
            self._procs[job["id"]] = proc
            code = proc.wait()
        if job["id"] in self._cancelled:
            raise Cancelled()
        if code != 0:
            raise JobError(f"{STEP_LABELS.get(step, step)} fehlgeschlagen: {_last_error(logf)}")

    def _project_config(self, pid: str) -> Path:
        """Projekt-Konfiguration = globale Zusatzdatei + eigener Ausgabeordner."""
        out = self.store.project_dir(pid) / "config.yaml"
        data: dict = {}
        if self.config_file and self.config_file.exists():
            data = yaml.safe_load(self.config_file.read_text(encoding="utf-8")) or {}
        data.setdefault("paths", {})["output_dir"] = str((self.store.project_dir(pid) / "output").resolve())
        out.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
        return out

    def _clips(self, pid: str) -> list[str]:
        clips = self.store.clips(pid)
        if not clips:
            raise JobError("Noch keine Clips im Projekt")
        return [str(self.store.project_dir(pid) / "clips" / c["filename"]) for c in clips]

    def _transcript(self, job: dict, logf: Path, n: int) -> Path:
        pid = job["project_id"]
        out = self.store.project_dir(pid) / "output"
        self._exec(job, logf, "transkript", ["edit", *self._clips(pid), "--name", "basis", "--transcript-only"])
        src = out / "basis.transcript.txt"
        if not src.exists():
            raise JobError("Transkript wurde nicht erstellt")
        dst = out / f"transcript_v{n}.txt"
        dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        return dst

    def _render(self, job: dict, logf: Path, n: int, regie: Path | None, no_llm: bool = False) -> None:
        pid = job["project_id"]
        args = ["edit", *self._clips(pid), "--name", f"v{n}"]
        if regie is not None:
            args += ["--direction", str(regie)]
        elif no_llm:
            args.append("--no-llm")
        self._exec(job, logf, "render", args)
        self._register(job, n)

    def _register(self, job: dict, n: int) -> None:
        pid = job["project_id"]
        pdir = self.store.project_dir(pid)
        out = pdir / "output"
        project = self.store.project(pid)
        video = out / f"v{n}_{project['format']}.mp4"
        if not video.exists():
            raise JobError(f"Video v{n} wurde nicht erstellt")
        info_file = out / f"regie_v{n}.info.json"
        info = json.loads(info_file.read_text(encoding="utf-8")) if info_file.exists() else {}
        regie = out / f"v{n}.regie.json"
        duration = 0.0
        try:
            from ..ffmpeg import probe_audio_duration
            duration = probe_audio_duration(video)
        except Exception:  # noqa: BLE001 – Dauer ist nur Anzeige
            pass
        self.store.add_version(pid, n, video=str(video.relative_to(pdir)),
                               regie=str(regie.relative_to(pdir)) if regie.exists() else None,
                               transcript=f"output/transcript_v{n}.txt"
                               if (out / f"transcript_v{n}.txt").exists() else None,
                               antwort=info.get("antwort", ""), fragen=info.get("fragen", []), duration=duration)
        for r in info.get("regeln", []):
            self.brain.add(str(r.get("text", "")), str(r.get("bereich", "sonstiges")), status="vorschlag",
                           quelle=f"Feedback zu „{project['name']}“ v{n - 1}" if job["kind"] == "feedback"
                           else f"„{project['name']}“ v{n}")

    # -- Auftragsarten ----------------------------------------------------------------
    def _first(self, job: dict, logf: Path) -> None:
        pid, n = job["project_id"], job["version"]
        out = self.store.project_dir(pid) / "output"
        transcript = self._transcript(job, logf, n)
        regie = out / f"regie_v{n}.json"
        wishes = self.store.project(pid)["wishes"]
        try:
            args = ["regie", str(transcript), "-o", str(regie)]
            if wishes.strip():
                args += ["--feedback", wishes]
            self._exec(job, logf, "regie", args)
        except Cancelled:
            raise
        except JobError as exc:
            # Ohne Sprachmodell trotzdem ein Video liefern: Standard-Regie der Pipeline – und das sichtbar sagen
            with logf.open("a", encoding="utf-8") as fh:
                fh.write("\nHinweis: Regisseur nicht erreichbar – rendere mit Standard-Regie.\n")
            reason = str(exc).split(": ", 1)[-1]
            (out / f"regie_v{n}.info.json").write_text(json.dumps({
                "antwort": f"Achtung: Der Regisseur ist ausgefallen ({reason}). Diese Version ist nur automatisch "
                           "geschnitten, ohne KI-Regie (keine Kürzung der Story, keine Grafiken). Unter System "
                           "siehst du, ob der Regisseur bereit ist.",
                "regeln": [], "fragen": []}, ensure_ascii=False), encoding="utf-8")
            regie.unlink(missing_ok=True)
            regie = None
        # Ist der Regisseur gerade gescheitert, nicht beim Rendern noch einmal minutenlang auf ihn warten
        self._render(job, logf, n, regie if regie and regie.exists() else None, no_llm=regie is None)

    def _feedback(self, job: dict, logf: Path) -> None:
        pid, n = job["project_id"], job["version"]
        prev = int(job["params"]["from_version"])
        pdir = self.store.project_dir(pid)
        out = pdir / "output"
        transcript = self._transcript(job, logf, n)
        prev_regie = out / f"v{prev}.regie.json"
        if not prev_regie.exists():
            prev_regie = out / f"regie_v{prev}.json"
        if not prev_regie.exists():
            prev_regie.write_text("{}", encoding="utf-8")
        fb = out / f"feedback_v{prev}.txt"
        fb.write_text(job["params"]["feedback"], encoding="utf-8")
        hist = out / f"history_v{n}.json"
        hist.write_text(json.dumps(self.store.feedback_history(pid)[:-1], ensure_ascii=False), encoding="utf-8")
        regie = out / f"regie_v{n}.json"
        args = ["regie", str(transcript), "-o", str(regie), "--previous", str(prev_regie),
                "--feedback-file", str(fb), "--history", str(hist)]
        old_transcript = out / f"transcript_v{prev}.txt"
        if old_transcript.exists() and old_transcript.read_text(encoding="utf-8") != transcript.read_text(encoding="utf-8"):
            args += ["--previous-transcript", str(old_transcript)]
        self._exec(job, logf, "regie", args)
        self._render(job, logf, n, regie)

    def _rerender(self, job: dict, logf: Path) -> None:
        pid, n = job["project_id"], job["version"]
        out = self.store.project_dir(pid) / "output"
        regie = out / f"regie_v{n}.json"
        regie.write_text(json.dumps(job["params"]["regie"], ensure_ascii=False, indent=1), encoding="utf-8")
        self._transcript(job, logf, n)
        self._render(job, logf, n, regie)

    def _shorts(self, job: dict, logf: Path) -> None:
        pid = job["project_id"]
        pdir = self.store.project_dir(pid)
        out = pdir / "output"
        batch = self.store.next_shorts_batch(pid)
        name = f"shorts{batch}"
        wishes = str(job["params"].get("wishes", "")).strip()
        args = ["shorts", *self._clips(pid), "--name", name, "--count", str(job["params"].get("count", 3))]
        if wishes:
            wfile = out / f"{name}.wuensche.txt"
            wfile.write_text(wishes, encoding="utf-8")
            args += ["--wishes-file", str(wfile)]
            previous = out / f"shorts{batch - 1}.plan.json"
            if previous.exists():
                args += ["--previous", str(previous)]
        self._exec(job, logf, "shorts", args)
        manifest = out / f"{name}.shorts.json"
        if not manifest.exists():
            raise JobError("Es wurden keine Shorts erstellt")
        data = json.loads(manifest.read_text(encoding="utf-8"))
        items = [{**s, "video": str((out / s["file"]).relative_to(pdir))} for s in data["shorts"]]
        self.store.add_shorts(pid, batch, items, data.get("antwort", ""), wishes)
