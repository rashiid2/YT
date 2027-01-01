"""Regie (LLM): entscheidet, welche Grafik wann kommt.

Das lokale Sprachmodell bekommt das geschnittene Transkript als nummerierte Sätze
und schlägt Grafiken vor. Python prüft und begrenzt die Vorschläge (Timing, Abstand,
Anzahl, Textlänge) – das Modell darf nie das Video kaputt machen.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import Config
from .edl import GraphicCue, Segment, Word
from .llm import LLMError, chat_json
from .log import get_logger

log = get_logger("director")

_SENT_END = (".", "!", "?", "…")


@dataclass
class Sentence:
    idx: int
    start: float
    end: float
    text: str


def split_sentences(words: list[Word], max_gap: float = 0.8, max_words: int = 28,
                    breaks: list[float] | None = None) -> list[Sentence]:
    """``breaks`` = Zeitpunkte (z. B. Clipwechsel), an denen immer ein neuer Satz beginnt."""
    sentences: list[Sentence] = []
    cur: list[Word] = []
    breaks = sorted(breaks or [])
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        if (nxt is None or w.text.endswith(_SENT_END) or nxt.start - w.end > max_gap
                or len(cur) >= max_words
                or any(w.start < b <= nxt.start for b in breaks)):
            sentences.append(Sentence(len(sentences) + 1, cur[0].start, cur[-1].end,
                                      " ".join(x.text for x in cur)))
            cur = []
    return sentences


SYSTEM = """Du bist der Motion-Designer eines deutschen YouTube-Vlogs (Stil: moderne Creator-Videos mit
Glass-Karten und großen animierten Wörtern). Du bekommst das fertig geschnittene Transkript als
nummerierte Sätze mit Startzeit. Wähle wenige, wirklich passende Stellen für Grafiken.

Grafik-Typen:
- "kinetic": 1–4 große Wörter neben der Person, für Pointen, starke Aussagen, Emotionen.
  Felder: words (Liste, Großbuchstaben, aus dem Gesagten), accent (Index des wichtigsten Worts).
- "list": Glass-Karte mit 2–5 Punkten, NUR wenn mehrere Dinge aufgezählt werden (Pläne, Schritte, Gründe).
  Felder: title (max 3 Wörter), items (Liste aus {"icon": ein Emoji, "text": max 5 Wörter}),
  until_sentence (Nummer des letzten Satzes der Aufzählung).
- "badge": kleine Plakette für Ort, Person oder Thema, wenn es zum ersten Mal genannt wird.
  Felder: icon (ein Emoji), label (max 3 Wörter), sublabel (optional, max 2 Wörter).
- "map": animierte Karte, wenn eine Reise/ein Ziel genannt wird (Route vom Wohnort, dann Zoom in die Stadt).
  Felder: to (Stadt), pins (Liste konkreter Orte in der Stadt, die im Video vorkommen).
- "image": Bildkarte neben dem Kopf, wenn etwas Konkretes, Sichtbares erwähnt wird (Essen, Produkt, Ort).
  Felder: query (deutsche Stichworte für Rashids eigene Bilder), prompt (englischer Bildprompt für einen
  Bildgenerator, nur das Motiv, z. B. "crispy fried chicken in a paper box"), caption (max 3 Wörter),
  sublabel (optional, max 2 Wörter).

Regeln:
- Etwa eine Grafik alle 6–8 Sekunden, nie zwei gleichzeitig. Abwechslung zwischen den Typen.
- "sentence" ist der Satz, in dem das Thema der Grafik BEGINNT. Bei "list" ist das der Satz mit dem
  ersten Aufzählungspunkt, "until_sentence" der Satz mit dem letzten.
- Aufzählungen ziehen sich oft über mehrere Sätze ("…, ansonsten…", "und dann…", "außerdem…").
  Nimm ALLE Punkte bis zum Ende der Aufzählung auf.
- Eine Liste enthält nur die aufgezählten Dinge selbst, ein Punkt pro Ding, keine Begrüßungen.
  Der Titel fasst die Aufzählung zusammen (z. B. "Heute geplant", "Meine Gründe").
- Nur Inhalte, die wirklich gesagt werden. Nichts erfinden. Eigennamen exakt übernehmen.
- Kurze, knackige deutsche Texte. Jugendsprache des Sprechers ist ok.
- Lieber 3 sehr gute Grafiken als 6 mittelmäßige.

Beispiel:
[4] (10.0s) Heute gehen wir erst ins Kino.
[5] (12.5s) Danach essen wir Pizza und am Abend zocken wir noch.
[6] (16.0s) Das wird legendär, Leute!
→ {"graphics": [
  {"type": "list", "sentence": 4, "until_sentence": 5, "title": "Heute geplant",
   "items": [{"icon": "🎬", "text": "Kino"}, {"icon": "🍕", "text": "Pizza essen"}, {"icon": "🎮", "text": "Abends zocken"}]},
  {"type": "kinetic", "sentence": 6, "words": ["DAS", "WIRD", "LEGENDÄR"], "accent": 2}]}

