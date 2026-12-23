import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import time
from html import escape
from string import Formatter
from urllib.parse import parse_qsl

from aiohttp import web
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup, MenuButtonWebApp, WebAppInfo

from info import BOT_TOKEN
from body import database as db
from body.Caption import render_caption_for_job, validate_word_input, merge_items, _is_admin_member
from body.webapp_page import PAGE
from body.webapp_link import panel_url, panel_rows, color_panel_button

logger = logging.getLogger("captionbot.webapp")

PORT = int(os.environ.get("PORT", "8000"))
MAX_AGE = 86400
PLACEHOLDERS = {
    "file_name", "smart_file_name", "file_size", "default_caption", "language", "year", "title",
    "season", "episode", "audio", "subtitle", "quality", "resolution", "source", "vcodec",
    "acodec", "extension", "duration", "empty",
}


def fail(status, message):
    cls = {400: web.HTTPBadRequest, 401: web.HTTPUnauthorized, 403: web.HTTPForbidden}[status]
    raise cls(text=json.dumps({"error": message}), content_type="application/json")


def user_from(init_data):
    data = dict(parse_qsl(init_data, keep_blank_values=True))
    received = data.pop("hash", "")
    check = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not received or not hmac.compare_digest(expected.encode(), received.encode()):
        fail(401, "Open this panel from the bot in Telegram.")
    if time.time() - int(data.get("auth_date", 0)) > MAX_AGE:
        fail(401, "Session expired. Close the panel and open it again.")
    return json.loads(data["user"])


def user_id_from(init_data):
    return int(user_from(init_data)["id"])


async def is_bot_admin(client, channel_id):
    try:
        return _is_admin_member(await client.get_chat_member(channel_id, "me"))
    except Exception as e:
        logger.warning(f"[WEBAPP] admin check failed ch={channel_id}: {e}")
        return False


async def require_channel(request):
    uid = user_id_from(request.headers.get("X-Init-Data", ""))
    try:
        channel_id = int(request.match_info["cid"])
    except ValueError:
        fail(400, "Invalid channel.")
    owned = {c.get("channel_id") for c in await db.get_user_channels(uid)}
    if channel_id not in owned or not await is_bot_admin(request.app["client"], channel_id):
        fail(403, "You can't manage this channel, or the bot is no longer admin there.")
    return channel_id


async def settings_of(client, channel_id):
    doc = await db.get_channel_cached(channel_id)
    title = doc.get("_title")
    if not title:
        try:
            title = (await client.get_chat(channel_id)).title
            await db.set_channel_title_cache(channel_id, title)
        except Exception:
            title = str(channel_id)
    return {
        "id": str(channel_id),
        "title": title,
        "caption": doc.get("caption") or "",
        "prefix": doc.get("prefix") or "",
        "suffix": doc.get("suffix") or "",
        "prefix_inline": bool(doc.get("prefix_inline")),
        "suffix_inline": bool(doc.get("suffix_inline")),
        "block_words": doc.get("block_words") or "",
        "replace_words": doc.get("replace_words") or "",
        "url_buttons": doc.get("url_buttons") or [],
        "link_remover": bool(doc.get("link_remover")),
        "emoji_remover": bool(doc.get("emoji_remover")),
    }


def clean_buttons(rows):
    result = []
    for row in rows or []:
        clean = []
        for button in row:
            text = str(button.get("text", "")).strip()
            url = str(button.get("url", "")).strip()
            if not text and not url:
                continue
            if not text or not url:
                fail(400, "Every button needs both a name and a link.")
            if not re.match(r"^(https?://|tg://|mailto:)", url, re.I):
                url = f"https://{url}"
            if any(c.isspace() for c in url):
                fail(400, f"Link for “{text}” contains spaces.")
            clean.append({"text": text, "url": url})
        if clean:
            result.append(clean)
    return result


def clean_words(kind, raw):
    if not raw.strip():
        return ""
    ok, warning, cleaned = validate_word_input(kind, raw)
    if not ok or warning:
        fail(400, re.sub(r"<[^>]+>", "", warning or "Invalid input."))
    return merge_items("", cleaned)[0]


async def list_channels(request):
    user = user_from(request.headers.get("X-Init-Data", ""))
    uid = int(user["id"])
    client = request.app["client"]
    gate = asyncio.Semaphore(8)

    async def check(entry):
        channel_id = entry.get("channel_id")
        async with gate:
            if not await is_bot_admin(client, channel_id):
                return None
            try:
                title = (await client.get_chat(channel_id)).title
            except Exception:
                title = entry.get("channel_title") or str(channel_id)
        doc = await db.get_channel_cached(channel_id)
        return {"id": str(channel_id), "title": title, "has_caption": bool(doc.get("caption"))}

    found = await asyncio.gather(*[check(c) for c in await db.get_user_channels(uid)])
    me = client.me or await client.get_me()
    return web.json_response({
        "channels": [c for c in found if c],
        "bot": me.username,
        "user": {
            "id": str(uid),
            "name": " ".join(filter(None, [user.get("first_name"), user.get("last_name")])) or "User",
            "username": user.get("username") or "",
        },
    })


async def get_channel(request):
    channel_id = await require_channel(request)
    return web.json_response(await settings_of(request.app["client"], channel_id))


