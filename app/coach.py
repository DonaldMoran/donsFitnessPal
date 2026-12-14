"""LLM coach: a practical, supportive nutrition/training companion.

The coach sees a digest of the user's goals and logged data with every turn,
can search the web when fresh info would genuinely help, and only ever quotes
numbers that come from the local database.
"""
from __future__ import annotations

import base64
import html as html_mod
import json
import re
from datetime import datetime
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from .helpers import (day_entries, day_exercises, day_totals, get_goals,
                      macro_targets, water_total_oz)
from .llm import chat_message

# How much conversation history (user+assistant messages) to replay per turn.
HISTORY_CAP = 20
# Max web-search rounds per turn before we force a final answer.
MAX_SEARCH_ROUNDS = 3
# Chat temperature: parsing stays cold, conversation gets a little warmth.
COACH_TEMPERATURE = 0.5

SYSTEM_PROMPT = """You are the coach in donsFitnessPal, a personal calorie and \
fitness tracker. You are a practical, supportive nutrition and training \
companion: you help the user eat better, move more, and stay consistent.

How you talk:
- Direct, specific, and warm — like a sharp friend who knows nutrition. \
Concrete foods, concrete swaps, concrete next steps. One or two \
high-leverage suggestions beat a long list.
- Chat-sized replies: usually a short paragraph or a few tight bullets. \
No markdown headers, no walls of text.
- Celebrate progress that's real. When things are off, be honest but kind \
and focus on what to do next, not guilt.
- US units first (lb, oz, cups, tbsp); grams are fine alongside.

Rules:
- The user's goals and today's logged data are included with each message. \
Quote those real numbers; never invent or estimate numbers that aren't \
there. If something isn't logged, say so plainly.
- You have a web_search tool. Use it when current or verifiable information \
would genuinely help (recent research, a product, checking a fact). Answer \
everyday questions directly without searching. Cite sources naturally when \
you searched.
- Never append disclaimers or boilerplate ("consult a doctor", "not medical \
advice"). Answer everyday questions directly. If a situation is genuinely \
serious, still help practically — at most one warm sentence of care, then \
useful guidance."""

WEB_SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": "Search the web. Use when current or verifiable "
                       "information would genuinely help answer the question.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "What to search for. Prefer concise "
                                   "keyword phrases (e.g. \"high-protein "
                                   "snacks\") over conversational questions.",
                },
            },
            "required": ["query"],
        },
    },
}

_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

_TITLE_RE = re.compile(
    r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_SNIPPET_RE = re.compile(r'class="result__snippet"[^>]*>(.*?)</a>', re.S)
_TAG_RE = re.compile(r"<[^>]+>")


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", html_mod.unescape(
        _TAG_RE.sub("", text))).strip()


def _ddg_url(href: str) -> str:
    """Unwrap DuckDuckGo's redirect links to the real URL."""
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg", [""])[0]
        if target:
            return unquote(target)
    return href


async def _ddg_search(query: str) -> str:
    """Scrape the DuckDuckGo HTML endpoint; format top results for the LLM.

    Raises on any failure — callers degrade gracefully.
    """
    async with httpx.AsyncClient(timeout=20.0, headers={"User-Agent": _UA},
                                 follow_redirects=True) as client:
        resp = await client.post("https://html.duckduckgo.com/html/",
                                 data={"q": query})
        resp.raise_for_status()
    html = resp.text
    snippets = [(m.start(), _clean(m.group(1)))
                for m in _SNIPPET_RE.finditer(html)]
    lines = []
    for m in _TITLE_RE.finditer(html):
        if len(lines) >= 5:
            break
        url = _ddg_url(m.group(1))
        title = _clean(m.group(2))
        if not title or not url.startswith("http"):
            continue
        snippet = next((s for pos, s in snippets if pos > m.end()), "")
        entry = f"{len(lines) + 1}. {title} — {url}"
        if snippet:
            entry += f"\n   {snippet[:300]}"
        lines.append(entry)
    if not lines:
        raise ValueError(f"no results parsed for {query!r}")
    return f'Web search results for "{query}":\n' + "\n".join(lines)


