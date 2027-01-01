"""Shorts: ganz kurze 9:16-Clips aus den Highlights eines Videos (TikTok, Reels, YouTube Shorts).

Look nach Rashids Beispielen (Dezember 2026): das Querformat-Bild steht mittig auf unscharfem
Hintergrund, oben Kanalhinweis und ein kurzer Hook, unten Untertitel mit farbigem aktuellem Wort.
Jeder Clip zeigt genau einen Moment und dauert etwa 8 bis 20 Sekunden.

Ablauf: Transkript (gleiche Satznummern wie bei der Regie) → Shorts-Plan (Sprachmodell oder Datei)
→ pro Short eine EDL → Renderer.

Shorts-Plan (JSON)::

    {"shorts": [{
      "name": "95-kilo",
      "title": "95 Kilo ohne Aufwärmen?",               # Hook oben, höchstens 2 Zeilen
      "parts": [                                       # Reihenfolge = Reihenfolge im Short
        {"sentences": ["155-156"]},                    # Sätze aus dem Transkript
        {"clip": "153926", "from": 88.0, "to": 92.5},  # Stelle im Rohclip, auch ohne Sprache
        {"clip": "153926", "from": 97.0, "to": 99.0, "gag": true}  # klein auf Schwarz
      ],
      "music": "selection mode",                       # Stichwort, Stimmung oder "aus"
      "post": "Text zum Posten #hashtags"
    }]}

Teile können zusätzlich ``focus_x`` (0–1, Bildmitte beim Zoom), ``zoom`` und ``mute`` tragen.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from .brain import Brain, prompt_block
from .captions import _escape, _ts, build_ass
from .config import Captions, Config
from .config import Shorts as ShortsCfg
from .director import Sentence, split_sentences
from .edl import EDL, Segment, Transition, Word
from .faces import FaceSample, face_in_range, track_faces
from .ingest import clip_id, collect_inputs, extract_audio, probe_all
from .llm import LLMError, chat_json
from .log import get_logger
from .music import load_library, plan_sections
from .planner import map_words_to_output, plan_from_words
from .render import render
from .sfx import plan_sfx
from .transcribe import transcribe

log = get_logger("shorts")

MIN_PIECE = 0.12


# ---------------------------------------------------------------- Plan
class Part(BaseModel):
    clip: str = ""
    start: float | None = Field(default=None, alias="from")
    end: float | None = Field(default=None, alias="to")
    sentences: list[int] = Field(default_factory=list)
    focus_x: float | None = None
    zoom: float | None = None
    mute: bool = False
    gag: bool = False                 # kleines Bild auf Schwarz, für den Moment, in dem es schiefgeht

    model_config = {"populate_by_name": True}

    @field_validator("clip", mode="before")
    @classmethod
    def _clip(cls, v):
        return str(v)

    @field_validator("sentences", mode="before")
    @classmethod
    def _ids(cls, v):
        """``[3, "5-7"]`` → ``[3, 5, 6, 7]`` – die Reihenfolge bleibt erhalten."""
        out: list[int] = []
        for item in v if isinstance(v, list) else [v]:
            a, _, b = str(item).replace(" ", "").partition("-")
            if a.isdigit() and (not b or b.isdigit()):
                out += range(int(a), int(b or a) + 1)
        return out

    @model_validator(mode="after")
    def _complete(self):
        if not self.sentences and not (self.clip and self.start is not None and self.end is not None
                                       and self.end > self.start):
            raise ValueError("Teil braucht \"sentences\" oder \"clip\" mit \"from\" < \"to\"")
        return self


class Short(BaseModel):
    name: str = ""
    title: str = ""
    parts: list[Part] = Field(min_length=1)
    music: str = ""
    music_from: float | None = None   # ab welcher Sekunde im Track
    post: str = ""

    @field_validator("title", mode="before")
    @classmethod
    def _title(cls, v):
        return " ".join(str(x).strip() for x in (v if isinstance(v, list) else [v]))


def parse_plan(raw: dict) -> list[Short]:
    """Ungültige Shorts fliegen raus, statt den ganzen Auftrag zu stoppen."""
    out = []
    for i, item in enumerate(raw.get("shorts", []) if isinstance(raw, dict) else [], 1):
        try:
            out.append(Short.model_validate(item))
        except ValidationError as exc:
            log.warning("Short %d im Plan ist ungültig, übersprungen: %s", i, exc.errors()[0]["msg"])
    return out


SYSTEM = """Du bist Rashids Cutter für TikTok, Reels und YouTube Shorts. Aus dem Transkript seines
YouTube-Vlogs machst du ganz kurze Clips, NUR aus den Highlights. Ziel: Leute sehen den Clip auf TikTok
und wollen danach das ganze Video auf YouTube sehen.

