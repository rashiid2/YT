"""Bibliothek: Musik (mit Stimmungen in music.yaml), Soundeffekte und Bilder.

Die App schreibt dieselben Ordner und dieselbe music.yaml, die auch die Kommandozeile nutzt –
es gibt nur EINE Bibliothek.
"""

from __future__ import annotations

import re
import threading
import unicodedata
from pathlib import Path

import yaml

from ..config import REPO_ROOT, Config
from ..music import AUDIO_EXTS

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
KINDS = ("music", "sfx", "images")
_lock = threading.Lock()

# Stimmungen, die der Regisseur kennt (eigene sind erlaubt)
KNOWN_MOODS = ["default", "nostalgic", "funny", "chill", "emotional", "hype", "busy", "song"]


def _resolve(p: Path) -> Path:
    return p if p.is_absolute() else REPO_ROOT / p


def kind_dir(cfg: Config, kind: str) -> Path:
    if kind == "music":
        return _resolve(cfg.paths.music_dir)
    if kind == "sfx":
        return _resolve(cfg.sfx.user_dir)
    if kind == "images":
        return _resolve(cfg.images.user_dir)
    raise KeyError(kind)


def allowed_exts(kind: str) -> set[str]:
    return IMAGE_EXTS if kind == "images" else AUDIO_EXTS


def safe_name(name: str) -> str:
    """Dateiname ohne Pfadteile/Sonderzeichen; Stichworte bleiben lesbar (Regie sucht per Dateiname)."""
    name = Path(name).name
    stem, ext = Path(name).stem, Path(name).suffix.lower()
    stem = unicodedata.normalize("NFKD", stem)
    stem = stem.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "", stem).strip().replace(" ", "_")
    return (stem or "datei")[:80] + ext


def _read_meta(music_dir: Path) -> dict:
    f = music_dir / "music.yaml"
    if not f.exists():
        return {"tracks": []}
    return yaml.safe_load(f.read_text(encoding="utf-8")) or {"tracks": []}


def _write_meta(music_dir: Path, data: dict) -> None:
    music_dir.mkdir(parents=True, exist_ok=True)
    f = music_dir / "music.yaml"
    tmp = f.with_suffix(".tmp")
    tmp.write_text("# Rashids Musikbibliothek – gepflegt von der App (Bibliothek → Musik)\n"
                   + yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    tmp.replace(f)


def listing(cfg: Config) -> dict:
    out: dict[str, list] = {}
    for kind in KINDS:
        d = kind_dir(cfg, kind)
        files = sorted(p for p in d.iterdir() if p.is_file() and p.suffix.lower() in allowed_exts(kind)) \
            if d.is_dir() else []
        out[kind] = [{"file": p.name, "size": p.stat().st_size} for p in files]
    meta = {str(t.get("file")): t for t in _read_meta(kind_dir(cfg, "music")).get("tracks", [])}
    for item in out["music"]:
        m = meta.get(item["file"], {})
        item.update({"title": m.get("title", ""), "moods": m.get("moods", [cfg.music.default_mood]),
                     "notiz": m.get("notiz", ""), "offset": m.get("offset", 0.0), "gain_db": m.get("gain_db", 0.0)})
    out["known_moods"] = KNOWN_MOODS
    return out


def update_music(cfg: Config, file: str, **fields) -> dict:
    music_dir = kind_dir(cfg, "music")
    if not (music_dir / file).is_file():
        raise KeyError(file)
    with _lock:
        data = _read_meta(music_dir)
        tracks = data.setdefault("tracks", [])
        entry = next((t for t in tracks if str(t.get("file")) == file), None)
        if entry is None:
            entry = {"file": file}
            tracks.append(entry)
        if fields.get("title") is not None:
            entry["title"] = str(fields["title"]).strip()
        if fields.get("moods") is not None:
            moods = [re.sub(r"[^a-z0-9äöü_-]", "", str(m).lower()) for m in fields["moods"]]
            entry["moods"] = [m for m in dict.fromkeys(moods) if m] or [cfg.music.default_mood]
        if fields.get("notiz") is not None:
            entry["notiz"] = str(fields["notiz"]).strip()
        for key in ("offset", "gain_db"):
            if fields.get(key) is not None:
                entry[key] = float(fields[key])
        _write_meta(music_dir, data)
    return entry


def remove(cfg: Config, kind: str, file: str) -> None:
    path = kind_dir(cfg, kind) / Path(file).name
    if not path.is_file():
        raise KeyError(file)
    path.unlink()
    if kind == "music":
        with _lock:
            data = _read_meta(kind_dir(cfg, "music"))
            data["tracks"] = [t for t in data.get("tracks", []) if str(t.get("file")) != path.name]
            _write_meta(kind_dir(cfg, "music"), data)
