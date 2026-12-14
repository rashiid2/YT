"""Motion Graphics: Remotion rendert jede Grafik als transparenten ProRes-4444-Clip.

Die Clips werden gecacht (Hash aus Typ + Props + Dauer) und im Renderer per
``overlay`` an der richtigen Stelle über das Video gelegt.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

from .config import REPO_ROOT, Graphics
from .edl import GraphicCue
from .log import get_logger

log = get_logger("graphics")


class GraphicsUnavailable(RuntimeError):
    pass


def _node_dir(cfg: Graphics) -> Path:
    return cfg.node_dir if cfg.node_dir.is_absolute() else REPO_ROOT / cfg.node_dir


def ensure_ready(cfg: Graphics) -> Path:
    node_dir = _node_dir(cfg)
    if shutil.which("npx") is None:
        raise GraphicsUnavailable("Node.js fehlt (Mac: `brew install node`)")
    if not (node_dir / "node_modules" / "remotion").exists():
        log.info("Installiere Remotion-Abhängigkeiten (einmalig) …")
        proc = subprocess.run(["npm", "install", "--no-audit", "--no-fund"], cwd=node_dir,
                              capture_output=True, text=True)
        if proc.returncode != 0:
            raise GraphicsUnavailable(f"npm install fehlgeschlagen:\n{proc.stderr[-2000:]}")
    return node_dir


def _stage_image(image: Path, node_dir: Path) -> str:
    """Kopiert ein Bild nach graphics/public/assets/, damit Remotion es laden kann."""
    data = image.read_bytes()
    name = f"{hashlib.sha1(data).hexdigest()[:12]}{image.suffix.lower()}"
    target = node_dir / "public" / "assets" / name
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return f"assets/{name}"


def _source_version(node_dir: Path) -> str:
    """Hash der Grafik-Quellen: ändert sich das Design, wird neu gerendert."""
    h = hashlib.sha1()
    for f in sorted((node_dir / "src").rglob("*")):
        if f.is_file():
            h.update(f.read_bytes())
    return h.hexdigest()[:8]


def render_cue(cue: GraphicCue, cfg: Graphics, cache_dir: Path) -> Path:
    props = {**cue.props, "duration": round(cue.duration, 3)}
    if cue.kind == "ImageCard":
        image = Path(props.pop("image", ""))
        if not image.is_file():
            raise GraphicsUnavailable(f"Bild für Bildkarte fehlt: {image}")
        props["src"] = _stage_image(image, _node_dir(cfg))
        props.pop("query", None)
        props.pop("prompt", None)
    version = _source_version(_node_dir(cfg))
    key = hashlib.sha1(json.dumps([cue.kind, props, version], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
    out = cache_dir / f"{cue.kind}-{key}.mov"
    if out.exists():
        return out
    node_dir = ensure_ready(cfg)
    cache_dir.mkdir(parents=True, exist_ok=True)
    props_file = cache_dir / f"{cue.kind}-{key}.json"
    props_file.write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")
    tmp = out.with_name(out.stem + ".part.mov")
    cmd = ["npx", "remotion", "render", "src/index.ts", cue.kind, str(tmp), f"--props={props_file}",
           "--log=error"]
    if cfg.browser_executable:
        cmd.append(f"--browser-executable={cfg.browser_executable}")
    log.info("Rendere Grafik %s (%.1f s) …", cue.kind, cue.duration)
    proc = subprocess.run(cmd, cwd=node_dir, capture_output=True, text=True)
    if proc.returncode != 0 or not tmp.exists():
        raise GraphicsUnavailable(f"Remotion-Render fehlgeschlagen ({cue.kind}):\n{(proc.stderr or proc.stdout)[-2000:]}")
    tmp.replace(out)
    return out


def render_all(cues: list[GraphicCue], cfg: Graphics, cache_dir: Path) -> list[tuple[GraphicCue, Path]]:
    """Rendert alle Grafiken; einzelne Fehler werden geloggt statt das Video zu blockieren."""
    rendered = []
    for cue in cues:
        try:
            rendered.append((cue, render_cue(cue, cfg, cache_dir)))
        except GraphicsUnavailable as exc:
            log.error("%s", exc)
            if "fehlt" in str(exc):
                break
    return rendered
