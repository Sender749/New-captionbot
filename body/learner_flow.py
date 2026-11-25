import asyncio
import html
import logging
import re

from pyrogram import Client, filters
from pyrogram.errors import FloodWait
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from info import ADMIN, REVIEW_CH
from body import learner_store as store
from body.corrections_store import add_listener
from body.learner_features import build_lesson, describe_rule

logger = logging.getLogger("captionbot.learner")

CB_RE = r"^lr_(ok|no|off|pick):([0-9a-f]{12})(?::(\d))?$"
CARD_GAP_S = 3.0
LIST_GAP_S = 0.4
STARTUP_DELAY_S = 5
LABEL_LIMIT = 28

_client = None
_lock = asyncio.Lock()


def _clip(value, n):
    value = str(value or "")
    return value if len(value) <= n else value[: n - 1] + "…"


def rule_text(doc):
    return (
        "🤖 <b>The AI learned a pattern</b>\n"
        "Channel: <code>%s</code>\n"
        "Rule: %s\n"
        "Based on <b>%s</b> correction(s)."
    ) % (doc["channel_id"], html.escape(describe_rule(doc["type"], doc["value"])), doc.get("support", 0))


def conflict_text(doc):
    lines = [
        "🤖 <b>I am not sure — please choose</b>",
        "Channel: <code>%s</code>" % doc["channel_id"],
        "Your corrections disagree about: <b>%s</b>" % html.escape(describe_rule(doc["type"], "…").split("→")[0].strip()),
    ]
    for i, o in enumerate(doc.get("options") or [], 1):
        lines.append("%d. “%s” (%s×)" % (i, html.escape(str(o["value"])), o["support"]))
    return "\n".join(lines)


def rule_buttons(doc):
    rid = doc["_id"]
    if doc.get("state") == "active":
        return InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Switch off", callback_data="lr_off:%s" % rid)]])
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Apply", callback_data="lr_ok:%s" % rid),
        InlineKeyboardButton("❌ Reject", callback_data="lr_no:%s" % rid),
    ]])


def conflict_buttons(doc):
    rows = [[InlineKeyboardButton("%d. %s" % (i, _clip(o["value"], LABEL_LIMIT)), callback_data="lr_pick:%s:%d" % (doc["_id"], i - 1))]
            for i, o in enumerate(doc.get("options") or [], 1)]
    rows.append([InlineKeyboardButton("❌ None of these", callback_data="lr_no:%s" % doc["_id"])])
    return InlineKeyboardMarkup(rows)


def card_for(doc):
    if doc.get("kind") == "conflict":
        return conflict_text(doc), conflict_buttons(doc)
    return rule_text(doc), rule_buttons(doc)


async def _send(client, chat_id, text, markup):
    for _ in range(3):
        try:
            return await client.send_message(chat_id, text, reply_markup=markup, disable_web_page_preview=True)
        except FloodWait as e:
            await asyncio.sleep(e.value + 1)
    return None


async def post_pending(client):
    if not REVIEW_CH or client is None:
        return 0
    sent = 0
    async with _lock:
        for doc in await store.uncarded():
            text, markup = card_for(doc)
            try:
                msg = await _send(client, REVIEW_CH, text, markup)
            except Exception as e:
                logger.warning("learner card failed: %s", e)
                break
            if msg is None:
                break
            await store.mark_carded(doc["_id"], msg.chat.id, msg.id)
            sent += 1
            await asyncio.sleep(CARD_GAP_S)
    return sent


async def on_correction(doc):
    lesson = build_lesson(doc)
    if not lesson or not await store.add_lesson(lesson):
        return
    new_rules, new_conflicts = await store.evaluate(lesson["channel_id"])
    if new_rules or new_conflicts:
        await post_pending(_client)


async def _startup(client):
    await asyncio.sleep(STARTUP_DELAY_S)
    try:
        created = await store.backfill()
        for channel_id in store.channels_with_lessons():
            await store.evaluate(channel_id)
        sent = await post_pending(client)
        logger.info("learner: backfilled %d lesson(s), posted %d card(s)", created, sent)
    except Exception as e:
        logger.warning("learner startup failed: %s", e)


def on_bot_start(client):
    global _client
    _client = client
    add_listener(on_correction)
    asyncio.create_task(_startup(client), name="learner_startup")


async def _finish(query, footer):
    try:
        body = query.message.text.html if query.message and query.message.text else ""
        await query.message.edit_text(_clip(body + "\n\n" + footer, 3900), disable_web_page_preview=True)
    except Exception as e:
        logger.debug("learner card edit failed: %s", e)


@Client.on_callback_query(filters.regex(CB_RE) & ~filters.user(ADMIN))
async def learner_denied_cb(client, query):
    await query.answer("Admins only.", show_alert=True)


@Client.on_callback_query(filters.regex(CB_RE) & filters.user(ADMIN))
async def learner_button_cb(client, query):
    m = re.match(CB_RE, query.data)
    action, item_id, idx = m.group(1), m.group(2), m.group(3)
    uid = query.from_user.id
    who = html.escape(query.from_user.first_name or str(uid))
    doc = await store.get(item_id)
    if not doc:
        await query.answer("This item no longer exists.", show_alert=True)
        return
    if doc.get("kind") == "conflict":
        if doc.get("state") != "open":
            await query.answer("Already handled.", show_alert=True)
            return
        if action == "pick" and idx is not None:
            rule = await store.pick_conflict(doc, int(idx), by=str(uid))
            if rule is None:
                await query.answer("That option is gone.", show_alert=True)
                return
            await query.answer("Rule applied.")
            await _finish(query, "✅ %s chose “%s”. Rule applied." % (who, html.escape(str(rule["value"]))))
        else:
            await store.set_state(item_id, "dismissed", by=str(uid))
            await query.answer("Dismissed.")
            await _finish(query, "❌ Dismissed by %s." % who)
        return
    state = doc.get("state")
    if action == "ok" and state == "proposed":
        await store.activate(doc, by=str(uid))
        await query.answer("Rule applied.")
        await _finish(query, "✅ Applied by %s. From now on the bot uses this rule." % who)
    elif action == "no" and state == "proposed":
        await store.set_state(item_id, "rejected", by=str(uid))
        await query.answer("Rejected.")
        await _finish(query, "❌ Rejected by %s." % who)
    elif action == "off" and state == "active":
        await store.set_state(item_id, "disabled", by=str(uid))
        await query.answer("Switched off.")
        await _finish(query, "🛑 Switched off by %s." % who)
    else:
        await query.answer("Already handled.", show_alert=True)


@Client.on_message(filters.private & filters.user(ADMIN) & filters.command("learned"))
async def learned_cmd(client, message):
    ov = await store.overview()
    head = (
        "🧠 <b>What the AI learned</b>\n"
        "Lessons from your corrections: <b>%d</b> in <b>%d</b> channel(s)\n"
        "Active rules: <b>%d</b>%s · Waiting for approval: <b>%d</b>%s · Open questions: <b>%d</b>"
    ) % (
        ov["lessons"], ov["channels"],
        len(ov["active"]), " (+%d more)" % ov["active_more"] if ov["active_more"] else "",
        len(ov["proposed"]), " (+%d more)" % ov["proposed_more"] if ov["proposed_more"] else "",
        len(ov["conflicts"]),
    )
    await message.reply_text(head)
    for doc in ov["active"] + ov["proposed"] + ov["conflicts"]:
        text, markup = card_for(doc)
        await message.reply_text(text, reply_markup=markup, disable_web_page_preview=True)
        await asyncio.sleep(LIST_GAP_S)