B-Roll: Unter "broll" kannst du Vollbild-Zwischenschnitte (1,5–2,5 s) vorschlagen, wenn etwas Sichtbares
erwähnt wird, für das Rashid eigene Aufnahmen hat: {"sentence": <Nummer>, "query": "deutsche Stichworte",
"duration": <Sekunden>}. Nicht gleichzeitig mit einer Grafik.

Untertitel: Das Video hat KEINE durchgehenden Untertitel. Wähle zusätzlich unter "captions" die
Nummern der coolsten, witzigsten oder wichtigsten Sätze, ungefähr einer alle 10 Sekunden, nur wenn es
wirklich passt. Keine Sätze, zu denen schon eine "kinetic"-Grafik läuft.

Antworte ausschließlich mit JSON:
{"graphics": [{"type": ..., "sentence": <Nummer>, ...}], "broll": [...], "captions": [<Satznummern>]}"""


def _side_at(t: float, segments: list[Segment]) -> str:
    """Grafik auf die Seite, auf der das Gesicht NICHT ist."""
    pos = 0.0
    for s in segments:
        if pos <= t < pos + s.duration:
            return "right" if s.focus_x < 0.5 else "left"
        pos += s.duration
    return "right"


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def load_places(cfg: Config) -> dict[str, tuple[float, float]]:
    import yaml

    from .config import REPO_ROOT

    path = cfg.maps.places_file if cfg.maps.places_file.is_absolute() else REPO_ROOT / cfg.maps.places_file
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {str(k).lower(): (float(v[0]), float(v[1])) for k, v in data.items()}


def _place(name: str, places: dict[str, tuple[float, float]], icon: str | None = None) -> dict | None:
    hit = places.get(str(name).strip().lower())
    if hit is None:
        log.info("Ort '%s' fehlt in places.yaml – wird auf der Karte weggelassen", name)
        return None
    out = {"name": str(name).strip(), "lat": hit[0], "lon": hit[1]}
    if icon:
        out["icon"] = icon
    return out


def to_cues(raw: dict, sentences: list[Sentence], segments: list[Segment], total: float,
            cfg: Config) -> list[GraphicCue]:
    places = load_places(cfg) if cfg.maps.enabled else {}
    by_idx = {s.idx: s for s in sentences}
    cues: list[GraphicCue] = []
    items = raw.get("graphics", []) if isinstance(raw, dict) else []
    for g in sorted((g for g in items if isinstance(g, dict)), key=lambda g: int(g.get("sentence", 0) or 0)):
        sent = by_idx.get(int(g.get("sentence", 0) or 0))
        if sent is None:
            continue
        kind = g.get("type")
        start = sent.start
        if g.get("clip") and g.get("at") is not None:
            # Anker im Rohclip (z. B. mitten im Satz-losen Bildteil): Quellzeit → Ausgabezeit
            at, pos, hit = float(g["at"]), 0.0, None
            for seg in segments:
                if str(g["clip"]) in seg.source.name and seg.src_in <= at <= seg.src_out:
                    hit = pos + at - seg.src_in
                    break
                pos += seg.duration
            if hit is None:
                log.warning("Grafik-Anker %s @ %.1f s liegt nicht im Schnitt", g["clip"], at)
                continue
            start = hit
        if kind == "kinetic":
            words = [str(w).upper()[:14] for w in (g.get("words") or []) if str(w).strip()][:4]
            if not words:
                continue
            # Betontes Wort: das längste (Füllwörter wie "DER", "WIRD" sind nie die Pointe)
            accent = max(range(len(words)), key=lambda i: len(words[i]))
            dur = _clamp(sent.end - sent.start + 0.4, 1.6, 3.5)
            cue = GraphicCue(kind="KineticText", start=start, duration=dur,
                             props={"words": words, "accent": accent})
        elif kind == "list":
            entries = [
                {"icon": str(i.get("icon", "•"))[:4], "text": str(i.get("text", ""))[:40]}
                for i in (g.get("items") or []) if isinstance(i, dict) and str(i.get("text", "")).strip()
            ][:5]
            if len(entries) < 2:
                continue
            last = by_idx.get(int(g.get("until_sentence", sent.idx) or sent.idx), sent)
            dur = _clamp(max(last.end, sent.end) - start + 0.8, 3.0, 15.0)
            cue = GraphicCue(kind="ListCard", start=start, duration=dur,
                             props={"title": str(g.get("title", ""))[:28], "items": entries})
        elif kind == "badge":
            label = str(g.get("label", "")).strip()[:28]
            if not label:
                continue
            cue = GraphicCue(kind="BadgeCard", start=start, duration=3.0,
                             props={"icon": str(g.get("icon", "📍"))[:4], "label": label,
                                    "sublabel": str(g.get("sublabel", "") or "")[:20]})
        elif kind == "map" and cfg.maps.enabled:
            to = _place(g.get("to", ""), places)
            if to is None:
                continue
            pins = []
            for pin in (g.get("pins") or [])[:4]:
                name, icon = (pin.get("name"), pin.get("icon")) if isinstance(pin, dict) else (pin, None)
                resolved = _place(name, places, icon)
                if resolved:
                    pins.append(resolved)
            home = _place(cfg.maps.home, places)
            props = {"title": str(g.get("title", "Heute geht es nach"))[:28], "to": to, "pins": pins}
            if home and home["name"].lower() != to["name"].lower():
                props["from"] = home
            dur = 6.5 if pins else 4.5
            if "progress" in g and "from" in props:
                # Fortschritts-Update unterwegs: Auto fährt ein Stück weiter, kein Stadt-Zoom
                props["progress"] = _clamp(float(g["progress"]), 0.0, 1.0)
                props["progressFrom"] = _clamp(float(g.get("progress_from", 0) or 0), 0.0, props["progress"])
                props["eta"] = str(g.get("eta", "") or "")[:18]
                props["pins"] = []
                dur = 4.0
            cue = GraphicCue(kind="MapCard", start=start, duration=dur, props=props)
        elif kind == "stat":
            cue = GraphicCue(kind="StatCard", start=start, duration=float(_clamp(float(g.get("duration", 5.0)), 3.0, 8.0)),
                             props={"title": str(g.get("title", ""))[:30], "value": str(g.get("value", ""))[:10],
                                    "label": str(g.get("label", ""))[:60], "note": str(g.get("note", ""))[:60],
                                    "highlight": int(_clamp(float(g.get("highlight", 1)), 1, 100))})
        elif kind == "celebrate":
            words = [str(w).upper()[:14] for w in (g.get("words") or ["ANGEKOMMEN!"])][:3]
            cue = GraphicCue(kind="Celebration", start=start, duration=3.2,
                             props={"words": words, "emoji": str(g.get("emoji", "🎉"))[:4]})
        elif kind == "image" and cfg.images.enabled:
            if not (g.get("prompt") or g.get("query")):
                continue
            cue = GraphicCue(kind="ImageCard", start=start, duration=_clamp(sent.end - sent.start + 1.0, 2.5, 4.0),
                             props={"query": str(g.get("query", ""))[:60], "prompt": str(g.get("prompt", ""))[:200],
                                    "caption": str(g.get("caption", ""))[:24],
                                    "sublabel": str(g.get("sublabel", "") or "")[:18]})
        else:
            continue
        cue.duration = min(cue.duration, max(0.0, total - cue.start))
        if cue.duration < 1.2:
            continue
        if cues and cue.start < cues[-1].start + cues[-1].duration + 0.3:
            continue  # keine Überlappung
        if cues and cue.start - cues[-1].start < cfg.graphics.min_gap:
            continue
        cue.props["side"] = _side_at(cue.start + 0.2, segments)
        cues.append(cue)
    max_count = max(1, int(cfg.graphics.max_per_minute * total / 60 + 0.5))
    return cues[:max_count]


@dataclass
class Direction:
    graphics: list[GraphicCue]
    captions: list[Word]
    broll: list[dict]  # {"start", "duration", "query"} – Datei wird in der Pipeline gesucht
    raw: dict = field(default_factory=dict)  # Regie-Anweisung, aus der das entstanden ist


def broll_requests(raw: dict, sentences: list[Sentence], total: float, default: float) -> list[dict]:
    by_idx = {s.idx: s for s in sentences}
    out: list[dict] = []
    for b in raw.get("broll", []) if isinstance(raw, dict) else []:
        if not isinstance(b, dict):
            continue
        sent = by_idx.get(int(b.get("sentence", 0) or 0))
        if sent is None or not str(b.get("query", "")).strip():
            continue
        dur = _clamp(float(b.get("duration", default) or default), 1.0, 3.0)
        start = sent.start + float(b.get("delay", 0.3) or 0)
        if start + dur > total:
            continue
        if out and start < out[-1]["start"] + out[-1]["duration"] + 0.5:
            continue
        out.append({"start": round(start, 3), "duration": dur, "query": str(b["query"])[:60],
                    "motion": "pan" if b.get("motion") == "pan" else "push"})
    return out


def heuristic_highlights(sentences: list[Sentence], every: float) -> list[int]:
    """Fallback ohne LLM: pro Zeitfenster den prägnantesten Satz (kurz, mit ! oder ?)."""
    if not sentences:
        return []
    picked: list[int] = []
    end = sentences[-1].end
    t = 0.0
    while t < end:
        window = [s for s in sentences if t <= s.start < t + every and 3 <= len(s.text.split()) <= 12]
        if window:
            best = max(window, key=lambda s: (s.text.endswith(("!", "?")), -abs(len(s.text.split()) - 6)))
            picked.append(best.idx)
        t += every
    return picked


def select_captions(words: list[Word], sentences: list[Sentence], ids: list[int],
                    graphics: list[GraphicCue]) -> list[Word]:
    chosen = [s for s in sentences if s.idx in set(ids)]
    blocked = [(g.start, g.start + g.duration) for g in graphics if g.kind in ("KineticText", "Celebration")]
    chosen = [s for s in chosen if not any(a < s.end and s.start < b for a, b in blocked)]
    return [w for w in words if any(s.start <= w.start <= s.end for s in chosen)]


def transcript_for_llm(captions: list[Word], sentences: list[Sentence] | None = None) -> str:
    sents = sentences if sentences is not None else split_sentences(captions)
    return "\n".join(f"[{s.idx}] ({s.start:.1f}s) {s.text}" for s in sents)


def learned_rules(cfg: Config) -> str:
    """Aktive Regeln aus Rashids Gedächtnis für den Prompt (leer, wenn keine Datei)."""
    from .brain import Brain, prompt_block
    from .config import REPO_ROOT

    path = cfg.brain.file if cfg.brain.file.is_absolute() else REPO_ROOT / cfg.brain.file
    try:
        return prompt_block(Brain(path).rules("aktiv"))
    except Exception as exc:  # noqa: BLE001 – kaputte Regel-Datei darf den Schnitt nicht stoppen
        log.warning("Gedächtnis nicht lesbar (%s) – Regie ohne gelernte Regeln", exc)
        return ""


def direct(captions: list[Word], segments: list[Segment], total: float, cfg: Config,
           raw: dict | None = None, sentences: list[Sentence] | None = None) -> Direction:
    """Grafiken und Untertitel-Auswahl für das ganze Video.

    ``raw`` = fertige Regie-Anweisung (z. B. von Claude oder von Hand) statt LLM-Aufruf.
    """
    if sentences is None:
        sentences = split_sentences(captions)
    if raw is not None:
        log.info("Regie aus Datei")
        return apply_direction(raw, captions, sentences, segments, total, cfg)
    want_graphics = cfg.llm.enabled and cfg.graphics.enabled
    want_highlights = cfg.captions.mode == "highlights"
    raw: dict = {}
    if captions and (want_graphics or want_highlights) and cfg.llm.enabled:
        transcript = "\n".join(f"[{s.idx}] ({s.start:.1f}s) {s.text}" for s in sentences)
        model = cfg.llm.claude_model if cfg.llm.backend == "claude-cli" else cfg.llm.model
        log.info("Regie: frage %s nach Grafiken/Untertiteln für %d Sätze …", model, len(sentences))
        try:
            raw = chat_json(SYSTEM + learned_rules(cfg), f"Videolänge: {total:.0f} Sekunden.\n\nTranskript:\n{transcript}", cfg.llm)
            log.debug("LLM-Vorschlag: %s", raw)
        except LLMError as exc:
            log.warning("Regie ohne Sprachmodell: %s", exc)
    return apply_direction(raw, captions, sentences, segments, total, cfg)


def apply_direction(raw: dict, captions: list[Word], sentences: list[Sentence], segments: list[Segment],
                    total: float, cfg: Config) -> Direction:
    cues = to_cues(raw, sentences, segments, total, cfg) if cfg.graphics.enabled else []
    broll = broll_requests(raw, sentences, total, cfg.broll.default_duration) if cfg.broll.enabled else []
    # Grafiken, die mit einem B-Roll kollidieren, fallen weg (das Vollbild hat Vorrang)
    cues = [c for c in cues if not any(b["start"] < c.start + c.duration and c.start < b["start"] + b["duration"]
                                       for b in broll)]
    for c in cues:
        log.info("Grafik %-11s ab %5.1f s (%.1f s): %s", c.kind, c.start, c.duration,
                 {k: v for k, v in c.props.items() if k != "side"})
    raw_copy = raw if isinstance(raw, dict) else {}
    if cfg.captions.mode == "all":
        return Direction(cues, captions, broll, raw_copy)
    ids = [int(i) for i in raw.get("captions", []) if str(i).isdigit()] if isinstance(raw, dict) else []
    if not ids:
        ids = heuristic_highlights(sentences, cfg.captions.highlight_every)
    selected = select_captions(captions, sentences, ids, cues)
    log.info("Untertitel an %d Stellen", len({i for i in ids}))
    return Direction(cues, selected, broll, raw_copy)
