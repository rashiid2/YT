"""Regisseur: plant die komplette Regie eines Videos und überarbeitet sie nach Rashids Feedback.

Das ist der Arbeitsablauf, den Rashid im Chat mit Claude aufgebaut hat, als Code:

1. Rohclips transkribieren → nummerierte Sätze mit Clip-Überschriften
2. Regisseur schreibt eine Regie-Datei (Kürzungen, Musikwechsel, Grafiken, Untertitel …)
3. Video rendern, Rashid schaut es an und gibt Feedback
4. Regisseur überarbeitet die Regie und leitet aus dem Feedback Regeln fürs Gedächtnis ab

Format der Regie-Datei: siehe ``REGIE_FORMAT`` (wird 1:1 dem Sprachmodell erklärt).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .brain import AREAS, Brain, prompt_block
from .config import REPO_ROOT, Config
from .llm import chat_json, estimate_tokens
from .log import get_logger

log = get_logger("regie")

REGIE_KEYS = ("cut", "extra", "music", "music_off", "graphics", "captions", "hook", "montage")

REGIE_FORMAT = """Regie-Datei (JSON). Satznummern beziehen sich auf das Transkript; Bereiche als "5-9".
- "cut": Sätze, die komplett rausfliegen (langweilig, doppelt, Versprecher, Smalltalk ohne Pointe),
  z. B. [3, "7-12", 40]. Kräftig kürzen, aber die Story muss verständlich bleiben.
- "extra": Bildabschnitte OHNE Sprache, die trotzdem rein sollen (Losfahren, Landschaft, Action):
  [{"clip": "<Clip-Anker>", "from": <Sekunde im Rohclip>, "to": <Sekunde>}].
- "music": Musikwechsel [{"clip": "<Clip-Anker>", "track": "<Stichwort aus dem Tracktitel>"}]
  oder [{"sentence": <Nummer>, "track": "..."}]. Ohne Eintrag läuft der Standard-Track.
- "music_off": Sätze ohne Musik, z. B. ["53-54"] (ernste oder intime Momente).
- "graphics": Grafiken, jeweils {"type": ..., "sentence": <Nummer>, ...}:
  * "kinetic": {"words": ["1-4 GROSSE WÖRTER aus dem Gesagten"]} für Pointen/Emotionen
  * "list": {"title": "max 3 Wörter", "items": [{"icon": "Emoji", "text": "max 5 Wörter"}], "until_sentence": N}
  * "badge": {"icon": "Emoji", "label": "max 3 Wörter", "sublabel": "optional"} für Orte/Personen/Themen
  * "map": {"to": "Stadt", "title": "Heute geht es nach", "pins": [{"name": "Ort", "icon": "Emoji"}]};
    unterwegs zusätzlich {"progress": 0.5, "progress_from": 0.2, "eta": "noch 1 Std"}
  * "celebrate": {"words": ["ANGEKOMMEN!"], "emoji": "🎉"} bei Ankunft/Erfolg
  * "stat": {"title": "...", "value": "100", "label": "...", "note": "...", "highlight": 1}
  * "image": {"query": "Stichworte für Rashids eigene Bilder", "prompt": "englischer Bildprompt",
    "caption": "max 3 Wörter", "sublabel": "optional"}
  Statt "sentence" geht auch {"clip": "<Clip-Anker>", "at": <Sekunde im Rohclip>} für Stellen ohne Sprache.
- "captions": Satznummern mit Untertitel (nur die coolsten Stellen).
- "hook": Satznummern, die zusätzlich ganz an den Anfang kommen (nur Shorts).
- "montage": Musik-Edit mit einem Song, nur wenn Rashid es verlangt:
  {"song": "Stichwort", "parts": [{"talk": true, "clip": "...", "from": 0, "to": 19.6},
   {"clip": "...", "from": 44, "to": 60, "beats": 2}]}
Clip-Anker = die Zahl aus der Clip-Überschrift im Transkript (z. B. "104834")."""

SYSTEM = f"""Du bist Rashids Cutter und Regisseur für seine deutschen YouTube-Vlogs (Creator-Stil:
schnelle Schnitte, Glass-Karten, große animierte Wörter, nostalgische Anime-OSTs, Soundeffekte).
Rashid spricht Deutsch mit englischen Füllwörtern (bro, i guess, maybe) – das ist sein Stil.

{REGIE_FORMAT}

