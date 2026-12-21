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
from dataclasses import dataclass, field
from pathlib import Path

from .brain import AREAS, Brain, prompt_block
from .config import REPO_ROOT, Config
from .llm import chat_json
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


def plan(transcript: str, cfg: Config, brain: Brain, wishes: str = "") -> RegieResult:
    """Erste Regie für ein neues Video."""
    user = (f"{library_summary(cfg)}\n\n"
            + (f"Rashids Wünsche für dieses Video: {wishes}\n\n" if wishes.strip() else "")
            + f"Transkript:\n{transcript}")
    log.info("Regisseur plant die erste Version …")
    return _parse(chat_json(SYSTEM + prompt_block(brain.rules("aktiv")), user, cfg.llm))


def revise(transcript: str, previous: dict, feedback: str, cfg: Config, brain: Brain,
           history: list[str] | None = None, previous_transcript: str | None = None) -> RegieResult:
    """Regie nach Rashids Feedback überarbeiten."""
    past = "\n".join(f"- {h}" for h in (history or [])[-6:])
    user = (f"{library_summary(cfg)}\n\n"
            + (f"Bisheriges Feedback in diesem Projekt:\n{past}\n\n" if past else "")
            + f"Aktuelle Regie:\n{json.dumps(previous, ensure_ascii=False)}\n\n"
            + (("ACHTUNG: Seit der letzten Version sind Clips dazugekommen oder weggefallen, die Satznummern "
                "haben sich verschoben. Die aktuelle Regie bezieht sich auf DIESES alte Transkript – übertrage "
                f"alle Entscheidungen auf die neuen Nummern:\n{previous_transcript}\n\n") if previous_transcript else "")
            + f"Rashids neues Feedback zur letzten Version:\n{feedback}\n\n"
            + "Gib die KOMPLETTE überarbeitete Regie zurück (nicht nur die Änderungen).\n\n"
            + f"Transkript:\n{transcript}")
    log.info("Regisseur überarbeitet die Regie nach Feedback …")
    return _parse(chat_json(SYSTEM + prompt_block(brain.rules("aktiv")), user, cfg.llm))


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
