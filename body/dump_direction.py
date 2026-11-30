import asyncio
import html
import logging
import time
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from body.database import (
    chnl_ids,
    users,
    get_channel_cached,
    set_channel_title_cache,
    get_channel_title_cached,
    is_dump_skip,
    get_dump_destination,
    set_dump_destination,
    clear_dump_destination,
    get_all_dump_skip_channels,
    get_channel_owner,
)
from types import SimpleNamespace

from info import ADMIN, CP_CH
from body import cmd_wizard

logger = logging.getLogger("captionbot.dump_direction")

_ADMIN_FILTER = filters.user(ADMIN)

CHANNELS_PER_PAGE = 10

# ── Lightweight cache of "channels the bot is admin in" ──────────────────────
# Same idea as admin_channels.py's channel-list cache: avoids re-scanning
# chnl_ids on every Next/Back tap, so pagination feels instant.
_DEST_LIST_CACHE: dict = {"data": None, "ts": 0.0}
_DEST_LIST_TTL   = 30  # seconds

CONFIRM_TTL_S = 300
_CONFIRM_TASKS = set()


async def _delete_later(message, delay):
    await asyncio.sleep(delay)
    try:
        await message.delete()
    except Exception as e:
        logger.debug(f"[DUMP_CHANGE] confirmation delete failed: {e}")


async def _send_confirmation(client: Client, query, source_id: int, dest_id):
    src_title = html.escape(await _resolve_title(client, source_id))
    if dest_id:
        dest_title = html.escape(await _resolve_title(client, dest_id))
        dest_text = f"{dest_title} (<code>{dest_id}</code>)"
        head = "✅ <b>Dump destination changed</b>"
    else:
        dest_text = "Default (CP_CH dump channel)"
        head = "♻️ <b>Dump destination reset</b>"
    text = (
        f"{head}\n\n"
        f"📢 <b>Source channel:</b> {src_title} (<code>{source_id}</code>)\n"
        f"📥 <b>New destination:</b> {dest_text}\n\n"
        "🕔 This message will be deleted in 5 minutes."
    )
    sent = await client.send_message(query.message.chat.id, text)
    task = asyncio.create_task(_delete_later(sent, CONFIRM_TTL_S))
    _CONFIRM_TASKS.add(task)
    task.add_done_callback(_CONFIRM_TASKS.discard)


async def _get_all_registered_channels(force: bool = False) -> list:
    """
    Channels available as dump-redirect destinations: only channels that
    belong to an ADMIN (an id listed in the ADMIN env var), scanned from
    the `users` collection (the same place admin_channels.py reads
    "who added which channel" from) and cross-checked against chnl_ids so
    only channels the bot is actually registered as admin in are offered.

    Previously this scanned chnl_ids directly, which holds EVERY channel
    the bot is admin in -- including channels regular (non-admin) users
    added for their own caption editing. That let an admin accidentally
    redirect a channel's dump copies into some random user's channel.
    Restricting the picker to admin-owned channels only keeps dump
    destinations to channels the admins themselves control.
    """
    now = time.time()
    if not force and _DEST_LIST_CACHE["data"] is not None and (now - _DEST_LIST_CACHE["ts"]) < _DEST_LIST_TTL:
        return _DEST_LIST_CACHE["data"]

    admin_ids = set(ADMIN) if isinstance(ADMIN, (list, tuple, set)) else {ADMIN}

    # Bot-is-admin registry, for the title cache and to make sure we only
    # ever offer channels the bot is actually still registered in.
    registered = {}
    async for doc in chnl_ids.find({}, {"chnl_id": 1, "_title": 1}):
        cid = doc.get("chnl_id")
        if cid is None:
            continue
        registered[cid] = doc.get("_title")

    seen = set()
    result = []
    async for doc in users.find({"_id": {"$in": list(admin_ids)}}, {"_id": 1, "channels": 1}):
        for ch in doc.get("channels", []):
            cid = ch.get("channel_id")
            if not cid or cid in seen or cid not in registered:
                continue
            seen.add(cid)
            result.append({
                "channel_id": cid,
                "channel_title": registered.get(cid) or ch.get("channel_title") or str(cid),
            })
    result.sort(key=lambda c: c["channel_title"].casefold())

    _DEST_LIST_CACHE["data"] = result
    _DEST_LIST_CACHE["ts"]   = now
    return result


