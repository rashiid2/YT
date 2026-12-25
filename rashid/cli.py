"""Kommandozeile: `rashid edit`, `rashid render`, `rashid regie`, `rashid shorts`, `rashid web`, `rashid music`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import load_config
from .log import get_logger, setup_logging

log = get_logger("cli")


def _cmd_edit(args: argparse.Namespace) -> None:
    from .pipeline import EditOptions, edit

    cfg = load_config(args.config)
    if args.no_llm:
        cfg.llm.enabled = False
    formats = ("long", "short") if args.format == "both" else (args.format,)
    outputs = edit(args.inputs, cfg, EditOptions(
        formats=formats, name=args.name, mood=args.mood, music=not args.no_music,
        captions=not args.no_captions, use_transcript=not args.no_transcript,
        graphics=not args.no_graphics, direction_file=args.direction,
        transcript_only=args.transcript_only,
    ))
    for out in outputs:
        print(out)


def _cmd_render(args: argparse.Namespace) -> None:
    from .config import REPO_ROOT
    from .edl import EDL
    from .pipeline import render_edl

    cfg = load_config(args.config)
    edl = EDL.load(args.edl)
    output = args.output or args.edl.with_name(args.edl.name.replace(".edl.json", "") + ".mp4")
    work = cfg.paths.work_dir if cfg.paths.work_dir.is_absolute() else REPO_ROOT / cfg.paths.work_dir
    print(render_edl(edl, cfg, output, work, captions=not args.no_captions))


def _cmd_regie(args: argparse.Namespace) -> None:
    import json

    from . import regie

    cfg = load_config(args.config)
    brain = regie.brain_for(cfg)
    transcript = args.transcript.read_text(encoding="utf-8")
    if args.previous:
        previous = json.loads(args.previous.read_text(encoding="utf-8"))
        feedback = args.feedback_file.read_text(encoding="utf-8") if args.feedback_file else (args.feedback or "")
        if not feedback.strip():
            raise ValueError("Zum Überarbeiten braucht der Regisseur Feedback (--feedback oder --feedback-file)")
        history = json.loads(args.history.read_text(encoding="utf-8")) if args.history else []
        old = args.previous_transcript.read_text(encoding="utf-8") if args.previous_transcript else None
        result = regie.revise(transcript, previous, feedback, cfg, brain, history, old)
    else:
        result = regie.plan(transcript, cfg, brain, args.feedback or "")
    print(regie.save_result(result, args.output))
    if result.antwort:
        log.info("Regisseur: %s", result.antwort)


def _cmd_shorts(args: argparse.Namespace) -> None:
    import json

    from . import regie, shorts
    from .config import REPO_ROOT

    cfg = load_config(args.config)
    root = lambda p: p if p.is_absolute() else REPO_ROOT / p  # noqa: E731
    work, out_dir = root(cfg.paths.work_dir), root(cfg.paths.output_dir)
    mat = shorts.analyze(args.inputs, cfg, work)
    if args.plan:
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
    else:
        wishes = args.wishes_file.read_text(encoding="utf-8") if args.wishes_file else (args.wishes or "")
        previous = json.loads(args.previous.read_text(encoding="utf-8")) if args.previous else None
        plan = shorts.plan(mat.transcript, cfg, regie.brain_for(cfg), args.count or cfg.shorts.count, wishes,
                           previous)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{args.name}.plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1),
                                                        encoding="utf-8")
    for out in shorts.make_shorts(mat, plan, cfg, work, out_dir, args.name):
        print(out)


def _cmd_web(args: argparse.Namespace) -> None:
    from .web.server import serve

    serve(load_config(args.config), host=args.host, port=args.port, config_file=args.config)


def _cmd_music(args: argparse.Namespace) -> None:
    from .config import REPO_ROOT
    from .music import load_library

    cfg = load_config(args.config)
    music_dir = cfg.paths.music_dir if cfg.paths.music_dir.is_absolute() else REPO_ROOT / cfg.paths.music_dir
    tracks = load_library(music_dir, cfg.music)
    if not tracks:
        print(f"Keine Tracks in {music_dir}")
    for t in tracks:
        print(f"{t.file.name:40s} {t.duration:7.1f} s  {t.lufs:6.1f} LUFS  Stimmung: {', '.join(t.moods)}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="rashid", description="Rashid – lokaler KI-Videoschnitt-Agent")
    p.add_argument("-v", "--verbose", action="store_true", help="Debug-Ausgaben")
    p.add_argument("--config", type=Path, help="zusätzliche YAML-Konfiguration")
    sub = p.add_subparsers(dest="command", required=True)

    e = sub.add_parser("edit", help="Rohclips automatisch schneiden und rendern")
    e.add_argument("inputs", nargs="+", type=Path, help="Videodateien oder Ordner (in Aufnahme-Reihenfolge)")
    e.add_argument("--format", choices=["long", "short", "both"], default="long",
                   help="long = 16:9 für YouTube (Standard), short = 9:16")
    e.add_argument("--name", help="Name der Ausgabedateien")
    e.add_argument("--mood", help="Musik-Stimmung, z. B. nostalgic oder hype")
    e.add_argument("--no-music", action="store_true")
    e.add_argument("--no-captions", action="store_true")
    e.add_argument("--no-graphics", action="store_true", help="keine Motion Graphics")
    e.add_argument("--direction", type=Path,
                   help="Regie-Datei (JSON mit graphics/captions) statt Sprachmodell")
    e.add_argument("--no-transcript", action="store_true",
                   help="ohne Whisper nur nach Stille schneiden (keine Untertitel, keine Füllwörter)")
    e.add_argument("--no-llm", action="store_true",
                   help="ohne Sprachmodell (Untertitel-Stellen per Heuristik, keine KI-Grafiken)")
    e.add_argument("--transcript-only", action="store_true",
                   help="nur transkribieren (Transkript mit Satznummern für die Regie), nicht rendern")
    e.set_defaults(func=_cmd_edit)

    r = sub.add_parser("render", help="eine (ggf. von Hand angepasste) EDL neu rendern")
    r.add_argument("edl", type=Path)
    r.add_argument("-o", "--output", type=Path)
    r.add_argument("--no-captions", action="store_true")
    r.set_defaults(func=_cmd_render)

    g = sub.add_parser("regie", help="Regie per Sprachmodell planen oder nach Feedback überarbeiten")
    g.add_argument("transcript", type=Path, help="Transkript aus `rashid edit --transcript-only`")
    g.add_argument("-o", "--output", type=Path, required=True, help="Ziel-Regiedatei (JSON)")
    g.add_argument("--previous", type=Path, help="bisherige Regie (zum Überarbeiten)")
    g.add_argument("--feedback", help="Feedback bzw. Wünsche als Text")
    g.add_argument("--feedback-file", type=Path, help="Feedback aus Datei")
    g.add_argument("--previous-transcript", type=Path,
                   help="Transkript, auf das sich die bisherige Regie bezieht (wenn neue Clips dazukamen)")
    g.add_argument("--history", type=Path, help="JSON-Liste mit früherem Feedback in diesem Projekt")
    g.set_defaults(func=_cmd_regie)

    s = sub.add_parser("shorts", help="ganz kurze 9:16-Clips aus den Highlights machen (TikTok/Reels/Shorts)")
    s.add_argument("inputs", nargs="+", type=Path, help="Rohclips oder Ordner, wie bei `rashid edit`")
    s.add_argument("--name", default="shorts", help="Name der Ausgabedateien")
    s.add_argument("--count", type=int, help="Anzahl (Standard aus config: 3)")
    s.add_argument("--wishes", help="Wünsche, z. B. \"einer über die Schlange\"")
    s.add_argument("--wishes-file", type=Path, help="Wünsche aus Datei")
    s.add_argument("--previous", type=Path, help="bisheriger Shorts-Plan (zum Überarbeiten mit --wishes)")
    s.add_argument("--plan", type=Path, help="fertiger Shorts-Plan (JSON) statt Sprachmodell")
    s.set_defaults(func=_cmd_shorts)

    w = sub.add_parser("web", help="Web-App starten (im Browser/Handy bedienbar)")
    w.add_argument("--host", help="Adresse (Standard aus config: 0.0.0.0)")
    w.add_argument("--port", type=int, help="Port (Standard 8765)")
    w.set_defaults(func=_cmd_web)

    m = sub.add_parser("music", help="Musikbibliothek anzeigen")
    m.set_defaults(func=_cmd_music)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging(args.verbose)
    try:
        args.func(args)
    except KeyboardInterrupt:
        log.error("Abgebrochen")
        return 130
    except Exception as exc:  # noqa: BLE001 – Top-Level: saubere Fehlermeldung statt Traceback
        if args.verbose:
            log.exception("Fehler")
        else:
            log.error("%s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
