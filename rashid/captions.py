"""Wort-für-Wort-Untertitel im Shorts-Stil als ASS-Datei (gerendert von libass in FFmpeg)."""

from __future__ import annotations

from pathlib import Path

from .config import Captions
from .edl import Word

_SENTENCE_END = (".", "!", "?", "…")
_MAX_GAP = 0.45   # größere Lücke → neue Einblendung
_HOLD = 0.25      # so lange bleibt die letzte Gruppe max. stehen


def _ts(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _rgb(ass_color: str) -> str:
    """'&HAABBGGRR' → '&HBBGGRR&' (Farbe ohne Alpha für Override-Tags)."""
    hexpart = ass_color.removeprefix("&H").rjust(8, "0")
    return f"&H{hexpart[2:]}&"


def _alpha(ass_color: str) -> str:
    hexpart = ass_color.removeprefix("&H").rjust(8, "0")
    return f"&H{hexpart[:2]}&"


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")")


def group_words(words: list[Word], cfg: Captions, fmt: str = "long",
                breaks: list[float] | None = None) -> list[list[Word]]:
    """``breaks`` = Schnittpunkte, über die keine Einblendung hinweglaufen soll."""
    max_words = cfg.short_max_words if fmt == "short" else cfg.max_words
    max_chars = cfg.short_max_chars if fmt == "short" else cfg.max_chars
    groups: list[list[Word]] = []
    for w in words:
        cur = groups[-1] if groups else None
        if (
            cur is None
            or len(cur) >= max_words
            or len(" ".join(x.text for x in cur + [w])) > max_chars
            or w.start - cur[-1].end > _MAX_GAP
            or cur[-1].text.endswith(_SENTENCE_END)
            or any(cur[-1].start < b <= w.start + 0.05 for b in breaks or [])
        ):
            groups.append([w])
        else:
            cur.append(w)
    return groups


def build_ass(words: list[Word], cfg: Captions, width: int, height: int, fmt: str,
              breaks: list[float] | None = None) -> str:
    size = int(height * (cfg.short_size if fmt == "short" else cfg.long_size))
    margin_v = int(height * (cfg.short_margin_v if fmt == "short" else cfg.long_margin_v))
    outline = max(1, round(cfg.outline * height / 1920))
    shadow = max(0, round(cfg.shadow * height / 1920))
    header = (
        "[Script Info]\nScriptType: v4.00+\nWrapStyle: 2\nScaledBorderAndShadow: yes\n"
        f"PlayResX: {width}\nPlayResY: {height}\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Word,{cfg.font},{size},{cfg.color},{cfg.color},{cfg.outline_color},&H80000000,"
        f"-1,0,0,0,100,100,0,0,1,{outline},{shadow},2,60,60,{margin_v},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = []
    groups = group_words(words, cfg, fmt, breaks)
    for gi, group in enumerate(groups):
        next_start = groups[gi + 1][0].start if gi + 1 < len(groups) else group[-1].end + _HOLD
        group_end = min(group[-1].end + _HOLD, next_start)
        texts = [_escape(w.text.upper() if cfg.uppercase else w.text) for w in group]
        for wi, w in enumerate(group):
            start = w.start
            end = group[wi + 1].start if wi + 1 < len(group) else group_end
            if end <= start:
                continue
            parts = []
            for i, t in enumerate(texts):
                if i == wi:
                    parts.append(f"{{\\1c{_rgb(cfg.highlight_color)}\\1a{_alpha(cfg.highlight_color)}\\3a&H00&}}{t}")
                elif i < wi:
                    parts.append(f"{{\\1c{_rgb(cfg.color)}\\1a{_alpha(cfg.color)}\\3a&H00&}}{t}")
                else:
                    parts.append(f"{{\\1c{_rgb(cfg.upcoming_color)}\\1a{_alpha(cfg.upcoming_color)}"
                                 f"\\3a{_alpha(cfg.upcoming_color)}}}{t}")
            pop = (f"{{\\fscx80\\fscy80\\t(0,{cfg.pop_ms},\\fscx100\\fscy100)}}" if wi == 0 else "")
            if fmt == "short" and len(" ".join(texts)) > 12:
                # lange Wörter passen in 9:16 sonst nicht in die Breite
                pop += f"{{\\fs{min(size, int((width - 120) / len(' '.join(texts)) / 0.76))}}}"
            lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Word,,0,0,0,,{pop}{' '.join(parts)}")
    return header + "\n".join(lines) + "\n"


def write_ass(words: list[Word], cfg: Captions, width: int, height: int, fmt: str, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_ass(words, cfg, width, height, fmt), encoding="utf-8")
    return path
