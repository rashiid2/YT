"""Minimaler Client für OpenAI-kompatible Chat-APIs (Ollama, llama.cpp-Server, …).

Nur Standardbibliothek, damit lokal keine Zusatzpakete nötig sind.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

from .config import LLM
from .log import get_logger

log = get_logger("llm")


class LLMError(RuntimeError):
    pass


_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


def _extract_json(text: str) -> dict:
    text = _THINK.sub("", text).strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise LLMError(f"Keine JSON-Antwort erhalten: {text[:300]}")
    return json.loads(text[start:end + 1])


def _claude_cli(system: str, user: str, cfg: LLM) -> dict:
    """Claude Code im Headless-Modus (`claude -p`) – nutzt das Claude-Abo, kein API-Key nötig."""
    import shutil
    import subprocess

    exe = shutil.which("claude")
    if exe is None:
        raise LLMError("Claude Code nicht gefunden. Installieren: `npm install -g @anthropic-ai/claude-code`, "
                       "dann einmal `claude` starten und anmelden.")
    prompt = f"{system}\n\n{user}\n\nAntworte nur mit dem JSON-Objekt, ohne weiteren Text."
    proc = subprocess.run([exe, "-p", "--model", cfg.claude_model, "--output-format", "text"],
                          input=prompt, capture_output=True, text=True, timeout=cfg.timeout)
    if proc.returncode != 0:
        raise LLMError(f"Claude Code fehlgeschlagen: {(proc.stderr or proc.stdout)[-500:]}")
    return _extract_json(proc.stdout)


def _is_ollama(base_url: str) -> bool:
    return ":11434" in base_url or "ollama" in base_url.lower()


def _context_size(system: str, user: str, cfg: LLM) -> int:
    """Kontextfenster passend zur Eingabe (≈ 3 Zeichen pro Token) plus Platz für die Antwort.

    Ollama nimmt sonst nur ein kleines Standard-Fenster und schneidet lange Transkripte
    (z. B. 35 Clips / 40 Minuten) stillschweigend ab – die Regie sieht dann nur den Anfang.
    """
    need = (len(system) + len(user)) // 3 + 6000
    size = ((need + 4095) // 4096) * 4096
    return max(8192, min(cfg.max_context, size))


def _ollama_native(system: str, user: str, cfg: LLM) -> dict:
    base = cfg.base_url.rstrip("/").removesuffix("/v1")
    num_ctx = _context_size(system, user, cfg)
    if (len(system) + len(user)) // 3 + 4000 > num_ctx:
        log.warning("Transkript ist sehr lang (~%d Tokens) – das lokale Modell sieht evtl. nicht alles. "
                    "Für lange Videos besser Claude als Regisseur (llm.backend: claude-cli).",
                    (len(system) + len(user)) // 3)
    body = {
        "model": cfg.model, "stream": False, "format": "json",
        "keep_alive": cfg.keep_alive,   # 0 = Modell direkt danach entladen → RAM frei fürs Rendern
        "options": {"temperature": cfg.temperature, "num_ctx": num_ctx},
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user + (" /no_think" if cfg.no_think else "")}],
    }
    log.info("Lokales Modell %s mit Kontext %d Tokens", cfg.model, num_ctx)
    req = urllib.request.Request(base + "/api/chat", data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=cfg.timeout) as resp:
        data = json.loads(resp.read())
    return _extract_json(data["message"]["content"])


def chat_json(system: str, user: str, cfg: LLM, retries: int = 2) -> dict:
    """Schickt einen Chat-Request und liefert die Antwort als JSON-Objekt."""
    if cfg.backend == "claude-cli":
        return _claude_cli(system, user, cfg)
    if _is_ollama(cfg.base_url):
        last: Exception | None = None
        for attempt in range(1, retries + 2):
            try:
                return _ollama_native(system, user, cfg)
            except urllib.error.URLError as exc:
                raise LLMError(f"Ollama unter {cfg.base_url} nicht erreichbar ({exc.reason}). "
                               f"Mac: `ollama serve` starten und `ollama pull {cfg.model}`.") from exc
            except (KeyError, ValueError, LLMError) as exc:
                last = exc
                log.warning("Ungültige LLM-Antwort (Versuch %d): %s", attempt, exc)
        raise LLMError(f"LLM lieferte kein gültiges JSON: {last}")
    url = cfg.base_url.rstrip("/") + "/chat/completions"
    body = {
        "model": cfg.model,
        "temperature": cfg.temperature,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user + (" /no_think" if cfg.no_think else "")}],
    }
    last_err: Exception | None = None
    for attempt in range(1, retries + 2):
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=cfg.timeout) as resp:
                data = json.loads(resp.read())
            content = data["choices"][0]["message"]["content"]
            return _extract_json(content)
        except urllib.error.URLError as exc:
            raise LLMError(
                f"Sprachmodell unter {cfg.base_url} nicht erreichbar ({exc.reason}). "
                f"Mac: `ollama serve` starten und `ollama pull {cfg.model}`."
            ) from exc
        except (KeyError, ValueError, LLMError) as exc:
            last_err = exc
            log.warning("Ungültige LLM-Antwort (Versuch %d): %s", attempt, exc)
    raise LLMError(f"LLM lieferte kein gültiges JSON: {last_err}")
