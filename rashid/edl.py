"""EDL (Edit Decision List): der zentrale Vertrag zwischen Analyse und Renderer.

Alle Zeiten in Sekunden. ``Segment.src_*`` bezieht sich auf die Quelldatei,
Untertitel-Wörter tragen bereits Zeiten auf der *Ausgabe*-Timeline.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class Word(BaseModel):
    text: str
    start: float
    end: float
    prob: float = 1.0


class Segment(BaseModel):
    source: Path
    src_in: float
    src_out: float
    zoom: float = 1.0           # 1.0 = Originalausschnitt, 1.12 = 12 % reingezoomt
    focus_x: float = 0.5        # Bildmittelpunkt des Zooms (normiert, meist das Gesicht)
    focus_y: float = 0.45
    push: float = 0.0           # langsames Reinfahren über den Abschnitt (z. B. 0.04 = +4 %)
    gamma: float = 1.0          # > 1 hellt dunkle Einstellungen auf
    mute: bool = False          # Originalton stumm (Musik-Edit: nur der Song)
    group: str = ""             # z. B. "montage"
    # Nur 9:16: "" = Vollbild-Ausschnitt | "blur" = Querformat mittig auf unscharfem Hintergrund
    # | "shrink" = kleines Bild auf Schwarz (Gag-Moment)
    layout: Literal["", "blur", "shrink"] = ""

    @property
    def duration(self) -> float:
        return self.src_out - self.src_in


class MusicCue(BaseModel):
    track: Path
    start: float = 0.0          # Startzeit auf der Ausgabe-Timeline
    offset: float = 0.0         # ab welcher Sekunde im Track
    volume_db: float = -30
    end: float | None = None    # Ausgabe-Timeline; None = bis zum Videoende


class SoundCue(BaseModel):
    file: Path
    start: float                # Ausgabe-Timeline
    gain_db: float = -8


class GraphicCue(BaseModel):
    """Motion-Graphic-Overlay (gerendert von Remotion, siehe graphics/)."""

    kind: Literal["KineticText", "ListCard", "BadgeCard", "MapCard", "ImageCard", "Celebration", "StatCard"]
    start: float                # Ausgabe-Timeline
    duration: float
    props: dict = Field(default_factory=dict)  # Inhalt; "side" wird automatisch gesetzt


class BRollCue(BaseModel):
    file: Path
    start: float                # Ausgabe-Timeline
    duration: float
    offset: float = 0.0         # bei Videos: ab welcher Sekunde
    motion: Literal["push", "pan"] = "push"
    query: str = ""


class Transition(BaseModel):
    at: float                   # Ausgabe-Timeline (Schnittpunkt)
    kind: Literal["flash"] = "flash"


class EDL(BaseModel):
    version: int = 1
    format: Literal["long", "short"]
    segments: list[Segment]
    captions: list[Word] = Field(default_factory=list)
    music: list[MusicCue] = Field(default_factory=list)
    graphics: list[GraphicCue] = Field(default_factory=list)
    sfx: list[SoundCue] = Field(default_factory=list)
    transitions: list[Transition] = Field(default_factory=list)
    broll: list[BRollCue] = Field(default_factory=list)
    music_off: list[tuple[float, float]] = Field(default_factory=list)  # Musik aus (Ausgabe-Timeline)

    @property
    def duration(self) -> float:
        return sum(s.duration for s in self.segments)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "EDL":
        return cls.model_validate_json(path.read_text(encoding="utf-8"))
