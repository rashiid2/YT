"""Gedächtnis des Agenten: Rashids Regeln, die bei jedem Schnitt gelten.

Die Regeln liegen als lesbare YAML-Datei in ``library/brain/regeln.yaml`` (Pfad in der
Konfiguration unter ``brain.file``). Jede Regel hat einen Status:

- ``aktiv``     – geht bei jeder Regie in den Prompt
- ``vorschlag`` – vom Agenten aus Feedback abgeleitet, wartet auf Rashids Bestätigung
- ``aus``       – bleibt gespeichert, wird aber ignoriert

So lernt der Agent mit jedem Video dazu, ohne dass sich unbemerkt falsche Regeln einschleichen.
"""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from .log import get_logger

log = get_logger("brain")

Area = Literal["schnitt", "musik", "untertitel", "grafik", "sound", "stil", "sonstiges"]
Status = Literal["aktiv", "vorschlag", "aus"]
AREAS: tuple[str, ...] = ("schnitt", "musik", "untertitel", "grafik", "sound", "stil", "sonstiges")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Rule(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:10])
    text: str
    bereich: Area = "sonstiges"
    status: Status = "aktiv"
    quelle: str = ""            # z. B. "Feedback zu Köln-Vlog v2"
    erstellt: str = Field(default_factory=_now)


# Was Rashid dem Agenten bis Dezember 2026 im Chat beigebracht hat (Startwissen).
SEED_RULES: list[tuple[str, str]] = [
    ("musik", "Standard-Hintergrundmusik ist Naruto – Konohamarus Theme."),
    ("musik", "„Master and Pupil“ nur, wenn Rashid es ausdrücklich verlangt."),
    ("musik", "„Selection Mode“ (Hype) nur bei sehr spannenden Stellen."),
    ("musik", "Musiklautstärke (Stimme −16 LUFS, Musik −14 dB darunter mit Ducking) ist perfekt, so lassen."),
    ("untertitel", "Keine durchgehenden Untertitel: nur an den coolsten Stellen, etwa alle 10 Sekunden, wenn es passt."),
    ("untertitel", "Untertitel in Großbuchstaben, aktuelles Wort rot hervorgehoben."),
    ("grafik", "Viele Grafiken: Glass-Karten, große animierte Wörter, Karten für Orte, Bildkarten mit Rashids eigenen Fotos."),
    ("grafik", "Bei Reisen: Karte mit Route, unterwegs Fortschritt zeigen, Ankunft feiern."),
    ("grafik", "Screenshots ohne Kommentar von Rashid sind Infos, die im Video eingeblendet werden sollen (z. B. Statistik-Karte)."),
    ("stil", "Look wie v7: Farblook cinematic, sanfte Push-Zooms, Flash bei Clipwechsel, Soundeffekte (Whoosh/Pop)."),
    ("stil", "Keine B-Roll aus Fotos als Vollbild-Zwischenschnitt."),
    ("schnitt", "Clips immer nach Aufnahmezeit sortieren, nicht nach Upload-Reihenfolge. Doppelte Clips ignorieren."),
    ("schnitt", "Stark kürzen: langweilige oder wiederholte Stellen ganz raus, Fahrten nur als Highlights."),
    ("schnitt", "Englische Füllwörter wie „bro“, „i guess“, „maybe“ bleiben drin, „ähm“ und Pausen raus."),
    ("sonstiges", "Schreibweisen: „EVO Land“, „Nhas City Chicken“. Rashid wohnt in Fulda."),
]


class Brain:
    """Thread-sichere Verwaltung der Regel-Datei."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    # -- Lesen/Schreiben -------------------------------------------------
    def _read(self) -> list[Rule]:
        if not self.path.exists():
            rules = [Rule(text=t, bereich=a, quelle="Chat mit Claude (Dez. 2026)") for a, t in SEED_RULES]
            self._write(rules)
            log.info("Gedächtnis angelegt mit %d Startregeln: %s", len(rules), self.path)
            return rules
        data = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
        return [Rule.model_validate(r) for r in data.get("regeln", [])]

    def _write(self, rules: list[Rule]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        body = {"regeln": [r.model_dump() for r in rules]}
        tmp.write_text("# Rashids Gedächtnis – wird von der App gepflegt, darf aber auch von Hand bearbeitet werden.\n"
                       + yaml.safe_dump(body, allow_unicode=True, sort_keys=False), encoding="utf-8")
        tmp.replace(self.path)

    def rules(self, status: str | None = None) -> list[Rule]:
        with self._lock:
            rules = self._read()
        return [r for r in rules if status is None or r.status == status]

    def add(self, text: str, bereich: str = "sonstiges", status: str = "aktiv", quelle: str = "") -> Rule:
        text = " ".join(text.split())
        if not text:
            raise ValueError("Regel ist leer")
        with self._lock:
            rules = self._read()
            dup = next((r for r in rules if r.text.casefold() == text.casefold()), None)
            if dup is not None:
                return dup
            rule = Rule(text=text, bereich=bereich if bereich in AREAS else "sonstiges", status=status, quelle=quelle)
            rules.append(rule)
            self._write(rules)
        return rule

    def update(self, rule_id: str, **changes) -> Rule:
        with self._lock:
            rules = self._read()
            for i, r in enumerate(rules):
                if r.id == rule_id:
                    data = r.model_dump()
                    data.update({k: v for k, v in changes.items() if v is not None and k in ("text", "bereich", "status")})
                    rules[i] = Rule.model_validate(data)
                    self._write(rules)
                    return rules[i]
        raise KeyError(rule_id)

    def delete(self, rule_id: str) -> None:
        with self._lock:
            rules = self._read()
            left = [r for r in rules if r.id != rule_id]
            if len(left) == len(rules):
                raise KeyError(rule_id)
            self._write(left)


def prompt_block(rules: list[Rule]) -> str:
    """Aktive Regeln als Abschnitt für den System-Prompt der Regie."""
    active = [r for r in rules if r.status == "aktiv"]
    if not active:
        return ""
    lines = ["", "Rashids Regeln (hat er dir beigebracht, IMMER befolgen; sie gehen allem anderen vor):"]
    for area in AREAS:
        for r in (x for x in active if x.bereich == area):
            lines.append(f"- [{area}] {r.text}")
    return "\n".join(lines)
