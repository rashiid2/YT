"""Orchestrierung Phase 1: Ingest → Transkript → Schnitt → Untertitel → Musik → Render."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .captions import write_ass
from .config import Config
from .edl import EDL, Segment, Transition, Word
from .director import direct, split_sentences
from .faces import FaceSample, track_faces
from .graphics import render_all
from .sfx import plan_sfx
from .ingest import clip_id, collect_inputs, extract_audio, probe_all
from .log import get_logger
from .music import load_library, plan_music, plan_sections
from .planner import map_words_to_output, plan_from_silence, plan_from_words
from .render import render
from .transcribe import transcribe
from .trim import add_extra, apply_cuts, music_off_ranges, parse_ids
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
    direction_file: Path | None = None
    transcript_only: bool = False   # nur transkribieren (für die Regie), nicht rendern


def _resolve(cfg_path: Path) -> Path:
    from .config import REPO_ROOT
    return cfg_path if cfg_path.is_absolute() else REPO_ROOT / cfg_path


def edit(inputs: list[Path], cfg: Config, opts: EditOptions) -> list[Path]:
    work = _resolve(cfg.paths.work_dir)
    out_dir = _resolve(cfg.paths.output_dir)
    if opts.captions and cfg.captions.enabled and not opts.transcript_only:
        from .ffmpeg import check_subtitles
        check_subtitles()
    files = collect_inputs(inputs)
    infos = probe_all(files)
    name = opts.name or files[0].stem[:40]
    raw = None
    if opts.direction_file is not None:
        import json
        raw = json.loads(opts.direction_file.read_text(encoding="utf-8"))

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

    if isinstance(raw, dict) and raw.get("extra"):
        segments = add_extra(segments, raw["extra"], [i.path for i in infos])
    montage_song = None
    if isinstance(raw, dict) and raw.get("montage"):
        from . import montage
        spec = raw["montage"]
        tracks = load_library(_resolve(cfg.paths.music_dir), cfg.music)
        from .music import find_track
        song = find_track(tracks, str(spec.get("song", "")))
        if song is None:
            log.warning("Musik-Edit: Song %r nicht in der Musikbibliothek – übersprungen", spec.get("song"))
        else:
            section = montage.build(spec, [i.path for i in infos], {i.path: i.duration for i in infos},
                                    words_by_source, cfg.cutting, montage.song_beats(song.file), song.offset,
                                    cfg.render.fps)
            segments = montage.splice(segments, section, montage.montage_clips(spec))
            montage_song = str(spec.get("song"))

    total_in = sum(i.duration for i in infos)
    total_out = sum(s.duration for s in segments)
    log.info("Gesamt: %.1f s Rohmaterial → %.1f s (%.0f %% gekürzt)", total_in, total_out,
             100 * (1 - total_out / total_in) if total_in else 0)

    captions = map_words_to_output(segments, words_by_source, cfg.cutting.filler_words)
    sentences = split_sentences(captions, breaks=[t.at for t in _clip_transitions(segments)])
    out_dir.mkdir(parents=True, exist_ok=True)
    # Transkript (vollständig, mit stabilen Satznummern) für Regie und Kürzungsliste
    (out_dir / f"{name}.transcript.txt").write_text(_transcript_with_clips(sentences, segments, infos),
                                                     encoding="utf-8")
    if opts.transcript_only:
        log.info("Transkript fertig: %s", out_dir / f"{name}.transcript.txt")
        return [out_dir / f"{name}.transcript.txt"]

    hook: list[Segment] = []
    if isinstance(raw, dict) and raw.get("hook"):
        # Hook: diese Sätze zusätzlich ganz an den Anfang (TikTok: stärkste Stelle zuerst)
        from .trim import extract_sentences
        hook = extract_sentences(segments, sentences, parse_ids(raw["hook"]))
    if isinstance(raw, dict) and raw.get("cut"):
        segments, captions, sentences, removed = apply_cuts(segments, captions, sentences,
                                                            parse_ids(raw["cut"]), total_out)
        total_out = sum(s.duration for s in segments)
        (out_dir / f"{name}.gekuerzt.txt").write_text(
            "\n".join(f"[{s.idx}] {s.text}" for s in removed) + "\n", encoding="utf-8")
        log.info("Nach Kürzung: %.1f s", total_out)
    if hook:
        segments = hook + segments
        total_out = sum(s.duration for s in segments)
        captions = map_words_to_output(segments, words_by_source, cfg.cutting.filler_words)
        sentences = split_sentences(captions, breaks=[t.at for t in _clip_transitions(segments)])
        log.info("Hook vorne: %.1f s, gesamt %.1f s", sum(s.duration for s in hook), total_out)

    if cfg.zoom.enabled:
        faces: dict[Path, list[FaceSample]] = {
            info.path: track_faces(info, work / "faces", cfg.zoom.face_sample_fps) for info in infos
        }
        plan_zooms(segments, faces, cfg.zoom)

    if cfg.look.auto_exposure:
        from .exposure import measure, plan_exposure
        used = {s.source for s in segments}
        plan_exposure(segments, {i.path: measure(i, work / "luma") for i in infos if i.path in used}, cfg.look)

    if not opts.graphics:
        cfg = cfg.model_copy(deep=True)
        cfg.graphics.enabled = False
    direction = direct(captions, segments, total_out, cfg, raw, sentences)
    graphics, captions = direction.graphics, direction.captions
    if direction.raw:
        import json
        # Die tatsächlich verwendete Regie sichern – Grundlage für Feedback-Runden in der App
        (out_dir / f"{name}.regie.json").write_text(json.dumps(direction.raw, ensure_ascii=False, indent=1),
                                                    encoding="utf-8")
    graphics = _attach_images(graphics, cfg, work)
    broll = _resolve_broll(direction.broll, cfg)
    clip_changes = [t.at for t in _clip_transitions(segments)]
    transitions = _clip_transitions(segments) if cfg.transitions.flash_on_clip_change else []
    music_off = music_off_ranges(raw.get("music_off"), sentences, clip_changes) if isinstance(raw, dict) else []
    sfx = []
    if cfg.sfx.enabled:
        sfx = plan_sfx(graphics, _resolve(cfg.sfx.user_dir), work / "sfx", cfg.sfx.gain_db, segments,
                       [t.at for t in transitions] + [b.start for b in broll])

    music_cues = []
    if opts.music and cfg.music.enabled:
        tracks = load_library(_resolve(cfg.paths.music_dir), cfg.music)
        sections = _music_sections(raw.get("music") if isinstance(raw, dict) else None, segments, sentences)
        if montage_song:
            from .montage import section_span
            span = section_span(segments)
            if span:
                before = [q for t, q in sections if t <= span[0]]
                sections = [(t, q) for t, q in sections if not span[0] <= t < span[1]]
                sections.append((span[0], montage_song))
                if span[1] < total_out - 1.0 and not any(span[1] - 0.5 <= t <= span[1] + 1.5 for t, _ in sections):
                    sections.append((span[1], before[-1] if before else (opts.mood or cfg.music.default_mood)))
        if sections:
            music_cues = plan_sections(total_out, tracks, sections, opts.mood or cfg.music.default_mood,
                                       cfg.music, seed=name)
        else:
            music_cues = plan_music(total_out, tracks, opts.mood or cfg.music.default_mood, cfg.music, seed=name)

    outputs = []
    for fmt in opts.formats:
        edl = EDL(format=fmt, segments=[s.model_copy() for s in segments], captions=captions, music=music_cues,
                  graphics=graphics if fmt == "long" else [], sfx=sfx if fmt == "long" else [],
                  transitions=transitions, broll=broll if fmt == "long" else [],
                  music_off=music_off)
        edl_path = out_dir / f"{name}_{fmt}.edl.json"
        edl.save(edl_path)
        outputs.append(render_edl(edl, cfg, out_dir / f"{name}_{fmt}.mp4", work, captions=opts.captions))
        log.info("EDL gespeichert (zum Nachbearbeiten + `rashid render`): %s", edl_path)
    return outputs


def clip_label(path: Path) -> str:
    """Kurzer Clip-Anker für die Regie: Uhrzeit aus DJI-Namen (``104834``), sonst der Dateiname."""
    import re

    m = re.match(r"dji_mimo_\d{8}_(\d{6})_", path.name, re.IGNORECASE)
    return m.group(1) if m else path.stem


def _transcript_with_clips(sentences, segments: list[Segment], infos) -> str:
    """Nummerierte Sätze mit Clip-Überschriften (Regie braucht die Clip-Anker für Musik/Extras)."""
    durations = {i.path: i.duration for i in infos}
    starts, pos = [], 0.0
    for seg in segments:
        if not starts or starts[-1][1] != seg.source:
            starts.append((pos, seg.source))
        pos += seg.duration
    lines, k = [], 0
    for s in sentences:
        while k < len(starts) and starts[k][0] <= s.start + 0.05:
            src = starts[k][1]
            lines.append(f"== Clip {clip_label(src)} ({src.name}, Rohlänge {durations.get(src, 0):.0f} s) ==")
            k += 1
        lines.append(f"[{s.idx}] ({s.start:.1f}s) {s.text}")
    return "\n".join(lines) + "\n"


def _music_sections(items, segments: list[Segment], sentences) -> list[tuple[float, str]]:
    """Regie ``"music": [{"clip": "144744", "track": "mii maker"}]`` (oder ``"sentence": 80``)."""
    out = []
    by_idx = {s.idx: s for s in sentences}
    for item in items or []:
        if not isinstance(item, dict) or not item.get("track"):
            continue
        at = None
        if item.get("clip"):
            pos = 0.0
            for seg in segments:
                if str(item["clip"]) in seg.source.name:
                    at = pos
                    break
                pos += seg.duration
        elif str(item.get("sentence", "")).isdigit() and int(item["sentence"]) in by_idx:
            at = max(0.0, by_idx[int(item["sentence"])].start - 0.3)
        if at is None:
            log.warning("Musikwechsel: Stelle %s nicht gefunden", item)
            continue
        out.append((at, str(item["track"])))
    return out


def _clip_transitions(segments: list[Segment]) -> list[Transition]:
    """Szenenwechsel = Stelle, an der ein neuer Rohclip beginnt."""
    out, pos = [], 0.0
    for prev, seg in zip(segments, segments[1:]):
        pos += prev.duration
        if seg.source != prev.source:
            out.append(Transition(at=round(pos, 3)))
    return out


def _resolve_broll(requests: list[dict], cfg: Config) -> list:
    from .broll import find_broll
    from .edl import BRollCue

    dirs = [_resolve(d) for d in cfg.broll.dirs]
    out = []
    for r in requests:
        f = find_broll(r["query"], dirs)
        if f is None:
            log.info("Kein B-Roll für '%s' gefunden – übersprungen", r["query"])
            continue
        log.info("B-Roll ab %.1f s (%.1f s): %s", r["start"], r["duration"], f.name)
        out.append(BRollCue(file=f, start=r["start"], duration=r["duration"], motion=r["motion"], query=r["query"]))
    return out


def _attach_images(graphics: list, cfg: Config, work: Path) -> list:
    """Bildkarten mit eigenem oder generiertem Bild versorgen; ohne Bild entfällt die Karte."""
    from .imagegen import resolve_image

    out = []
    for g in graphics:
        if g.kind == "ImageCard":
            img = resolve_image(g.props.get("query", ""), g.props.get("prompt", ""), cfg.images,
                                _resolve(cfg.images.user_dir), _resolve(cfg.images.cache_dir))
            if img is None:
                continue
            g.props["image"] = str(img)
        out.append(g)
    return out


def render_edl(edl: EDL, cfg: Config, output: Path, work: Path, captions: bool = True) -> Path:
    ass = None
    if captions and cfg.captions.enabled and edl.captions:
        size = cfg.render.long if edl.format == "long" else cfg.render.short
        ass = write_ass(edl.captions, cfg.captions, size.width, size.height, edl.format,
                        work / "subs" / f"{output.stem}.ass")
    overlays = render_all(edl.graphics, cfg.graphics, work / "graphics") if edl.graphics else []
    from .broll import prerender

    size = cfg.render.long if edl.format == "long" else cfg.render.short
    brolls = [(b, prerender(b, size.width, size.height, cfg.render.fps, work / "broll")) for b in edl.broll]
    return render(edl, cfg, output, ass, overlays, brolls)
