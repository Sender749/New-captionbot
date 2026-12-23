import logging
import os

import aiohttp
from pyrogram.types import InlineKeyboardButton, WebAppInfo

from info import BOT_TOKEN

logger = logging.getLogger("captionbot.webapp")


def panel_url():
    url = os.environ.get("WEBAPP_URL", "conservation-dorthea-navex185196-d47cab9e.koyeb.app/").strip().rstrip("/")
    if not url:
        return ""
    if "://" not in url:
        url = f"https://{url}"
    if not url.startswith("https://"):
        return ""
    return url if url.endswith("/app") else f"{url}/app"


def panel_rows(text="⚙️ Setting Panel"):
    url = panel_url()
    return [[InlineKeyboardButton(text, web_app=WebAppInfo(url=url))]] if url else []


def _button_json(button):
    data = {"text": button.text}
    if button.web_app:
        data["web_app"] = {"url": button.web_app.url}
        data["style"] = "primary"
    elif button.url:
        data["url"] = button.url
    else:
        data["callback_data"] = button.callback_data
    return data


async def color_panel_button(message, rows):
    if not panel_url() or not message:
        return
    payload = {
        "chat_id": message.chat.id,
        "message_id": message.id,
        "reply_markup": {"inline_keyboard": [[_button_json(b) for b in row] for row in rows]},
    }
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            url = f"https://api.telegram.org/bot{BOT_TOKEN}/editMessageReplyMarkup"
            async with session.post(url, json=payload) as response:
                if response.status != 200:
                    logger.warning(f"[WEBAPP] button colour failed: {await response.text()}")
    except Exception as e:
        logger.warning(f"[WEBAPP] button colour failed: {type(e).__name__}")
