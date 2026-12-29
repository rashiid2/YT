"""Konfiguration laden (YAML) und typisiert validieren."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = REPO_ROOT / "config" / "default.yaml"
LOCAL_CONFIG = REPO_ROOT / "config" / "local.yaml"


class Paths(BaseModel):
    work_dir: Path = Path("work")
    output_dir: Path = Path("output")
    music_dir: Path = Path("library/music")


class Transcription(BaseModel):
    backend: Literal["auto", "mlx", "faster-whisper"] = "auto"
    language: str = "de"
    mlx_model: str = "mlx-community/whisper-large-v3-turbo"
    faster_whisper_model: str = "large-v3-turbo"
    initial_prompt: str = ""
    vocabulary: list[str] = Field(default_factory=list)
    corrections: dict[str, str] = Field(default_factory=dict)


class Cutting(BaseModel):
    filler_words: list[str] = Field(default_factory=list)
    max_pause: float = 0.30
    pad_before: float = 0.06
    pad_after: float = 0.10
    min_segment: float = 0.25
    audio_fade: float = 0.012
    silence_db: float = -35
    silence_min: float = 0.35


class Captions(BaseModel):
    enabled: bool = True
    mode: Literal["all", "highlights"] = "highlights"
    highlight_every: float = 10.0
    max_words: int = 4
    max_chars: int = 26
    short_max_words: int = 3       # 9:16 ist schmal: kürzere Einblendungen
    short_max_chars: int = 15
    font: str = "Arial Black"
    uppercase: bool = True
    color: str = "&H00FFFFFF"
    upcoming_color: str = "&H66FFFFFF"
    highlight_color: str = "&H004A3BFF"
    outline_color: str = "&H00000000"
    outline: int = 6
    shadow: int = 2
    pop_ms: int = 90
    short_size: float = 0.047
    short_margin_v: float = 0.30
    long_size: float = 0.048
    long_margin_v: float = 0.07


class Music(BaseModel):
    enabled: bool = True
    default_mood: str = "default"
    voice_lufs: float = -16
    relative_db: float = -14
    duck_threshold: float = 0.03
    duck_ratio: float = 8
    duck_attack_ms: float = 20
    duck_release_ms: float = 400
    fade_in: float = 1.0
    montage_boost_db: float = 13.0  # Musik-Edit: Song so viel lauter, wo nur er läuft
    fade_out: float = 2.0


class Zoom(BaseModel):
    enabled: bool = True
    punch_in: float = 1.12
    min_segment: float = 1.2
    max_face_height: float = 0.62
    push: float = 0.04          # langsames Reinfahren pro Abschnitt (0 = aus)
    face_sample_fps: float = 2.0


class BRoll(BaseModel):
    enabled: bool = False
    dirs: list[Path] = Field(default_factory=lambda: [Path("library/broll"), Path("library/images")])
    default_duration: float = 1.8


class Look(BaseModel):
    preset: Literal["none", "cinematic", "warm", "punchy"] = "cinematic"
    lut_file: Path | None = None  # eigene .cube-LUT (überschreibt preset)
    lut_strength: float = 1.0
    vignette: bool = True
    auto_exposure: bool = True      # dunkle Abschnitte aufhellen (Gamma pro Abschnitt)
    exposure_target: float = 0.36   # Helligkeit (0–1), ab der nichts mehr verändert wird
    max_gamma: float = 1.5


class Transitions(BaseModel):
    flash_on_clip_change: bool = True
    flash_strength: float = 0.55


class Images(BaseModel):
    enabled: bool = True
    backend: Literal["auto", "mflux", "diffusers"] = "auto"
    size: int = 768
    mflux_steps: int = 4
    diffusers_model: str = "stabilityai/sd-turbo"
    diffusers_steps: int = 2
    user_dir: Path = Path("library/images")
    cache_dir: Path = Path("library/generated")


class Maps(BaseModel):
    enabled: bool = True
    home: str = "Fulda"
    places_file: Path = Path("config/places.yaml")


class SFX(BaseModel):
    enabled: bool = True
    gain_db: float = -10
    user_dir: Path = Path("library/sfx")


class LLM(BaseModel):
    enabled: bool = True
    backend: Literal["openai", "claude-cli"] = "openai"
    claude_model: str = "sonnet"
    # OpenAI-kompatibler Endpunkt; Standard = Ollama lokal auf dem Mac
    base_url: str = "http://localhost:11434/v1"
    model: str = "qwen3:8b"
    temperature: float = 0.2
    timeout: float = 900
    max_context: int = 32768    # Obergrenze Kontextfenster bei Ollama (16 GB RAM)
    num_predict: int = 4096     # Ollama: maximale Antwortlänge in Tokens
    chunk_tokens: int = 6000    # lokales Modell: lange Transkripte in Teile dieser Größe planen (0 = nie)
    keep_alive: int | str = 0   # Ollama: Modell nach der Antwort entladen, damit das Rendern den RAM hat
    no_think: bool = True  # Qwen3: "Denk-Modus" aus → viel schneller, reicht für diese Aufgabe


class Graphics(BaseModel):
    enabled: bool = True
    node_dir: Path = Path("graphics")
    browser_executable: str | None = None  # leer = Remotion lädt eigenen Browser
    min_gap: float = 4.5        # Mindestabstand zwischen zwei Grafiken (Sekunden)
    max_per_minute: float = 8.0


class Shorts(BaseModel):
    """Ganz kurze 9:16-Highlight-Clips, die auf das YouTube-Video neugierig machen (rashid/shorts.py)."""
    count: int = 3
    min_seconds: float = 8
    max_seconds: float = 20
    layout: Literal["blur", "full"] = "blur"   # blur = Querformat mittig, unscharfer Hintergrund
    handle: str = ""                    # Kanalhinweis oben, z. B. "YT: rashiidKT" (leer = keiner)
    font: str = "Montserrat Black"      # liegt in rashid/assets/fonts
    highlight_color: str = "&H00E9E26F" # aktuelles Wort (türkis wie in Rashids TikToks)
    caption_size: float = 0.040
    caption_margin_v: float = 0.21      # über der TikTok-Leiste, unter dem Videofenster
    max_shot: float = 2.6               # längere Einstellungen bekommen einen Zoom-Schnitt
    zoom_levels: list[float] = Field(default_factory=lambda: [1.0, 1.4])
    push: float = 0.04


class BrainCfg(BaseModel):
    file: Path = Path("library/brain/regeln.yaml")   # Rashids gelernte Regeln (siehe rashid/brain.py)


class Web(BaseModel):
    data_dir: Path = Path("data")        # Projekte, hochgeladene Clips, Datenbank der App
    host: str = "0.0.0.0"
    port: int = 8765
    pin: str = ""                        # leer = RASHID_PIN aus der Umgebung; beides leer = kein Schutz
    max_parallel_jobs: int = 1           # 16 GB RAM: immer nur ein Schnitt gleichzeitig


class Size(BaseModel):
    width: int
    height: int


class Render(BaseModel):
    encoder: Literal["auto", "videotoolbox", "x264"] = "auto"
    fps: int = 30
    long: Size = Size(width=1920, height=1080)
    short: Size = Size(width=1080, height=1920)
    videotoolbox_bitrate: str = "16M"
    x264_crf: int = 20
    x264_preset: str = "medium"
    audio_bitrate: str = "192k"
    loudness_lufs: float = -14
    chunk_seconds: float = 90   # lange Videos in Abschnitten rendern (0 = immer ein Durchlauf)
    chunk_parallel: int = 1     # Abschnitte gleichzeitig (mehr = schneller, braucht mehr RAM)


class Config(BaseModel):
    paths: Paths = Paths()
    transcription: Transcription = Transcription()
    cutting: Cutting = Cutting()
    captions: Captions = Captions()
    music: Music = Music()
    zoom: Zoom = Zoom()
    llm: LLM = LLM()
    graphics: Graphics = Graphics()
    sfx: SFX = SFX()
    look: Look = Look()
    broll: BRoll = BRoll()
    transitions: Transitions = Transitions()
    images: Images = Images()
    maps: Maps = Maps()
    render: Render = Render()
    shorts: Shorts = Shorts()
    brain: BrainCfg = BrainCfg()
    web: Web = Web()


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _read_yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Konfigurationsdatei {path} muss ein YAML-Mapping enthalten")
    return data


def load_config(extra: Path | None = None) -> Config:
    """Lädt default.yaml, dann config/local.yaml (falls vorhanden), dann ``extra``."""
    data: dict[str, Any] = {}
    for path in (DEFAULT_CONFIG, LOCAL_CONFIG, extra):
        if path is not None and path.exists():
            data = _deep_merge(data, _read_yaml(path))
        elif path is extra and extra is not None:
            raise FileNotFoundError(f"Konfigurationsdatei nicht gefunden: {extra}")
    return Config.model_validate(data)