So baust du jeden Short:
- Genau EIN Moment pro Short (Streit, Schock, Rekordversuch, Lacher, Konter), {lo:.0f}–{hi:.0f} Sekunden.
- Aufbau: kurze Ansage, worum es geht (1–3 s), dann sofort der Moment, dann die Reaktion oder Pointe. Schluss.
  Nie mit Begrüßung anfangen, nichts erklären, was man sieht.
- Ein Fremder muss den Clip ohne Vorwissen verstehen und danach wissen wollen, wie es weitergeht.
- "title": Hook, der die ganze Zeit oben steht, max 45 Zeichen, normale Schreibung, ohne Emojis. Eine Frage
  ("Werde ich gescoutet?") oder ein Satz in der dritten Person ("Er hoffte, nicht aus der Kurve zu fliegen").
  Neugierig machen, aber nichts behaupten, was im Video nicht passiert.
- "gag": true bei einem Teil zeigt das Bild klein auf Schwarz. Höchstens einmal pro Short, genau da,
  wo etwas schiefgeht oder peinlich wird.
- "music": Stichwort oder Stimmung aus der Musikbibliothek, "aus" wenn im Clip gesungen wird.
- "post": Text zum Posten, 1 Satz plus 3–5 Hashtags.
- Jeder Short zeigt einen anderen Moment. Lass Sätze weg, die vermutlich falsch transkribiert sind.
- Rashids Regel „keine durchgehenden Untertitel“ gilt nur für lange Videos: Shorts haben immer Untertitel.

"parts" ist die Reihenfolge im Short: {{"sentences": [262, "265-266"]}} für Gesagtes oder
{{"clip": "<Clip-Anker aus der Überschrift>", "from": <Sekunde im Rohclip>, "to": <Sekunde>}} für Action ohne Sprache.

