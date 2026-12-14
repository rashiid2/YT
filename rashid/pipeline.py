"""Orchestrierung Phase 1: Ingest → Transkript → Schnitt → Untertitel → Musik → Render."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .captions import write_ass
from .config import Config
from .edl import EDL, Segment, Word
from .director import plan_graphics
from .faces import FaceSample, track_faces
from .graphics import render_all
from .ingest import clip_id, collect_inputs, extract_audio, probe_all
from .log import get_logger
from .music import load_library, plan_music
from .planner import map_words_to_output, plan_from_silence, plan_from_words
from .render import render
from .transcribe import transcribe
from .zoom import plan_zooms

log = get_logger("pipeline")


@dataclass
class EditOptions:
    formats: tuple[str, ...] = ("long", "short")
    name: str | None = None
    mood: str | None = None
    music: bool = True
    captions: bool = True
    use_transcript: bool = True
    graphics: bool = True


def _resolve(cfg_path: Path) -> Path:
    from .config import REPO_ROOT
    return cfg_path if cfg_path.is_absolute() else REPO_ROOT / cfg_path


def edit(inputs: list[Path], cfg: Config, opts: EditOptions) -> list[Path]:
    work = _resolve(cfg.paths.work_dir)
    out_dir = _resolve(cfg.paths.output_dir)
    files = collect_inputs(inputs)
    infos = probe_all(files)
    name = opts.name or files[0].stem[:40]

    segments: list[Segment] = []
    words_by_source: dict[Path, list[Word]] = {}
    for info in infos:
        audio = extract_audio(info, work / "audio")
        if opts.use_transcript:
            words = transcribe(audio, cfg.transcription, work / "transcripts" / f"{clip_id(info.path)}.json")
            words_by_source[info.path] = words
            segments += plan_from_words(info.path, words, info.duration, cfg.cutting)
        else:
            segments += plan_from_silence(info.path, audio, info.duration, cfg.cutting)

    total_in = sum(i.duration for i in infos)
    total_out = sum(s.duration for s in segments)
    log.info("Gesamt: %.1f s Rohmaterial → %.1f s (%.0f %% gekürzt)", total_in, total_out,
             100 * (1 - total_out / total_in) if total_in else 0)

    if "long" in opts.formats and cfg.zoom.enabled:
        faces: dict[Path, list[FaceSample]] = {
            info.path: track_faces(info, work / "faces", cfg.zoom.face_sample_fps) for info in infos
        }
        plan_zooms(segments, faces, cfg.zoom)

    captions = map_words_to_output(segments, words_by_source, cfg.cutting.filler_words)

    graphics = []
    if "long" in opts.formats and opts.graphics:
        graphics = plan_graphics(captions, segments, total_out, cfg)

    music_cues = []
    if opts.music and cfg.music.enabled:
        tracks = load_library(_resolve(cfg.paths.music_dir), cfg.music)
        music_cues = plan_music(total_out, tracks, opts.mood or cfg.music.default_mood, cfg.music, seed=name)

    outputs = []
    for fmt in opts.formats:
        edl = EDL(format=fmt, segments=[s.model_copy() for s in segments], captions=captions, music=music_cues,
                  graphics=graphics if fmt == "long" else [])
        edl_path = out_dir / f"{name}_{fmt}.edl.json"
        edl.save(edl_path)
        outputs.append(render_edl(edl, cfg, out_dir / f"{name}_{fmt}.mp4", work, captions=opts.captions))
        log.info("EDL gespeichert (zum Nachbearbeiten + `rashid render`): %s", edl_path)
    return outputs


def render_edl(edl: EDL, cfg: Config, output: Path, work: Path, captions: bool = True) -> Path:
    ass = None
    if captions and cfg.captions.enabled and edl.captions:
        size = cfg.render.long if edl.format == "long" else cfg.render.short
        ass = write_ass(edl.captions, cfg.captions, size.width, size.height, edl.format,
                        work / "subs" / f"{output.stem}.ass")
    overlays = render_all(edl.graphics, cfg.graphics, work / "graphics") if edl.graphics else []
    return render(edl, cfg, output, ass, overlays)
