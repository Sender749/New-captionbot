import asyncio
import html
import logging
import secrets
import time

from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.errors import FloodWait
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from info import ADMIN

logger = logging.getLogger("captionbot.wizard")

TTL_S = 600
PAGE_SIZE = 8
EDIT_GAP_S = 1.5
SWEEP_S = 30
SID_RE = r"^wz:([0-9a-f]{6}):(.+)$"
BAR_FULL = "▰"
BAR_EMPTY = "▱"

_SESSIONS = {}
_ACTIVE = {}
_AWAITING = {}
_TASKS = set()


def _spawn(coro):
    task = asyncio.create_task(coro)
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return task


async def _safe_delete(message):
    try:
        await message.delete()
    except Exception as e:
        logger.debug("wizard delete failed: %s", e)


def bar(done, total, width=10):
    total = max(1, total)
    filled = max(0, min(width, round(width * done / total)))
    return BAR_FULL * filled + BAR_EMPTY * (width - filled)


def confirm_step(key, question, label="Confirm", yes="✅ Yes", no="❌ No"):
    return {
        "key": key,
        "label": label,
        "question": question,
        "options": [(yes, "yes"), (no, "no")],
        "columns": 2,
        "cancel_values": ("no",),
        "cancel_text": "Cancelled",
        "no_back": True,
    }


class Session:
    def __init__(self, client, admin_id, chat_id, title, steps, on_done, data):
        self.sid = secrets.token_hex(3)
        self.client = client
        self.admin_id = admin_id
        self.chat_id = chat_id
        self.title = title
        self.steps = steps
        self.on_done = on_done
        self.data = data or {}
        self.answers = {}
        self.idx = 0
        self.page = 0
        self.opts = []
        self.labels = []
        self.shown = {}
        self.error = ""
        self.awaiting = False
        self.panel = None
        self.ts = time.monotonic()
        self.alive = True
        self.sweeper = None


