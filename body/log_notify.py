import asyncio
import logging

from pyrogram.enums import ParseMode
from pyrogram.errors import ChannelInvalid, FloodWait, PeerIdInvalid

from info import LOG_CH

logger = logging.getLogger("captionbot.log_notify")


def _chat_id():
    raw = str(LOG_CH or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return raw


async def send_log(client, text):
    chat_id = _chat_id()
    if chat_id is None:
        return False
    for attempt in range(3):
        try:
            await client.send_message(chat_id, text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
            return True
        except FloodWait as e:
            await asyncio.sleep(min(e.value, 30))
        except (PeerIdInvalid, ChannelInvalid, KeyError, ValueError) as e:
            if attempt == 0:
                try:
                    await client.get_chat(chat_id)
                except Exception:
                    pass
                continue
            logger.warning("log channel %s is not reachable (%s): add the bot as admin there", chat_id, e)
            return False
        except Exception as e:
            logger.warning("log channel message failed: %s", e)
            return False
    return False


async def on_bot_start(client):
    chat_id = _chat_id()
    if chat_id is None:
        logger.warning("log_notify: LOG_CH is empty, new user / new channel notices are off")
        return
    try:
        chat = await client.get_chat(chat_id)
        logger.info("log_notify: log channel ready (%s)", getattr(chat, "title", chat_id))
    except Exception as e:
        logger.warning("log_notify: cannot open log channel %s (%s). Add the bot there as admin.", chat_id, e)
