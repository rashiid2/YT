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


def estimate_tokens(text: str) -> int:
    """Vorsichtige Schätzung: deutscher Text mit Zahlen/Satznummern ≈ 2,2 Zeichen pro Token.

    (Mit 3 Zeichen/Token wurde ein 40-Minuten-Transkript auf Rashids Mac um ~35 % unterschätzt.)
    """
    return len(text) * 10 // 22 + 1


def _context_size(system: str, user: str, cfg: LLM) -> int:
    """Kontextfenster = Eingabe + Platz für die komplette Antwort, auf 4096 aufgerundet.

    Ollama nimmt sonst nur ein kleines Standard-Fenster und schneidet lange Transkripte ab, oder
    verwirft mitten in der Antwort Teile des Kontexts ("context shift") und schreibt dann endlos.
    """
    need = estimate_tokens(system) + estimate_tokens(user) + cfg.num_predict + 1024
    size = ((need + 4095) // 4096) * 4096
    return max(8192, min(cfg.max_context, size))


def _ollama_native(system: str, user: str, cfg: LLM) -> dict:
    base = cfg.base_url.rstrip("/").removesuffix("/v1")
    num_ctx = _context_size(system, user, cfg)
    prompt_tokens = estimate_tokens(system) + estimate_tokens(user)
    if prompt_tokens + cfg.num_predict > num_ctx:
        raise LLMError(f"Eingabe zu lang für das lokale Modell (~{prompt_tokens} Tokens, Fenster {num_ctx}). "
                       "Kleinere Teile planen (llm.chunk_tokens) oder Claude als Regisseur nutzen.")
    body = {
        "model": cfg.model, "stream": False, "format": "json",
        "keep_alive": cfg.keep_alive,   # 0 = Modell direkt danach entladen → RAM frei fürs Rendern
        "options": {"temperature": cfg.temperature, "num_ctx": num_ctx, "num_predict": cfg.num_predict},
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user + (" /no_think" if cfg.no_think else "")}],
    }
    log.info("Lokales Modell %s: ~%d Tokens Eingabe, Kontext %d", cfg.model, prompt_tokens, num_ctx)
    req = urllib.request.Request(base + "/api/chat", data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=cfg.timeout) as resp:
            data = json.loads(resp.read())
    except TimeoutError as exc:
        raise LLMError(f"Lokales Modell hat nach {cfg.timeout:.0f} s nicht geantwortet") from exc
    if data.get("done_reason") == "length":
        raise LLMError(f"Antwort abgeschnitten (mehr als {cfg.num_predict} Tokens)")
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
                if isinstance(exc.reason, TimeoutError):
                    raise LLMError(f"Lokales Modell hat nach {cfg.timeout:.0f} s nicht geantwortet") from exc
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