async def _resolve_title(client: Client, channel_id: int) -> str:
    """Cached title lookup with a live get_chat() fallback, same pattern
    used by admin_channels.py's channel-detail screen."""
    doc = await get_channel_cached(channel_id)
    title = doc.get("_title")
    if title:
        return title
    try:
        chat = await client.get_chat(channel_id)
        title = getattr(chat, "title", None) or str(channel_id)
        await set_channel_title_cache(channel_id, title)
    except Exception:
        title = str(channel_id)
    return title


# ── /dump_change command ──────────────────────────────────────────────────────

def _parse_channel_id(text):
    try:
        return int((text or "").strip())
    except ValueError:
        raise ValueError("Send the channel ID as a number, like -1001234567890.")


async def _source_channel_options(ctx):
    rows = []
    async for doc in chnl_ids.find({}, {"chnl_id": 1, "_title": 1}):
        cid = doc.get("chnl_id")
        if cid is None:
            continue
        rows.append((f"📢 {doc.get('_title') or cid}", cid))
    rows.sort(key=lambda r: r[0].casefold())
    return rows


async def _run_dump_change_wizard(client: Client, ctx):
    source_id = ctx.answers["source"]
    logger.info(f"[DUMP_CHANGE] admin={ctx.admin_id} opened source={source_id}")
    await _render_dump_change(client, SimpleNamespace(data="wizard", message=ctx.panel), source_id, page=0, force_refresh=True)


@Client.on_message(filters.private & _ADMIN_FILTER & filters.command("dump_change"))
async def dump_change_cmd(client: Client, message):
    if len(message.command) == 1:
        steps = [{
            "key": "source",
            "label": "Source channel",
            "question": "Which channel's dump copies do you want to redirect?",
            "options": _source_channel_options,
            "paged": True,
            "fmt": str,
            "custom": {
                "button": "✏️ Type channel ID",
                "prompt": "Send the source channel ID, like <code>-1001234567890</code>.",
                "parse": _parse_channel_id,
            },
        }]
        await cmd_wizard.start(client, message, "📡 <b>Dump direction</b>", steps, _run_dump_change_wizard)
        return
    if len(message.command) != 2:
        return await message.reply_text(
            "❌ <b>Usage:</b>\n<code>/dump_change -100xxxxxxxxxx</code>\n\n"
            "Pass the <b>source</b> channel whose edited-file dump copies "
            "you want to redirect to another channel.",
        )
    try:
        source_id = int(message.command[1])
    except ValueError:
        return await message.reply_text("❌ Invalid channel ID.")

    logger.info(f"[DUMP_CHANGE] admin={message.from_user.id} opened source={source_id}")
    try:
        await _render_dump_change(client, message, source_id, page=0, force_refresh=True)
    except Exception as e:
        logger.exception(f"[DUMP_CHANGE] render failed source={source_id}: {e}")
        try:
            await message.reply_text(f"❌ Failed to load dump settings:\n<code>{e}</code>")
        except Exception:
            pass


# ── Renderer (shared by the command and every callback below) ────────────────

