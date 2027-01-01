"""Bilder für Bildkarten: eigene Bilder (library/images) oder lokal generiert.

Backends (kostenlos, lokal):
- ``mflux``: FLUX.1-schnell auf Apple Silicon (MLX), beste Qualität auf dem Mac.
- ``diffusers``: SD-Turbo auf CPU, Fallback auf jedem Rechner (schneller, einfacher).
Ergebnisse werden pro Prompt gecacht.
"""

from __future__ import annotations

import hashlib
import platform
import re
import shutil
import subprocess
from pathlib import Path

from .config import Images
from .log import get_logger

log = get_logger("images")

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_STYLE = ", professional food and lifestyle photography, vibrant colors, shallow depth of field, high detail"


def _tokens(text: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9äöüß]+", text.lower()) if len(t) > 2}


def find_own_image(query: str, user_dir: Path) -> Path | None:
    """Sucht in Rashids Bildordner per Dateiname (z. B. 'nhas_chicken_box.jpg' für 'Chicken Box')."""
    if not query or not user_dir.is_dir():
        return None
    q = _tokens(query)
    best, score = None, 0
    for f in user_dir.rglob("*"):
        if f.suffix.lower() in IMAGE_EXTS:
            s = len(q & _tokens(f.stem))
            if s > score:
                best, score = f, s
    return best


def _backend(cfg: Images) -> str:
    if cfg.backend != "auto":
        return cfg.backend
    if platform.system() == "Darwin" and platform.machine() == "arm64" and _mflux_exe():
        return "mflux"
    return "diffusers"


def _mflux_exe() -> str | None:
    """mflux-generate liegt in der venv – auch finden, wenn die venv nicht im PATH ist (launchd)."""
    import sys

    return shutil.which("mflux-generate") or shutil.which("mflux-generate", path=str(Path(sys.executable).parent))


_PIPE = None


def _gen_diffusers(prompt: str, out: Path, cfg: Images) -> None:
    global _PIPE
    import torch
    from diffusers import AutoPipelineForText2Image

    if _PIPE is None:
        log.info("Lade Bildmodell %s …", cfg.diffusers_model)
        _PIPE = AutoPipelineForText2Image.from_pretrained(cfg.diffusers_model, variant="fp16",
                                                          torch_dtype=torch.float32)
    gen = torch.Generator().manual_seed(int(hashlib.sha1(prompt.encode()).hexdigest()[:8], 16))
    img = _PIPE(prompt=prompt + _STYLE, num_inference_steps=cfg.diffusers_steps, guidance_scale=0.0,
                width=512, height=512, generator=gen).images[0]  # SD-Turbo ist auf 512 px trainiert
    img.save(out)


def _gen_mflux(prompt: str, out: Path, cfg: Images) -> None:
    cmd = [_mflux_exe() or "mflux-generate", "--model", "schnell", "--prompt", prompt + _STYLE, "--steps", str(cfg.mflux_steps),
           "-q", "4", "--width", str(cfg.size), "--height", str(cfg.size), "--seed",
           str(int(hashlib.sha1(prompt.encode()).hexdigest()[:6], 16)), "--output", str(out)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not out.exists():
        raise RuntimeError(f"mflux fehlgeschlagen: {proc.stderr[-800:]}")


def generate(prompt: str, cfg: Images, cache_dir: Path) -> Path:
    key = hashlib.sha1(f"{cfg.backend}|{prompt}".encode()).hexdigest()[:12]
    out = cache_dir / f"gen-{key}.png"
    if out.exists():
        return out
    cache_dir.mkdir(parents=True, exist_ok=True)
    backend = _backend(cfg)
    log.info("Generiere Bild (%s): %s", backend, prompt)
    tmp = out.with_name(out.stem + ".part.png")
    (_gen_mflux if backend == "mflux" else _gen_diffusers)(prompt, tmp, cfg)
    tmp.replace(out)
    return out


def resolve_image(query: str, prompt: str, cfg: Images, user_dir: Path, cache_dir: Path) -> Path | None:
    """Erst eigene Bilder, dann generieren. ``None`` wenn nichts geht (Grafik entfällt)."""
    own = find_own_image(query, user_dir)
    if own is not None:
        log.info("Eigenes Bild für '%s': %s", query, own.name)
        return own
    if not prompt:
        return None
    try:
        return generate(prompt, cfg, cache_dir)
    except Exception as exc:  # noqa: BLE001 – Bildgenerierung darf das Video nie blockieren
        log.warning("Bild konnte nicht erzeugt werden (%s) – Bildkarte entfällt", exc)
        return None
