"""Coach chat page, dashboard review card, and clear-with-undo."""
from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from .coach import build_digest, coach_reply, history_for_llm
from .config import AppConfig
from .db import get_db
from .helpers import get_profile, now_local

router = APIRouter(prefix="/p")

# Set by main.py
templates = None
config: AppConfig = None

REVIEW_PROMPT = (
    "Give me a quick review of how today is going against my goals: am I on "
    "track, and what are one or two concrete things I should do for the rest "
    "of the day?")


def _messages(db, profile_id: int) -> list[dict]:
    return [dict(r) for r in db.execute(
        """SELECT id, role, content, searched, logged_at FROM coach_messages
           WHERE profile_id = ? AND deleted_at IS NULL ORDER BY id""",
        (profile_id,)).fetchall()]


def _page(request: Request, profile, slug: str, messages: list[dict],
          toast: str = "", undo_max_id: int | None = None,
          status_code: int = 200):
    return templates.TemplateResponse(
        request, "coach.html",
        {"profile": dict(profile), "slug": slug, "messages": messages,
         "toast": toast, "undo_max_id": undo_max_id, "error": ""},
        status_code=status_code)


@router.get("/{slug}/coach", response_class=HTMLResponse)
async def coach_page(request: Request, slug: str):
    from .routes_log import _dashboard
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return _dashboard(request, slug, status_code=404)
        messages = _messages(db, profile["id"])
    return _page(request, profile, slug, messages)


@router.post("/{slug}/coach/send", response_class=HTMLResponse)
async def coach_send(request: Request, slug: str, text: str = Form("")):
    """Save the user's message, get a coach reply, return the thread partial.

    On LLM failure the user's message stays saved and an inline error is
    shown — nothing is lost.
    """
    from .routes_log import _dashboard
    text = text.strip()
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return _dashboard(request, slug, status_code=404)
        pid = profile["id"]
        if text:
            db.execute(
                "INSERT INTO coach_messages (profile_id, role, content, "
                "logged_at) VALUES (?, 'user', ?, ?)",
                (pid, text, now_local()))
        messages = _messages(db, pid)
        if not text:
            return templates.TemplateResponse(
                request, "_coach_thread.html",
                {"messages": messages, "error": ""}, status_code=200)
        history = history_for_llm(messages)
        digest = build_digest(db, pid)

    error = ""
    try:
        reply, searched = await coach_reply(config.llm, history, digest=digest)
    except RuntimeError:
        reply, searched = "", False
        error = ("The coach couldn't answer just now — your message is "
                 "saved, try again in a moment.")
    if not reply and not error:
        error = "The coach came back empty — try asking again."

    if reply:
        with get_db(config.db_path) as db:
            pid = profile["id"]
            db.execute(
                "INSERT INTO coach_messages (profile_id, role, content, "
                "searched, logged_at) VALUES (?, 'assistant', ?, ?, ?)",
                (pid, reply, 1 if searched else 0, now_local()))
            messages = _messages(db, pid)
    return templates.TemplateResponse(
        request, "_coach_thread.html",
        {"messages": messages, "error": error}, status_code=200)


@router.post("/{slug}/coach/review", response_class=HTMLResponse)
async def coach_review(request: Request, slug: str, date: str = Form("")):
    """Dashboard card: one-shot verdict on the viewed day vs goals."""
    from .routes_log import _dashboard, _resolve_date
    view_date = _resolve_date(date)
    is_today = view_date == now_local()[:10]
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return _dashboard(request, slug, status_code=404)
        digest = build_digest(db, profile["id"], view_date)
    prompt = REVIEW_PROMPT if is_today else (
        f"Give me a quick review of how {view_date} went against my goals: "
        "did I hit them, and what's one thing to do differently next time?")
    review = ""
    try:
        review, _ = await coach_reply(config.llm, [], digest=digest,
                                      extra_prompt=prompt)
    except RuntimeError:
        review = ""
    return _dashboard(request, slug, review=review, date=date)


@router.post("/{slug}/coach/clear", response_class=HTMLResponse)
async def coach_clear(request: Request, slug: str):
    """Soft-delete the whole chat; the toast offers undo."""
    from .routes_log import _dashboard
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return _dashboard(request, slug, status_code=404)
        pid = profile["id"]
        max_id = db.execute(
            """SELECT COALESCE(MAX(id), 0) FROM coach_messages
               WHERE profile_id = ? AND deleted_at IS NULL""",
            (pid,)).fetchone()[0]
        db.execute(
            """UPDATE coach_messages SET deleted_at = datetime('now', 'localtime')
               WHERE profile_id = ? AND deleted_at IS NULL""", (pid,))
    return _page(request, profile, slug, [], toast="Chat cleared",
                 undo_max_id=max_id or None)


@router.post("/{slug}/coach/undo-clear", response_class=HTMLResponse)
async def coach_undo_clear(request: Request, slug: str,
                           max_id: int = Form(0)):
    """Restore everything cleared by the last clear (ids <= max_id)."""
    from .routes_log import _dashboard
    with get_db(config.db_path) as db:
        profile = get_profile(db, slug)
        if profile is None:
            return _dashboard(request, slug, status_code=404)
        pid = profile["id"]
        db.execute(
            """UPDATE coach_messages SET deleted_at = NULL
               WHERE profile_id = ? AND deleted_at IS NOT NULL AND id <= ?""",
            (pid, max_id))
        messages = _messages(db, pid)
    return _page(request, profile, slug, messages, toast="Chat restored")