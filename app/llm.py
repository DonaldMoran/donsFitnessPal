"""Minimal OpenAI-compatible chat client (Basalt / Ollama / LM Studio).

The LLM is used ONLY for parsing natural language and reading label photos.
Nutrition numbers always come from local databases — never from the model.
"""
from __future__ import annotations

import json
import re

import httpx

from .config import LLMConfig

TIMEOUT = 120.0


async def chat(cfg: LLMConfig, messages: list[dict], json_mode: bool = False) -> str:
    """Single chat completion. Raises RuntimeError on failure.

    Async so a slow LLM call never blocks the event loop (the rest of the
    app keeps serving while we wait).
    """
    headers = {"Content-Type": "application/json"}
    if cfg.api_key:
        headers["Authorization"] = f"Bearer {cfg.api_key}"
    payload: dict = {"model": cfg.model, "messages": messages,
                     "temperature": 0.1, "stream": False}
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    url = cfg.base_url.rstrip("/") + "/chat/completions"
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
    except httpx.TimeoutException as exc:
        raise RuntimeError(f"LLM timed out after {TIMEOUT:.0f}s: {exc}") from exc
    except httpx.HTTPError as exc:
        raise RuntimeError(f"LLM server unreachable ({cfg.base_url}): {exc}") from exc
    return resp.json()["choices"][0]["message"]["content"] or ""


async def chat_vision(cfg: LLMConfig, prompt: str, image_b64: str,
                      json_mode: bool = False) -> str:
    """Completion with one image (data URL or bare base64)."""
    if not image_b64.startswith("data:"):
        image_b64 = f"data:image/jpeg;base64,{image_b64}"
    messages = [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": image_b64}},
    ]}]
    return await chat(cfg, messages, json_mode=json_mode)


def extract_json(text: str) -> dict | list:
    """Pull the first JSON object/array out of model output."""
    text = text.strip()
    # Strip common markdown fences.
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text.strip())
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # Fall back to first balanced {..} or [..] block.
    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start = text.find(open_ch)
        if start == -1:
            continue
        depth = 0
        for i in range(start, len(text)):
            if text[i] == open_ch:
                depth += 1
            elif text[i] == close_ch:
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except json.JSONDecodeError:
                        break
    raise ValueError(f"No JSON found in LLM output: {text[:200]}")