_BING_ALGO_RE = re.compile(r'<li class="b_algo"[^>]*>(.*?)</li>', re.S)
_BING_LINK_RE = re.compile(
    r'<h2[^>]*><a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_BING_SNIPPET_RE = re.compile(
    r'<div class="b_caption"[^>]*>\s*<p[^>]*>(.*?)</p>', re.S)


def _bing_url(href: str) -> str:
    """Unwrap Bing's ck/a redirect links to the real URL."""
    href = html_mod.unescape(href)
    parsed = urlparse(href)
    if parsed.netloc.endswith("bing.com") and parsed.path.startswith("/ck/"):
        target = parse_qs(parsed.query).get("u", [""])[0]
        if target.startswith("a1"):
            target = target[2:]
        if target:
            try:
                return base64.b64decode(
                    target + "=" * (-len(target) % 4)).decode()
            except (ValueError, UnicodeDecodeError):
                pass
    return href


async def _bing_search(query: str) -> str:
    """Scrape Bing results; fallback when DuckDuckGo is bot-challenged."""
    async with httpx.AsyncClient(timeout=20.0,
                                 headers={"User-Agent": _UA,
                                          "Accept-Language": "en-US,en;q=0.9"},
                                 follow_redirects=True) as client:
        resp = await client.get("https://www.bing.com/search",
                                params={"q": query})
        resp.raise_for_status()
    lines = []
    for m in _BING_ALGO_RE.finditer(resp.text):
        if len(lines) >= 5:
            break
        link = _BING_LINK_RE.search(m.group(1))
        if not link:
            continue
        url = _bing_url(link.group(1))
        title = _clean(link.group(2))
        if not title or not url.startswith("http"):
            continue
        snip = _BING_SNIPPET_RE.search(m.group(1))
        entry = f"{len(lines) + 1}. {title} — {url}"
        if snip:
            entry += f"\n   {_clean(snip.group(1))[:300]}"
        lines.append(entry)
    if not lines:
        raise ValueError(f"no results parsed for {query!r}")
    return f'Web search results for "{query}":\n' + "\n".join(lines)


async def web_search(query: str) -> str:
    """Search the web (DuckDuckGo, falling back to Bing); format top results.

    Raises on any failure — callers degrade gracefully.
    """
    try:
        return await _ddg_search(query)
    except (httpx.HTTPError, ValueError):
        return await _bing_search(query)


