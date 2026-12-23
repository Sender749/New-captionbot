import os

from pyrogram.types import InlineKeyboardButton, WebAppInfo


def panel_url():
    url = os.environ.get("WEBAPP_URL", "conservation-dorthea-navex185196-d47cab9e.koyeb.app/").strip().rstrip("/")
    if not url:
        return ""
    if "://" not in url:
        url = f"https://{url}"
    if not url.startswith("https://"):
        return ""
    return url if url.endswith("/app") else f"{url}/app"


def panel_rows(text="🖥 Open web panel"):
    url = panel_url()
    return [[InlineKeyboardButton(text, web_app=WebAppInfo(url=url))]] if url else []