async def save_channel(request):
    channel_id = await require_channel(request)
    body = await request.json()
    text = {k: str(body[k]).strip() for k in ("caption", "prefix", "suffix") if k in body}
    if any(len(v) > 4096 for v in text.values()):
        fail(400, "Text is too long.")
    words = {k: clean_words(kind, str(body[k]))
             for k, kind in (("block_words", "block"), ("replace_words", "replace")) if k in body}
    buttons = clean_buttons(body["url_buttons"]) if "url_buttons" in body else None
    setters = {
        "caption": (db.updateCap, db.delete_channel_caption),
        "prefix": (db.set_prefix, db.delete_prefix),
        "suffix": (db.set_suffix, db.delete_suffix),
        "block_words": (db.set_block_words, db.delete_block_words),
        "replace_words": (db.set_replace_words, db.delete_replace_words_db),
    }
    for key, value in {**text, **words}.items():
        save, delete = setters[key]
        await (save(channel_id, value) if value else delete(channel_id))
    if buttons is not None:
        await (db.set_url_buttons(channel_id, buttons) if buttons else db.delete_url_buttons(channel_id))
    for kind in ("prefix", "suffix"):
        if f"{kind}_inline" in body:
            await db.set_affix_inline(channel_id, kind, bool(body[f"{kind}_inline"]))
    if "link_remover" in body:
        await db.set_link_remover_status(channel_id, bool(body["link_remover"]))
    if "emoji_remover" in body:
        await db.set_emoji_remover_status(channel_id, bool(body["emoji_remover"]))
    return web.json_response(await settings_of(request.app["client"], channel_id))


async def reset_channel(request):
    channel_id = await require_channel(request)
    for delete in (db.delete_channel_caption, db.delete_block_words, db.delete_replace_words_db,
                   db.delete_prefix, db.delete_suffix):
        await delete(channel_id)
    await db.set_affix_inline(channel_id, "prefix", False)
    await db.set_affix_inline(channel_id, "suffix", False)
    await db.set_link_remover_status(channel_id, False)
    await db.set_emoji_remover_status(channel_id, False)
    db._CHANNEL_CACHE.pop(channel_id, None)
    return web.json_response(await settings_of(request.app["client"], channel_id))


async def preview(request):
    channel_id = await require_channel(request)
    body = await request.json()
    saved = await settings_of(request.app["client"], channel_id)
    s = {**saved, **(body.get("draft") or {})}
    raw_name = str(body.get("file_name") or "")[:300]
    original = str(body.get("file_caption") or "")[:2000]
    template = str(s.get("caption") or "").strip()
    if not template:
        return web.json_response({"caption": escape(original, False), "buttons": [],
                                  "note": "No caption set, so the bot leaves files unedited."})
    note = ""
    try:
        unknown = [f for _, f, _, _ in Formatter().parse(template) if f is not None and f not in PLACEHOLDERS]
        if unknown:
            note = "Unknown placeholder: {%s}" % unknown[0]
    except ValueError:
        note = "A { or } is not closed."
    caption, _ = render_caption_for_job({
        "chat_id": channel_id,
        "message_id": 0,
        "file_name": raw_name.replace("_", " ").replace(".", " "),
        "original_file_name": raw_name,
        "default_caption_plain": original,
        "default_caption_html": escape(original, False),
        "file_size": "1.40 GB",
        "cap_template": template,
        "link_remover_on": bool(s.get("link_remover")),
        "emoji_remover_on": bool(s.get("emoji_remover")),
        "blocked_words_raw": s.get("block_words") or "",
        "replace_raw": s.get("replace_words") or "",
        "prefix": s.get("prefix") or "",
        "suffix": s.get("suffix") or "",
        "prefix_inline": bool(s.get("prefix_inline")),
        "suffix_inline": bool(s.get("suffix_inline")),
    })
    return web.json_response({"caption": caption, "buttons": s.get("url_buttons") or [], "note": note})


async def page(request):
    return web.Response(text=PAGE, content_type="text/html", headers={"Cache-Control": "no-store"})


async def health(request):
    return web.Response(text="Silicon Developer")


async def on_bot_start(client):
    app = web.Application(client_max_size=64 * 1024)
    app["client"] = client
    app.add_routes([
        web.get("/", health),
        web.get("/app", page),
        web.get("/api/channels", list_channels),
        web.get("/api/channel/{cid}", get_channel),
        web.post("/api/channel/{cid}", save_channel),
        web.post("/api/channel/{cid}/preview", preview),
        web.post("/api/channel/{cid}/reset", reset_channel),
    ])
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner, "0.0.0.0", PORT).start()
    except OSError as e:
        await runner.cleanup()
        logger.error(f"[WEBAPP] port {PORT} unavailable, setting panel is off: {e}")
        return
    client.webapp_runner = runner
    logger.info(f"[WEBAPP] listening on port {PORT}")
    url = panel_url()
    if url:
        try:
            await client.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text="Setting Panel", web_app=WebAppInfo(url=url))
            )
        except Exception as e:
            logger.warning(f"[WEBAPP] menu button not set: {e}")


@Client.on_message(filters.command("webapp") & filters.private)
async def webapp_cmd(client, message):
    rows = panel_rows()
    if not rows:
        return await message.reply_text("⚠️ Setting panel is not configured. Set WEBAPP_URL.")
    sent = await message.reply_text("⚙️ Manage your channels in the setting panel.", reply_markup=InlineKeyboardMarkup(rows))
    await color_panel_button(sent, rows)