class Ctx:
    def __init__(self, session):
        self.client = session.client
        self.answers = dict(session.answers)
        self.data = session.data
        self.admin_id = session.admin_id
        self.chat_id = session.chat_id
        self.panel = session.panel
        self.title = session.title
        self._last = 0.0

    async def edit(self, text):
        self._last = time.monotonic()
        try:
            await self.panel.edit_text(text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
        except FloodWait as e:
            await asyncio.sleep(min(e.value, 5))
        except Exception as e:
            logger.debug("wizard edit failed: %s", e)

    async def progress(self, text):
        if time.monotonic() - self._last < EDIT_GAP_S:
            return
        await self.edit(text)

    async def stage(self, done, total, text):
        await self.edit("%s\n\n%s %d/%d · %s" % (self.title, bar(done, total), done, total, text))

    async def close(self):
        await _safe_delete(self.panel)

    def close_later(self, delay):
        async def _later():
            await asyncio.sleep(delay)
            await self.close()
        _spawn(_later())


def _get(sid):
    s = _SESSIONS.get(sid)
    if s and time.monotonic() - s.ts > TTL_S:
        _drop(s)
        return None
    return s


def _drop(s, delete_panel=False):
    s.alive = False
    _SESSIONS.pop(s.sid, None)
    if _ACTIVE.get(s.admin_id) == s.sid:
        _ACTIVE.pop(s.admin_id, None)
    if _AWAITING.get(s.admin_id) == s.sid:
        _AWAITING.pop(s.admin_id, None)
    if s.sweeper:
        s.sweeper.cancel()
    if delete_panel and s.panel:
        _spawn(_safe_delete(s.panel))


async def _sweep(s):
    try:
        while s.alive:
            await asyncio.sleep(SWEEP_S)
            if time.monotonic() - s.ts > TTL_S:
                _drop(s, delete_panel=True)
                return
    except asyncio.CancelledError:
        return


async def _options(s, step):
    opts = step["options"]
    if callable(opts):
        opts = await opts(Ctx(s))
    return list(opts)


def _display(step, value):
    fmt = step.get("fmt")
    if fmt:
        return fmt(value)
    opts = step.get("options")
    if not callable(opts):
        for text, val in opts:
            if val == value:
                return text
    return str(value)


def _summary(s):
    lines = []
    for step in s.steps[:s.idx]:
        key = step["key"]
        if key in s.answers:
            shown = s.shown.get(key) or _display(step, s.answers[key])
            lines.append("• %s: <b>%s</b>" % (html.escape(step["label"]), html.escape(shown)))
    return "\n".join(lines)


async def _render(s):
    step = s.steps[s.idx]
    opts = await _options(s, step)
    s.opts = [v for _, v in opts]
    s.labels = [t for t, _ in opts]
    paged = bool(step.get("paged"))
    total_pages = max(1, (len(opts) + PAGE_SIZE - 1) // PAGE_SIZE) if paged else 1
    s.page = max(0, min(s.page, total_pages - 1))
    start = s.page * PAGE_SIZE if paged else 0
    chunk = list(enumerate(opts))[start:start + PAGE_SIZE] if paged else list(enumerate(opts))
    columns = 1 if paged else max(1, step.get("columns", 2))
    rows, row = [], []
    for i, (text, _) in chunk:
        row.append(InlineKeyboardButton(text[:48], callback_data="wz:%s:c:%d" % (s.sid, i)))
        if len(row) == columns:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    if paged and total_pages > 1:
        nav = []
        if s.page > 0:
            nav.append(InlineKeyboardButton("⬅️", callback_data="wz:%s:p:%d" % (s.sid, s.page - 1)))
        nav.append(InlineKeyboardButton("%d/%d" % (s.page + 1, total_pages), callback_data="wz:%s:n" % s.sid))
        if s.page < total_pages - 1:
            nav.append(InlineKeyboardButton("➡️", callback_data="wz:%s:p:%d" % (s.sid, s.page + 1)))
        rows.append(nav)
    custom = step.get("custom")
    if custom:
        rows.append([InlineKeyboardButton(custom["button"], callback_data="wz:%s:u" % s.sid)])
    ctl = []
    if s.idx > 0 and not step.get("no_back"):
        ctl.append(InlineKeyboardButton("⬅️ Back", callback_data="wz:%s:b" % s.sid))
    ctl.append(InlineKeyboardButton("✖ Cancel", callback_data="wz:%s:x" % s.sid))
    rows.append(ctl)
    parts = [s.title]
    summary = _summary(s)
    if summary:
        parts.append(summary)
    if s.error:
        parts.append("⚠️ %s" % html.escape(s.error))
    if not opts:
        parts.append("Nothing to choose from here.")
    parts.append(step["question"])
    await _edit_panel(s, "\n\n".join(parts), InlineKeyboardMarkup(rows))


async def _render_awaiting(s):
    step = s.steps[s.idx]
    text = "%s\n\n%s" % (s.title, step["custom"]["prompt"])
    if s.error:
        text += "\n\n⚠️ %s" % html.escape(s.error)
    markup = InlineKeyboardMarkup([[
        InlineKeyboardButton("⬅️ Back", callback_data="wz:%s:r" % s.sid),
        InlineKeyboardButton("✖ Cancel", callback_data="wz:%s:x" % s.sid),
    ]])
    await _edit_panel(s, text, markup)


async def _edit_panel(s, text, markup):
    try:
        await s.panel.edit_text(text, reply_markup=markup, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
    except FloodWait as e:
        await asyncio.sleep(min(e.value, 5))
    except Exception as e:
        logger.debug("wizard panel edit failed: %s", e)


async def start(client, message, title, steps, on_done, data=None):
    admin_id = message.from_user.id
    old = _SESSIONS.get(_ACTIVE.get(admin_id))
    if old:
        _drop(old, delete_panel=True)
    s = Session(client, admin_id, message.chat.id, title, steps, on_done, data)
    s.panel = await client.send_message(message.chat.id, "⏳", parse_mode=ParseMode.HTML)
    _SESSIONS[s.sid] = s
    _ACTIVE[admin_id] = s.sid
    s.sweeper = _spawn(_sweep(s))
    await _safe_delete(message)
    await _render(s)
    return s


async def _choose(s, value, query=None, shown=None):
    step = s.steps[s.idx]
    if value in step.get("cancel_values", ()):
        _drop(s, delete_panel=True)
        if query:
            await query.answer(step.get("cancel_text", "Cancelled"))
        return
    s.answers[step["key"]] = value
    if shown:
        s.shown[step["key"]] = shown
    s.idx += 1
    s.page = 0
    s.error = ""
    s.awaiting = False
    if _AWAITING.get(s.admin_id) == s.sid:
        _AWAITING.pop(s.admin_id, None)
    if s.idx >= len(s.steps):
        await _finish(s)
    else:
        await _render(s)


async def _finish(s):
    ctx = Ctx(s)
    _drop(s)
    await ctx.edit("%s\n\n⏳ Working…" % s.title)

    async def _run():
        try:
            await s.on_done(s.client, ctx)
        except Exception as e:
            logger.exception("wizard action failed: %s", e)
            await ctx.edit("%s\n\n❌ Failed: <code>%s</code>" % (s.title, html.escape(str(e))[:500]))

    _spawn(_run())


@Client.on_callback_query(filters.regex(SID_RE) & ~filters.user(ADMIN))
async def wizard_denied_cb(client, query):
    await query.answer("Admins only.", show_alert=True)


@Client.on_callback_query(filters.regex(SID_RE) & filters.user(ADMIN))
async def wizard_cb(client, query):
    sid, act = query.matches[0].group(1), query.matches[0].group(2)
    s = _get(sid)
    if not s:
        await query.answer("This menu expired. Send the command again.", show_alert=True)
        await _safe_delete(query.message)
        return
    if query.from_user.id != s.admin_id:
        await query.answer("This menu belongs to another admin.", show_alert=True)
        return
    s.ts = time.monotonic()
    if act == "n":
        await query.answer()
    elif act == "x":
        _drop(s, delete_panel=True)
        await query.answer("Cancelled")
    elif act == "b":
        await query.answer()
        if s.idx > 0:
            s.idx -= 1
            s.answers.pop(s.steps[s.idx]["key"], None)
            s.shown.pop(s.steps[s.idx]["key"], None)
            s.page, s.error, s.awaiting = 0, "", False
            _AWAITING.pop(s.admin_id, None)
        await _render(s)
    elif act == "r":
        await query.answer()
        s.error, s.awaiting = "", False
        _AWAITING.pop(s.admin_id, None)
        await _render(s)
    elif act == "u":
        await query.answer()
        if s.steps[s.idx].get("custom"):
            s.awaiting, s.error = True, ""
            _AWAITING[s.admin_id] = s.sid
            await _render_awaiting(s)
    elif act.startswith("p:"):
        await query.answer()
        s.page = int(act[2:])
        await _render(s)
    elif act.startswith("c:"):
        i = int(act[2:])
        if not (0 <= i < len(s.opts)):
            await query.answer("Please pick again.", show_alert=True)
            await _render(s)
            return
        await query.answer()
        await _choose(s, s.opts[i], query, shown=s.labels[i])


def _awaiting_input(_, __, message):
    if not message.from_user or not message.text or message.text.startswith("/"):
        return False
    sid = _AWAITING.get(message.from_user.id)
    return bool(sid and _get(sid))


@Client.on_message(filters.private & filters.user(ADMIN) & filters.create(_awaiting_input), group=-1)
async def wizard_input(client, message):
    s = _get(_AWAITING.get(message.from_user.id))
    text = message.text.strip()
    await _safe_delete(message)
    if s and s.awaiting:
        s.ts = time.monotonic()
        try:
            value = s.steps[s.idx]["custom"]["parse"](text)
        except ValueError as e:
            s.error = str(e) or "That value is not valid."
            await _render_awaiting(s)
        else:
            await _choose(s, value)
    message.stop_propagation()