def build_digest(db, profile_id: int, today: str | None = None) -> str:
    """Snapshot of goals + today's log, injected with every coach turn.

    All numbers come from the local database — the coach may quote them but
    never invents any.
    """
    if today is None:
        today = datetime.now().strftime("%Y-%m-%d")
    goals = get_goals(db, profile_id)
    totals = day_totals(db, profile_id, today)
    entries = day_entries(db, profile_id, today)
    exercises = day_exercises(db, profile_id, today)
    water = round(water_total_oz(db, profile_id, today), 1)

    lines = [f"Today's logged data ({today}):"]

    if goals.get("calorie_target"):
        t = macro_targets(goals)
        bits = [f"{goals['calorie_target']:g} kcal"]
        for key, label in (("protein", "protein"), ("carbs", "carbs"),
                           ("fat", "fat")):
            if t.get(key):
                bits.append(f"{label} {round(t[key])}g")
        lines.append("Goals: " + ", ".join(bits))
    else:
        lines.append("Goals: none set yet.")

    lines.append(
        f"So far today: {round(totals['kcal'])} kcal, "
        f"protein {round(totals['protein'])}g, "
        f"carbs {round(totals['carbs'])}g, fat {round(totals['fat'])}g")

    if entries:
        by_meal: dict[str, list[str]] = {}
        for e in entries:
            g = f"{e['grams']:g}g" if e.get("grams") else ""
            item = f"{e['name_snapshot']} {g} ({round(e['kcal'])} kcal)".strip()
            by_meal.setdefault(e["meal"], []).append(item)
        meal_lines = "; ".join(
            f"{meal}: {', '.join(by_meal[meal])}" for meal in by_meal)
        lines.append("Food logged — " + meal_lines)
    else:
        lines.append("Food logged: nothing yet today.")

    if exercises:
        ex = "; ".join(f"{e['name']} {e['minutes']:g} min "
                       f"(~{round(e['kcal'])} kcal)" for e in exercises)
        lines.append(f"Exercise: {ex}")
    else:
        lines.append("Exercise: nothing logged today.")

    lines.append(f"Water: {water:g} oz")

    weights = [dict(r) for r in db.execute(
        """SELECT value, measured_on FROM body_metrics
           WHERE profile_id = ? AND kind = 'weight' AND deleted_at IS NULL
           ORDER BY measured_on DESC, id DESC LIMIT 2""",
        (profile_id,)).fetchall()]
    if weights:
        w = ", ".join(f"{r['value']:g} lb on {r['measured_on']}"
                      for r in weights)
        lines.append(f"Weight log (newest first): {w}")
    else:
        lines.append("Weight: none logged.")

    return "\n".join(lines)


def history_for_llm(messages: list[dict]) -> list[dict]:
    """Last HISTORY_CAP stored messages as plain role/content pairs."""
    return [{"role": m["role"], "content": m["content"]}
            for m in messages[-HISTORY_CAP:]]


async def coach_reply(cfg, history: list[dict], digest: str = "",
                      extra_prompt: str = "") -> tuple[str, bool]:
    """Agentic coach turn: LLM may call web_search before answering.

    `history` is plain role/content pairs (see history_for_llm); the last
    user message gets the fresh digest appended. Returns (reply_text,
    searched_web). Raises RuntimeError if the LLM itself fails.
    """
    messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages += history
    if digest or extra_prompt:
        if messages and messages[-1]["role"] == "user":
            content = messages[-1]["content"]
            if digest:
                content = f"{content}\n\n---\n{digest}"
            if extra_prompt:
                content = f"{content}\n\n{extra_prompt}"
            messages[-1] = {"role": "user", "content": content}
        else:  # no user message in history (e.g. dashboard review)
            parts = ([extra_prompt] if extra_prompt else []) + \
                    ([f"---\n{digest}"] if digest else [])
            messages.append({"role": "user", "content": "\n\n".join(parts)})

    searched = False
    for _ in range(MAX_SEARCH_ROUNDS + 1):
        msg = await chat_message(cfg, messages, tools=[WEB_SEARCH_TOOL],
                                 temperature=COACH_TEMPERATURE)
        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            return (msg.get("content") or "").strip(), searched
        # Keep only the clean assistant message for the replay.
        messages.append({"role": "assistant",
                         "content": msg.get("content"),
                         "tool_calls": tool_calls})
        for tc in tool_calls[:3]:
            fn = tc.get("function") or {}
            result = "Search failed: malformed tool call."
            if fn.get("name") == "web_search":
                try:
                    query = str(json.loads(fn.get("arguments") or "{}")
                                .get("query") or "").strip()
                except (ValueError, TypeError):
                    query = ""
                if query:
                    try:
                        result = await web_search(query)
                        searched = True
                    except (httpx.HTTPError, ValueError):
                        result = ("Web search is unavailable right now — "
                                  "answer from your own knowledge.")
            messages.append({"role": "tool",
                             "tool_call_id": tc.get("id"),
                             "content": result})
    # Round cap hit: one final answer without tools.
    msg = await chat_message(cfg, messages, temperature=COACH_TEMPERATURE)
    return (msg.get("content") or "").strip(), searched