async def _render_dump_change(client: Client, target, source_id: int, page: int = 0, force_refresh: bool = False):
    is_query = hasattr(target, "data")   # True → CallbackQuery

    src_title  = await _resolve_title(client, source_id)
    skip_state = await is_dump_skip(source_id)
    dest_id    = await get_dump_destination(source_id)

    if dest_id:
        dest_title = await _resolve_title(client, dest_id)
        dest_text  = f"{dest_title} (<code>{dest_id}</code>)"
    else:
        dest_text = "Default (CP_CH dump channel)"

    try:
        channels = await _get_all_registered_channels(force=force_refresh)
    except Exception as e:
        logger.exception(f"[DUMP_CHANGE] failed to fetch channel list: {e}")
        text = f"❌ <b>Failed to load channel list.</b>\n<code>{e}</code>"
        if is_query:
            await target.message.edit_text(text)
        else:
            await target.reply_text(text)
        return

    # A channel can't dump into itself.
    candidates = [c for c in channels if c["channel_id"] != source_id]

    total_pages = max(1, (len(candidates) + CHANNELS_PER_PAGE - 1) // CHANNELS_PER_PAGE)
    page = max(0, min(page, total_pages - 1))
    start = page * CHANNELS_PER_PAGE
    page_channels = candidates[start:start + CHANNELS_PER_PAGE]

    kb = [[InlineKeyboardButton("♻️ Default (CP_CH)", callback_data=f"dchg_def_{source_id}")]]

    for ch in page_channels:
        kb.append([InlineKeyboardButton(
            f"📢 {ch['channel_title']}",
            callback_data=f"dchg_sel_{source_id}_{ch['channel_id']}",
        )])

    if not candidates:
        kb.append([InlineKeyboardButton("— No other channels available —", callback_data="noop")])
    elif len(candidates) > CHANNELS_PER_PAGE:
        nav_row = []
        if page > 0:
            nav_row.append(InlineKeyboardButton("⬅️", callback_data=f"dchg_pg_{source_id}_{page - 1}"))
        nav_row.append(InlineKeyboardButton(f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav_row.append(InlineKeyboardButton("➡️", callback_data=f"dchg_pg_{source_id}_{page + 1}"))
        kb.append(nav_row)

    kb.append([InlineKeyboardButton("❌", callback_data="close_msg")])

    text = (
        "📡 <b>Dump Direction Settings</b>\n\n"
        f"📢 <b>Channel:</b> {src_title}\n"
        f"🆔 <b>Channel ID:</b> <code>{source_id}</code>\n"
        f"🗑 <b>Dump skip:</b> {'✅ Enabled' if skip_state else '❌ Disabled'}\n"
        f"📥 <b>Current dump destination:</b> {dest_text}\n\n"
        "Select a channel below to forward this channel's edited files "
        "there instead of the default dump channel, or tap "
        "<b>♻️ Default</b> to cancel any redirect."
    )

    if is_query:
        await target.message.edit_text(text, reply_markup=InlineKeyboardMarkup(kb))
    else:
        await target.reply_text(text, reply_markup=InlineKeyboardMarkup(kb))


# ── Pagination ─────────────────────────────────────────────────────────────────

@Client.on_callback_query(filters.regex(r"^dchg_pg_(-?\d+)_(\d+)$") & _ADMIN_FILTER)
async def dchg_page_nav(client: Client, query):
    await query.answer()
    source_id = int(query.matches[0].group(1))
    page      = int(query.matches[0].group(2))
    try:
        await _render_dump_change(client, query, source_id, page=page)
    except Exception as e:
        logger.exception(f"[DUMP_CHANGE] pagination failed source={source_id} page={page}: {e}")
        await query.answer(f"❌ Failed to load page: {e}", show_alert=True)


# ── Select a destination channel ──────────────────────────────────────────────

@Client.on_callback_query(filters.regex(r"^dchg_sel_(-?\d+)_(-?\d+)$") & _ADMIN_FILTER)
async def dchg_select(client: Client, query):
    source_id = int(query.matches[0].group(1))
    dest_id   = int(query.matches[0].group(2))
    try:
        await set_dump_destination(source_id, dest_id)
        logger.info(f"[DUMP_CHANGE] admin={query.from_user.id} source={source_id} -> dest={dest_id}")
        await query.answer("✅ Dump destination updated")
        await _render_dump_change(client, query, source_id, page=0)
        await _send_confirmation(client, query, source_id, dest_id)
    except Exception as e:
        logger.exception(f"[DUMP_CHANGE] select failed source={source_id} dest={dest_id}: {e}")
        await query.answer(f"❌ Failed to save: {e}", show_alert=True)


# ── Reset to default (CP_CH) ──────────────────────────────────────────────────

@Client.on_callback_query(filters.regex(r"^dchg_def_(-?\d+)$") & _ADMIN_FILTER)
async def dchg_default(client: Client, query):
    source_id = int(query.matches[0].group(1))
    try:
        await clear_dump_destination(source_id)
        logger.info(f"[DUMP_CHANGE] admin={query.from_user.id} source={source_id} reset to default")
        await query.answer("♻️ Reset to default dump channel")
        await _render_dump_change(client, query, source_id, page=0)
        await _send_confirmation(client, query, source_id, None)
    except Exception as e:
        logger.exception(f"[DUMP_CHANGE] reset failed source={source_id}: {e}")
        await query.answer(f"❌ Failed to reset: {e}", show_alert=True)


# ── /dump_skip list ───────────────────────────────────────────────────────────
# Paginated viewer for every channel currently in dump-skip mode. Used both
# as its own command (/dump_skip_list) and right after /dump_skip or
# /remove_dump toggles a channel (Caption.py calls render_dump_skip_list()).
#
# Replaces the old format_dump_skip_list() (previously in Caption.py), which
# called client.get_chat() one at a time, sequentially, for EVERY dump-skip
# channel with no pagination -- the more skip-channels existed, the slower
# every single reply got. This version only resolves the 10 channels on the
# current page, and prefers the already-cached title (chnl_ids._title) over
# a live API call.

def _private_channel_link(channel_id: int) -> str:
    """
    A t.me/c/<internal_id> deep link. Works for ANY channel -- public or
    private -- as long as the viewer (the admin tapping it) is already a
    member, which they are by definition since they're managing it here.
    Needs no stored/looked-up @username at all, so it's free to build.
    """
    cid_str = str(channel_id)
    internal_id = cid_str[4:] if cid_str.startswith("-100") else cid_str.lstrip("-")
    return f"https://t.me/c/{internal_id}/1"


async def _render_dump_skip_list(client: Client, target, page: int = 0):
    is_query = hasattr(target, "data")   # True → CallbackQuery

    try:
        items = await get_all_dump_skip_channels()
    except Exception as e:
        logger.exception(f"[DUMP_SKIP_LIST] failed to fetch list: {e}")
        text = f"❌ <b>Failed to load dump-skip list.</b>\n<code>{e}</code>"
        if is_query:
            await target.message.edit_text(text)
        else:
            await target.reply_text(text)
        return

    if not items:
        text = "📭 <b>No dump-skip channels.</b>"
        kb = [[InlineKeyboardButton("❌", callback_data="close_msg")]]
        if is_query:
            await target.message.edit_text(text, reply_markup=InlineKeyboardMarkup(kb))
        else:
            await target.reply_text(text, reply_markup=InlineKeyboardMarkup(kb))
        return

    items.sort(key=lambda d: (d.get("_title") or str(d.get("chnl_id"))).casefold())

    total_pages = max(1, (len(items) + CHANNELS_PER_PAGE - 1) // CHANNELS_PER_PAGE)
    page = max(0, min(page, total_pages - 1))
    start = page * CHANNELS_PER_PAGE
    page_items = items[start:start + CHANNELS_PER_PAGE]

    lines = [f"📌 <b>Dump-skip channels</b> — {len(items)} total\n"]
    for doc in page_items:
        cid = doc.get("chnl_id")
        if cid is None:
            continue
        title = doc.get("_title") or await _resolve_title(client, cid)
        owner_id = await get_channel_owner(cid)
        owner_text = (
            f'<a href="tg://user?id={owner_id}">{owner_id}</a>' if owner_id else "Unknown"
        )
        lines.append(
            f'📢 <a href="{_private_channel_link(cid)}">{title}</a>\n'
            f'🆔 <code>{cid}</code>  •  👤 Added by: {owner_text}'
        )
    text = "\n\n".join(lines)

    kb = []
    if total_pages > 1:
        nav_row = []
        if page > 0:
            nav_row.append(InlineKeyboardButton("⬅️", callback_data=f"dskip_pg_{page - 1}"))
        nav_row.append(InlineKeyboardButton(f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav_row.append(InlineKeyboardButton("➡️", callback_data=f"dskip_pg_{page + 1}"))
        kb.append(nav_row)
    kb.append([InlineKeyboardButton("❌", callback_data="close_msg")])

    if is_query:
        await target.message.edit_text(text, reply_markup=InlineKeyboardMarkup(kb), disable_web_page_preview=True)
    else:
        await target.reply_text(text, reply_markup=InlineKeyboardMarkup(kb), disable_web_page_preview=True)


async def render_dump_skip_list(client: Client, target, page: int = 0):
    """Public entry point -- Caption.py calls this after /dump_skip and
    /remove_dump toggle a channel, so the confirmation is followed by the
    live, paginated list instead of the old plain-text dump."""
    await _render_dump_skip_list(client, target, page=page)


@Client.on_message(filters.private & _ADMIN_FILTER & filters.command("dump_skip_list"))
async def dump_skip_list_cmd(client: Client, message):
    try:
        await _render_dump_skip_list(client, message, page=0)
    except Exception as e:
        logger.exception(f"[DUMP_SKIP_LIST] render failed: {e}")
        try:
            await message.reply_text(f"❌ Failed to load dump-skip list:\n<code>{e}</code>")
        except Exception:
            pass


@Client.on_callback_query(filters.regex(r"^dskip_pg_(\d+)$") & _ADMIN_FILTER)
async def dskip_page_nav(client: Client, query):
    await query.answer()
    page = int(query.matches[0].group(1))
    try:
        await _render_dump_skip_list(client, query, page=page)
    except Exception as e:
        logger.exception(f"[DUMP_SKIP_LIST] pagination failed page={page}: {e}")
        await query.answer(f"❌ Failed to load page: {e}", show_alert=True)
