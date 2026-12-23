import os

from pyrogram.types import InlineKeyboardButton, WebAppInfo


def panel_url():
    url = os.environ.get("WEBAPP_URL", "").strip().rstrip("/")
    if not url.startswith("https://"):
        return ""
    return url if url.endswith("/app") else f"{url}/app"


def panel_rows(text="🖥 Open web panel"):
    url = panel_url()
    return [[InlineKeyboardButton(text, web_app=WebAppInfo(url=url))]] if url else []