Antworte ausschließlich mit JSON:
{{"shorts": [{{"name": "kurz-ohne-leerzeichen", "title": "...", "parts": [...],
  "music": "...", "post": "..."}}], "antwort": "1–3 Sätze an Rashid: welche Momente und warum"}}"""


def plan(transcript: str, cfg: Config, brain: Brain, count: int, wishes: str = "",
         previous: dict | None = None) -> dict:
    """Sprachmodell wählt die Highlights. ``previous`` + ``wishes`` = Überarbeiten nach Feedback."""
    from .regie import library_summary

    user = f"{library_summary(cfg)}\n\nMach genau {count} Shorts, den stärksten zuerst.\n\n"
    if previous:
        user += f"Bisheriger Shorts-Plan (behalte, was Rashid nicht kritisiert):\n{json.dumps(previous, ensure_ascii=False)}\n\n"
    if wishes.strip():
        user += f"Rashids Wünsche: {wishes.strip()}\n\n"
    system = SYSTEM.format(lo=cfg.shorts.min_seconds, hi=cfg.shorts.max_seconds)
    log.info("Suche die %d besten Highlights …", count)
    raw = chat_json(system + prompt_block(brain.rules("aktiv")), f"{user}Transkript:\n{transcript}", cfg.llm)
    if not parse_plan(raw):
        raise LLMError("Das Sprachmodell hat keinen brauchbaren Shorts-Plan geliefert")
    return raw


# ---------------------------------------------------------------- Schnitt
@dataclass
class Material:
    """Analysiertes Rohmaterial. Satznummern sind identisch mit dem Regie-Transkript."""
    files: list[Path]
    durations: dict[Path, float]
    words: dict[Path, list[Word]]
    segments: list[Segment]
    sentences: list[Sentence]
    transcript: str
    infos: list


def analyze(inputs: list[Path], cfg: Config, work: Path) -> Material:
    from .pipeline import _clip_transitions, _transcript_with_clips

    infos = probe_all(collect_inputs(inputs))
    words: dict[Path, list[Word]] = {}
    segments: list[Segment] = []
    for info in infos:
        audio = extract_audio(info, work / "audio")
        words[info.path] = transcribe(audio, cfg.transcription, work / "transcripts" / f"{clip_id(info.path)}.json")
        segments += plan_from_words(info.path, words[info.path], info.duration, cfg.cutting)
    captions = map_words_to_output(segments, words, cfg.cutting.filler_words)
    sentences = split_sentences(captions, breaks=[t.at for t in _clip_transitions(segments)])
    return Material([i.path for i in infos], {i.path: i.duration for i in infos}, words, segments, sentences,
                    _transcript_with_clips(sentences, segments, infos), infos)


def sentence_segments(ids: list[int], segments: list[Segment], sentences: list[Sentence]) -> list[Segment]:
    """Rohclip-Stücke für die genannten Sätze, ohne Wörter der Nachbarsätze anzuschneiden."""
    pos_of = {s.idx: i for i, s in enumerate(sentences)}
    out: list[Segment] = []
    for idx in ids:
        i = pos_of.get(idx)
        if i is None:
            log.warning("Satz %d gibt es nicht im Transkript – übersprungen", idx)
            continue
        s = sentences[i]
        a = max(s.start - 0.08, sentences[i - 1].end if i else 0.0)
        b = min(s.end + 0.15, sentences[i + 1].start if i + 1 < len(sentences) else s.end + 0.15)
        offset = 0.0
        for seg in segments:
            lo, hi = max(a, offset), min(b, offset + seg.duration)
            if hi - lo >= MIN_PIECE:
                piece = seg.model_copy(update={"src_in": round(seg.src_in + lo - offset, 3),
                                               "src_out": round(seg.src_in + hi - offset, 3)})
                last = out[-1] if out else None
                if last and last.source == piece.source and 0 <= piece.src_in - last.src_out <= 0.12:
                    last.src_out = piece.src_out
                else:
                    out.append(piece)
            offset += seg.duration
    return out


def split_shots(seg: Segment, words: list[Word], max_shot: float) -> list[Segment]:
    """Lange Einstellungen an Wortanfängen teilen – dort springt der Zoom, der Ton läuft nahtlos weiter."""
    if max_shot <= 0 or seg.duration <= max_shot:
        return [seg]
    n = int(seg.duration // max_shot) + 1
    step = seg.duration / n
    cuts = [seg.src_in]
    for k in range(1, n):
        want = seg.src_in + k * step
        starts = [w.start for w in words if abs(w.start - want) <= step * 0.35]
        cut = min(starts, key=lambda t: abs(t - want)) if starts else want
        if cut - cuts[-1] >= 0.6 and seg.src_out - cut >= 0.6:
            cuts.append(cut)
    cuts.append(seg.src_out)
    return [seg.model_copy(update={"src_in": round(a, 3), "src_out": round(b, 3)}) for a, b in zip(cuts, cuts[1:])]


def build_segments(short: Short, mat: Material, cfg: ShortsCfg) -> list[tuple[Segment, Part]]:
    out: list[tuple[Segment, Part]] = []
    for part in short.parts:
        if part.sentences:
            segs = sentence_segments(part.sentences, mat.segments, mat.sentences)
        else:
            src = next((f for f in mat.files if part.clip in f.name), None)
            if src is None:
                log.warning("%s: kein Clip passt zu %r – Teil übersprungen", short.name, part.clip)
                continue
            a, b = max(0.0, part.start), min(part.end, mat.durations[src])
            segs = [Segment(source=src, src_in=a, src_out=b)] if b - a >= MIN_PIECE else []
        for seg in segs:
            seg.mute = part.mute
            out += [(s, part) for s in split_shots(seg, mat.words.get(seg.source, []), cfg.max_shot)]
    return out


def frame_shots(shots: list[tuple[Segment, Part]], faces: dict[Path, list[FaceSample]], cfg: ShortsCfg) -> None:
    """Ausschnitt pro Einstellung: Gesicht in die Mitte, Zoomstufe wechselt bei jedem Schnitt."""
    for i, (seg, part) in enumerate(shots):
        samples = faces.get(seg.source, [])
        face = face_in_range(samples, seg.src_in, seg.src_out) or \
            face_in_range(samples, seg.src_in - 1.5, seg.src_out + 1.5)
        seg.layout = "shrink" if part.gag else "blur" if cfg.layout == "blur" else ""
        level = part.zoom or (cfg.zoom_levels[i % len(cfg.zoom_levels)] if cfg.zoom_levels else 1.0)
        if face is not None:
            seg.focus_x, seg.focus_y = round(face.cx, 3), round(face.cy, 3)
            if part.zoom is None and face.h * level > 0.62:
                level = max(1.0, 0.62 / face.h)   # großes Gesicht nicht noch näher
        if part.focus_x is not None:
            seg.focus_x = part.focus_x
        seg.zoom, seg.push = round(level, 3), cfg.push


# ---------------------------------------------------------------- Texte (ASS)
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]")   # libass kann keine farbigen Emojis


def wrap_title(text: str, max_chars: int = 26) -> list[str]:
    """Hook auf höchstens zwei möglichst gleich lange Zeilen verteilen."""
    text = " ".join(_EMOJI.sub("", text).split())
    if len(text) <= max_chars or " " not in text:
        return [text] if text else []
    words = text.split()
    splits = [(" ".join(words[:k]), " ".join(words[k:])) for k in range(1, len(words))]
    return list(min(splits, key=lambda p: max(len(p[0]), len(p[1]))))


def build_text(short: Short, words: list[Word], cap: Captions, cfg: ShortsCfg, width: int, height: int,
               duration: float, breaks: list[float] | None = None) -> str:
    """Untertitel, Kanalhinweis und Hook in einer ASS-Datei."""
    cap = cap.model_copy(update={"font": cfg.font, "outline": 8, "shadow": 3, "uppercase": True,
                                 "highlight_color": cfg.highlight_color, "upcoming_color": cap.color, "short_size": cfg.caption_size,
                                 "short_margin_v": cfg.caption_margin_v})
    head, events = build_ass(words, cap, width, height, "short", breaks).split("\n[Events]\n")
    base = "0,0,0,0,100,100,0,0"
    styles = (f"Style: Handle,{cfg.font},{round(height * 0.027)},&H00FFFFFF,&H00FFFFFF,&H50000000,&H90000000,"
              f"{base},1,3,2,5,40,40,0,1\n"
              # BorderStyle 3 = Kasten in OutlineColour: schwarze Schrift auf Weiß
              f"Style: Hook,{cfg.font},{round(height * 0.028)},&H00000000,&H00000000,&H00FFFFFF,&H00FFFFFF,"
              f"{base},3,12,0,5,40,40,0,1\n")
    lines = []
    y = int(height * 0.155)
    if cfg.handle.strip():
        lines.append(f"Dialogue: 1,{_ts(0)},{_ts(duration)},Handle,,0,0,0,,{{\\pos({width // 2},{y})}}"
                     f"{_escape(cfg.handle.strip())}")
    y += int(height * 0.038)
    for line in wrap_title(short.title):
        size = min(round(height * 0.028), int((width - 160) / max(1, len(line)) / 0.62))
        lines.append(f"Dialogue: 2,{_ts(0)},{_ts(duration)},Hook,,0,0,0,,{{\\pos({width // 2},{y})\\fs{size}}}"
                     f"{_escape(line)}")
        y += int(height * 0.036)
    return f"{head}{styles}\n[Events]\n{events}" + "\n".join(lines) + "\n"


# ---------------------------------------------------------------- Rendern
def slug(text: str) -> str:
    s = text.lower().translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}))
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:40] or "short"


def build_edl(short: Short, mat: Material, cfg: Config, work: Path, tracks: list) -> EDL | None:
    sc = cfg.shorts
    shots = build_segments(short, mat, sc)
    if not shots:
        return None
    used = {s.source for s, _ in shots}
    faces = {i.path: track_faces(i, work / "faces", cfg.zoom.face_sample_fps) for i in mat.infos if i.path in used}
    frame_shots(shots, faces, sc)
    fps = cfg.render.fps
    segments = [s for s, _ in shots]
    for s in segments:   # auf Frames runden, bevor die Untertitel darauf aufbauen
        s.src_in, s.src_out = round(s.src_in * fps) / fps, round(s.src_out * fps) / fps
    body = sum(s.duration for s in segments)
    if not sc.min_seconds <= body <= sc.max_seconds:
        log.warning("Short „%s“ ist %.1f s lang (gewünscht %.0f–%.0f s)", short.name, body,
                    sc.min_seconds, sc.max_seconds)
    # Whoosh + Flash nur bei echten Sprüngen, nicht bei Zoom-Schnitten in derselben Einstellung
    jumps, pos = [], 0.0
    for prev, seg in zip(segments, segments[1:]):
        pos += prev.duration
        if seg.source != prev.source or abs(seg.src_in - prev.src_out) > 3.0:
            jumps.append(round(pos, 3))
    sfx = []
    if cfg.sfx.enabled:
        user = cfg.sfx.user_dir if cfg.sfx.user_dir.is_absolute() else _root() / cfg.sfx.user_dir
        sfx = plan_sfx([], user, work / "sfx", cfg.sfx.gain_db, segments, jumps)
    music = []
    if cfg.music.enabled and tracks and short.music.strip().lower() not in ("aus", "keine", "off"):
        mood = short.music.strip() or cfg.music.default_mood
        music = plan_sections(body, tracks, [(0.0, mood)], cfg.music.default_mood, cfg.music, seed=short.name)
        if music and short.music_from is not None:
            music[0].offset = short.music_from
    return EDL(format="short", segments=segments, music=music, sfx=sfx,
               captions=map_words_to_output(segments, mat.words, cfg.cutting.filler_words),
               transitions=[Transition(at=t) for t in jumps])


def _root() -> Path:
    from .config import REPO_ROOT
    return REPO_ROOT


def make_shorts(mat: Material, raw_plan: dict, cfg: Config, work: Path, out_dir: Path, name: str) -> list[Path]:
    """Rendert alle Shorts des Plans und schreibt ``<name>.shorts.json`` (Dateien, Titel, Post-Texte)."""
    shorts = parse_plan(raw_plan)
    if not shorts:
        raise ValueError("Der Shorts-Plan enthält keinen gültigen Short")
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg = cfg.model_copy(deep=True)
    if not cfg.transitions.flash_on_clip_change:
        cfg.transitions.flash_strength = 0.0
    cfg.transitions.flash_strength = min(cfg.transitions.flash_strength, 0.22)   # große helle Flächen: sanfter
    cfg.look.vignette = False                           # dunkelt sonst den unscharfen Rand ab
    cfg.music.fade_in, cfg.music.fade_out = 0.05, 0.6   # Shorts laufen in Schleife: Musik sofort da
    music_dir = cfg.paths.music_dir if cfg.paths.music_dir.is_absolute() else _root() / cfg.paths.music_dir
    tracks = load_library(music_dir, cfg.music) if cfg.music.enabled else []
    size = cfg.render.short
    outputs, entries = [], []
    for i, short in enumerate(shorts, 1):
        short.name = short.name or short.title or f"short {i}"
        edl = build_edl(short, mat, cfg, work, tracks)
        if edl is None:
            log.warning("Short „%s“ hat kein Material – übersprungen", short.name)
            continue
        stem = f"{name}_{i}_{slug(short.name)}"
        ass = work / "subs" / f"{stem}.ass"
        ass.parent.mkdir(parents=True, exist_ok=True)
        ass.write_text(build_text(short, edl.captions, cfg.captions, cfg.shorts, size.width, size.height,
                                  edl.duration, [t.at for t in edl.transitions]), encoding="utf-8")
        edl.save(out_dir / f"{stem}.edl.json")
        outputs.append(render(edl, cfg, out_dir / f"{stem}.mp4", ass))
        entries.append({"file": f"{stem}.mp4", "title": short.title, "post": short.post,
                        "duration": round(edl.duration, 1)})
    if not outputs:
        raise ValueError("Kein Short konnte gerendert werden – passen Satznummern und Clips zum Material?")
    (out_dir / f"{name}.shorts.json").write_text(json.dumps(
        {"antwort": str(raw_plan.get("antwort", "")), "shorts": entries, "plan": raw_plan},
        ensure_ascii=False, indent=1), encoding="utf-8")
    return outputs
