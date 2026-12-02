import logging
import os
from datetime import datetime, timezone

from pymongo.errors import DuplicateKeyError

from body.database import db

logger = logging.getLogger("captionbot.dump_dedupe")

DEDUPE_DAYS = int(os.getenv("DUMP_DEDUPE_DAYS", "365") or 365)

dump_seen = db.dump_seen


async def claim_dump(dest, file_unique_id, src_chat_id=None, src_msg_id=None):
    if not file_unique_id:
        return True
    try:
        await dump_seen.insert_one({
            "dest": dest,
            "fuid": file_unique_id,
            "src": src_chat_id,
            "msg": src_msg_id,
            "ts": datetime.now(timezone.utc),
        })
        return True
    except DuplicateKeyError:
        return False
    except Exception as e:
        logger.warning("dump dedupe claim failed (copying anyway): %s", e)
        return True


async def release_dump(dest, file_unique_id):
    if not file_unique_id:
        return
    try:
        await dump_seen.delete_one({"dest": dest, "fuid": file_unique_id})
    except Exception as e:
        logger.warning("dump dedupe release failed: %s", e)


async def on_bot_start(client):
    try:
        await dump_seen.create_index([("dest", 1), ("fuid", 1)], unique=True, name="uniq_dump_seen")
    except Exception as e:
        logger.warning("dump_dedupe: unique index setup failed: %s", e)
    if DEDUPE_DAYS > 0:
        try:
            await dump_seen.create_index("ts", expireAfterSeconds=DEDUPE_DAYS * 86400, name="ttl_dump_seen")
        except Exception as e:
            logger.warning("dump_dedupe: ttl index setup failed: %s", e)