Arbeitsweise:
- Lies das ganze Transkript, verstehe die Story (Anfang, Höhepunkte, Ende) und schneide sie straff.
- Grafiken etwa alle 6–10 Sekunden im fertigen Video, nie zwei gleichzeitig, Typen abwechseln.
- Nur Inhalte, die wirklich gesagt werden. Nichts erfinden. Eigennamen exakt.
- Rashids Regeln (unten) haben IMMER Vorrang vor allem anderen.

Antworte ausschließlich mit JSON:
{{"regie": {{...}}, "antwort": "2–4 Sätze an Rashid auf Deutsch: was du gemacht/geändert hast und warum",
  "regeln": [{{"bereich": "{'|'.join(AREAS)}", "text": "neue allgemeine Regel"}}],
  "fragen": ["optionale Rückfrage an Rashid, wenn etwas unklar ist"]}}
"regeln" nur, wenn Rashids Feedback etwas Allgemeines verrät, das auch für künftige Videos gilt
(nicht für Einmal-Korrekturen wie "Satz 12 raus"). Keine Regel doppeln, die schon existiert."""


@dataclass
class RegieResult:
    regie: dict
    antwort: str = ""
    regeln: list[dict] = field(default_factory=list)
    fragen: list[str] = field(default_factory=list)


def _resolve(p: Path) -> Path:
    return p if p.is_absolute() else REPO_ROOT / p


def library_summary(cfg: Config) -> str:
    """Was der Regisseur an Musik, Bildern und Sounds zur Verfügung hat."""
    from .music import AUDIO_EXTS, load_library

    lines = ["Musikbibliothek (Track-Stichwort → Stimmungen):"]
    try:
        for t in load_library(_resolve(cfg.paths.music_dir), cfg.music):
            lines.append(f"- {t.title or t.file.stem} [{', '.join(t.moods)}]")
    except Exception as exc:  # noqa: BLE001 – Analyse kann ohne ffmpeg scheitern
        log.warning("Musikbibliothek nicht lesbar: %s", exc)
    img_dir = _resolve(cfg.images.user_dir)
    if img_dir.is_dir():
        imgs = sorted(p.stem for p in img_dir.iterdir() if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"})
        if imgs:
            lines.append("Rashids eigene Bilder (für image.query): " + ", ".join(imgs))
    sfx_dir = _resolve(cfg.sfx.user_dir)
    if sfx_dir.is_dir():
        sounds = sorted(p.stem for p in sfx_dir.iterdir() if p.suffix.lower() in AUDIO_EXTS)
        if sounds:
            lines.append("Eigene Soundeffekte: " + ", ".join(sounds))
    return "\n".join(lines)


def clean_regie(raw: dict) -> dict:
    """Nur bekannte Schlüssel behalten; Detailprüfung macht die Pipeline beim Rendern."""
    if not isinstance(raw, dict):
        return {}
    return {k: raw[k] for k in REGIE_KEYS if k in raw and raw[k] not in (None, "", [], {})}


def _parse(raw: dict) -> RegieResult:
    regie = raw.get("regie", raw if any(k in raw for k in REGIE_KEYS) else {})
    regeln = [r for r in raw.get("regeln", []) or [] if isinstance(r, dict) and str(r.get("text", "")).strip()]
    fragen = [str(f) for f in raw.get("fragen", []) or [] if str(f).strip()]
    return RegieResult(clean_regie(regie), str(raw.get("antwort", "")).strip(), regeln, fragen)


# -- Lange Videos: Transkript kompakt machen und in Teilen planen ----------------------------------
_TIME = re.compile(r"^(\[\d+\]) \(\d+(?:\.\d+)?s\) ")
_SENT = re.compile(r"^\[(\d+)\]")
_CLIP = re.compile(r"^== Clip (\S+)")


def compact(transcript: str) -> str:
    """Zeitangaben aus den Satzzeilen entfernen – die Regie arbeitet mit Satznummern (spart ~20 % Tokens)."""
    return "\n".join(_TIME.sub(r"\1 ", line) for line in transcript.splitlines())


@dataclass
class Part:
    text: str
    first: int
    last: int
    clips: list[str]


def split_parts(transcript: str, max_tokens: int) -> list[Part]:
    """An Clip-Grenzen in Teile von höchstens ``max_tokens`` schneiden (ein zu langer Clip wird geteilt)."""
    parts: list[Part] = []
    lines: list[str] = []
    header = ""

    def flush() -> None:
        ids = [int(m.group(1)) for ln in lines if (m := _SENT.match(ln))]
        if ids:
            clips = [m.group(1) for ln in lines if (m := _CLIP.match(ln))]
            parts.append(Part("\n".join(lines), min(ids), max(ids), clips))
        lines.clear()

    for line in transcript.splitlines():
        if _CLIP.match(line):
            header = line
            if lines and estimate_tokens("\n".join(lines)) > max_tokens * 0.8:
                flush()
        elif lines and estimate_tokens("\n".join(lines)) > max_tokens:
            flush()
            if header:
                lines.append(header + " (Fortsetzung)")
        lines.append(line)
    flush()
    if len(parts) > 1 and estimate_tokens(parts[-1].text) < max_tokens * 0.25:
        # winzigen Rest an den vorletzten Teil hängen statt einen eigenen Aufruf zu verschwenden
        tail, prev = parts.pop(), parts.pop()
        parts.append(Part(prev.text + "\n" + tail.text, prev.first, tail.last,
                          list(dict.fromkeys(prev.clips + tail.clips))))
    return parts


def overview(transcript: str, width: int = 70) -> str:
    """Ein Satz pro Clip – damit jeder Teil die ganze Story kennt."""
    out, clip, taken = [], None, False
    for line in transcript.splitlines():
        m = _CLIP.match(line)
        if m:
            clip, taken = m.group(1), False
        elif clip and not taken and _SENT.match(line):
            out.append(f"- Clip {clip}: {line.split('] ', 1)[-1][:width]}")
            taken = True
    return "\n".join(out)


def _ids_in(items, first: int, last: int) -> list:
    from .trim import parse_ids

    ids = sorted(i for i in parse_ids(items or []) if first <= i <= last)
    out, run = [], []
    for i in ids:  # wieder zu Bereichen zusammenfassen ("5-9")
        if run and i == run[-1] + 1:
            run.append(i)
        else:
            if run:
                out.append(run[0] if len(run) == 1 else f"{run[0]}-{run[-1]}")
            run = [i]
    if run:
        out.append(run[0] if len(run) == 1 else f"{run[0]}-{run[-1]}")
    return out


def _in_part(item: dict, part: Part) -> bool:
    if item.get("clip") is not None:
        return str(item["clip"]) in part.clips
    try:
        return part.first <= int(item.get("sentence", -1)) <= part.last
    except (TypeError, ValueError):
        return False


def regie_for_part(regie: dict, part: Part) -> dict:
    """Nur die Teile einer Regie, die in diesen Abschnitt fallen."""
    out: dict = {}
    for key in ("cut", "music_off", "captions", "hook"):
        ids = _ids_in(regie.get(key), part.first, part.last)
        if ids:
            out[key] = ids
    for key in ("graphics", "music", "extra"):
        items = [g for g in regie.get(key, []) or [] if isinstance(g, dict) and _in_part(g, part)]
        if items:
            out[key] = items
    montage = regie.get("montage")
    if isinstance(montage, dict) and any(str(x.get("clip")) in part.clips for x in montage.get("parts", [])):
        out["montage"] = montage
    return out


def merge(results: list[RegieResult]) -> RegieResult:
    regie: dict = {}
    for r in results:
        for key, val in r.regie.items():
            if key == "montage":
                regie.setdefault("montage", val)
            elif isinstance(val, list):
                bucket = regie.setdefault(key, [])
                for item in val:  # Clip-Anker können in zwei Teilen liegen → keine Dubletten
                    if item not in bucket:
                        bucket.append(item)
    seen, regeln = set(), []
    for r in results:
        for rule in r.regeln:
            k = str(rule.get("text", "")).casefold()
            if k not in seen:
                seen.add(k)
                regeln.append(rule)
    fragen = list(dict.fromkeys(f for r in results for f in r.fragen))
    antwort = " ".join(r.antwort for r in results if r.antwort)
    return RegieResult(clean_regie(regie), antwort, regeln, fragen)


def _chunked(cfg: Config, transcript: str) -> list[Part] | None:
    """Teile für das lokale Modell, oder None, wenn das Transkript in einem Stück geht."""
    if cfg.llm.backend == "claude-cli" or cfg.llm.chunk_tokens <= 0:
        return None
    if estimate_tokens(transcript) <= cfg.llm.chunk_tokens * 1.3:
        return None
    parts = split_parts(transcript, cfg.llm.chunk_tokens)
    return parts if len(parts) > 1 else None


def _part_note(k: int, n: int, part: Part, story: str) -> str:
    return (f"LANGES VIDEO: Du planst Teil {k} von {n} (Sätze {part.first}–{part.last}). Plane NUR diesen Teil, "
            "die anderen Teile werden mit denselben Regeln geplant. Verwende nur Satznummern und Clip-Anker aus "
            f"diesem Teil. Die \"antwort\" höchstens 1 Satz.\nÜberblick über das ganze Video:\n{story}\n\n")


def plan(transcript: str, cfg: Config, brain: Brain, wishes: str = "") -> RegieResult:
    """Erste Regie für ein neues Video."""
    transcript = compact(transcript)
    system = SYSTEM + prompt_block(brain.rules("aktiv"))
    head = (f"{library_summary(cfg)}\n\n"
            + (f"Rashids Wünsche für dieses Video: {wishes}\n\n" if wishes.strip() else ""))
    parts = _chunked(cfg, transcript)
    if parts is None:
        log.info("Regisseur plant die erste Version …")
        return _parse(chat_json(system, head + f"Transkript:\n{transcript}", cfg.llm))
    story = overview(transcript)
    results = []
    for k, part in enumerate(parts, 1):
        log.info("Regisseur plant Teil %d/%d (Sätze %d–%d) …", k, len(parts), part.first, part.last)
        raw = chat_json(system, head + _part_note(k, len(parts), part, story) + f"Transkript:\n{part.text}",
                        cfg.llm)
        r = _parse(raw)
        r.regie = regie_for_part(r.regie, part)  # nichts außerhalb des eigenen Teils übernehmen
        results.append(r)
    return merge(results)


def revise(transcript: str, previous: dict, feedback: str, cfg: Config, brain: Brain,
           history: list[str] | None = None, previous_transcript: str | None = None) -> RegieResult:
    """Regie nach Rashids Feedback überarbeiten."""
    transcript = compact(transcript)
    system = SYSTEM + prompt_block(brain.rules("aktiv"))
    past = "\n".join(f"- {h}" for h in (history or [])[-6:])
    head = (f"{library_summary(cfg)}\n\n"
            + (f"Bisheriges Feedback in diesem Projekt:\n{past}\n\n" if past else ""))
    tail = (f"Rashids neues Feedback zur letzten Version:\n{feedback}\n\n"
            "Gib die KOMPLETTE überarbeitete Regie zurück (nicht nur die Änderungen).\n\n")
    parts = _chunked(cfg, transcript)
    if parts is None:
        user = (head + f"Aktuelle Regie:\n{json.dumps(previous, ensure_ascii=False)}\n\n"
                + (("ACHTUNG: Seit der letzten Version sind Clips dazugekommen oder weggefallen, die Satznummern "
                    "haben sich verschoben. Die aktuelle Regie bezieht sich auf DIESES alte Transkript – übertrage "
                    f"alle Entscheidungen auf die neuen Nummern:\n{compact(previous_transcript)}\n\n")
                   if previous_transcript else "")
                + tail + f"Transkript:\n{transcript}")
        log.info("Regisseur überarbeitet die Regie nach Feedback …")
        return _parse(chat_json(system, user, cfg.llm))
    if previous_transcript:
        log.warning("Neue Clips bei langem Video: Satznummern haben sich verschoben, die alte Regie wird "
                    "pro Teil neu geplant statt übertragen.")
        previous = {}
    story = overview(transcript)
    results = []
    for k, part in enumerate(parts, 1):
        log.info("Regisseur überarbeitet Teil %d/%d (Sätze %d–%d) …", k, len(parts), part.first, part.last)
        user = (head + _part_note(k, len(parts), part, story)
                + f"Aktuelle Regie für diesen Teil:\n{json.dumps(regie_for_part(previous, part), ensure_ascii=False)}\n\n"
                + tail + "Betrifft das Feedback diesen Teil nicht, gib die Regie für diesen Teil unverändert zurück.\n\n"
                + f"Transkript:\n{part.text}")
        r = _parse(chat_json(system, user, cfg.llm))
        r.regie = regie_for_part(r.regie, part)
        results.append(r)
    return merge(results)


def brain_for(cfg: Config) -> Brain:
    return Brain(_resolve(cfg.brain.file))


def save_result(result: RegieResult, out: Path) -> Path:
    """Regie nach ``out`` und Antwort/Regelvorschläge nach ``out``.info.json schreiben."""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result.regie, ensure_ascii=False, indent=1), encoding="utf-8")
    info = out.with_suffix(".info.json")
    info.write_text(json.dumps({"antwort": result.antwort, "regeln": result.regeln, "fragen": result.fragen},
                               ensure_ascii=False, indent=1), encoding="utf-8")
    return out
