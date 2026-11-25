import asyncio
import logging
from collections import defaultdict
from datetime import datetime, timezone

import info
from body.database import db
from body.learner_features import (
    PLACEHOLDER_TITLES, RULE_AUDIO, RULE_PREFIX, RULE_SUBTITLE, RULE_TITLE, SINGLE_VALUE_RULES,
    aggregate, build_lesson, conflict_id, rule_id, split_audio, title_relation, words, _count,
)

logger = logging.getLogger("captionbot.learner")

LEARN_MIN_SUPPORT = int(getattr(info, "LEARN_MIN_SUPPORT", 2) or 2)

lessons_col = db.learner_lessons
rules_col = db.learner_rules

LOAD_LIMIT = 50000
LOAD_TIMEOUT_S = 25
BACKFILL_LIMIT = 20000
UNCARDED_LIMIT = 20

_LESSONS = defaultdict(dict)
_ACTIVE = defaultdict(list)
_KNOWN_SIGS = set()


def _now():
    return datetime.now(timezone.utc)


def _light(lesson):
    return {k: lesson.get(k) for k in ("sig", "channel_id", "relations", "truth", "junk")}


def _remember(lesson):
    _LESSONS[lesson["channel_id"]][lesson["sig"]] = _light(lesson)
    _KNOWN_SIGS.add(lesson["sig"])


def lesson_count():
    return sum(len(v) for v in _LESSONS.values())


def channels_with_lessons():
    return [c for c, v in _LESSONS.items() if v]


async def add_lesson(lesson):
    if not lesson:
        return False
    try:
        await lessons_col.update_one({"sig": lesson["sig"]}, {"$set": lesson}, upsert=True)
    except Exception as e:
        logger.warning("add_lesson failed: %s", e)
        return False
    _remember(lesson)
    return True


async def _refresh_active():
    fresh = defaultdict(list)
    cursor = rules_col.find({"kind": "rule", "state": "active"}).limit(5000)
    async for doc in cursor:
        fresh[doc["channel_id"]].append(doc)
    _ACTIVE.clear()
    _ACTIVE.update(fresh)


async def load():
    try:
        await lessons_col.create_index("sig", unique=True, name="uniq_sig")
        await rules_col.create_index([("channel_id", 1), ("state", 1)], name="channel_state")
    except Exception as e:
        logger.warning("learner: index setup failed: %s", e)
    cursor = lessons_col.find({}, {"sig": 1, "channel_id": 1, "relations": 1, "truth": 1, "junk": 1}).limit(LOAD_LIMIT)
    async for doc in cursor:
        if doc.get("sig") and doc.get("channel_id") is not None:
            _remember(doc)
    await _refresh_active()
    logger.info("learner: %d lesson(s), %d channel(s) with active rules", lesson_count(), len(_ACTIVE))


async def backfill():
    created = 0
    from body.corrections_store import corrections_col
    cursor = corrections_col.find({}).limit(BACKFILL_LIMIT)
    async for doc in cursor:
        if doc.get("sig") in _KNOWN_SIGS:
            continue
        lesson = build_lesson(doc)
        if lesson and await add_lesson(lesson):
            created += 1
    return created


async def evaluate(channel_id):
    lessons = list(_LESSONS.get(channel_id, {}).values())
    rules, conflicts = aggregate(lessons, LEARN_MIN_SUPPORT)
    new_rules, new_conflicts = [], []
    for r in rules:
        rid = rule_id(channel_id, r["type"], r["value"])
        try:
            existing = await rules_col.find_one({"_id": rid})
            if existing:
                if existing.get("state") == "proposed":
                    await rules_col.update_one({"_id": rid}, {"$set": {"support": r["support"]}})
                continue
            doc = {"_id": rid, "kind": "rule", "channel_id": channel_id, "type": r["type"], "value": r["value"],
                   "support": r["support"], "state": "proposed", "carded": False, "ts": _now()}
            await rules_col.update_one({"_id": rid}, {"$setOnInsert": doc}, upsert=True)
            new_rules.append(doc)
        except Exception as e:
            logger.warning("evaluate rule failed: %s", e)
    for c in conflicts:
        cid = conflict_id(channel_id, c["type"])
        try:
            existing = await rules_col.find_one({"_id": cid})
            if existing:
                if existing.get("state") == "open":
                    await rules_col.update_one({"_id": cid}, {"$set": {"options": c["options"]}})
                continue
            doc = {"_id": cid, "kind": "conflict", "channel_id": channel_id, "type": c["type"],
                   "options": c["options"], "state": "open", "carded": False, "ts": _now()}
            await rules_col.update_one({"_id": cid}, {"$setOnInsert": doc}, upsert=True)
            new_conflicts.append(doc)
        except Exception as e:
            logger.warning("evaluate conflict failed: %s", e)
    return new_rules, new_conflicts


async def get(item_id):
    try:
        return await rules_col.find_one({"_id": item_id})
    except Exception:
        return None


async def activate(rule_doc, by=""):
    if rule_doc.get("type") in SINGLE_VALUE_RULES:
        cursor = rules_col.find({"kind": "rule", "state": "active", "channel_id": rule_doc["channel_id"],
                                 "type": rule_doc["type"]}).limit(50)
        async for other in cursor:
            if other["_id"] != rule_doc["_id"]:
                await rules_col.update_one({"_id": other["_id"]}, {"$set": {"state": "replaced"}})
    await rules_col.update_one({"_id": rule_doc["_id"]}, {"$set": {"state": "active", "by": by, "activated_at": _now()}})
    await _refresh_active()


async def set_state(item_id, state, by=""):
    await rules_col.update_one({"_id": item_id}, {"$set": {"state": state, "by": by}})
    await _refresh_active()


async def pick_conflict(conflict_doc, index, by=""):
    options = conflict_doc.get("options") or []
    if not 0 <= index < len(options):
        return None
    choice = options[index]
    rid = rule_id(conflict_doc["channel_id"], conflict_doc["type"], choice["value"])
    doc = {"_id": rid, "kind": "rule", "channel_id": conflict_doc["channel_id"], "type": conflict_doc["type"],
           "value": choice["value"], "support": choice["support"], "state": "proposed", "carded": True, "ts": _now()}
    await rules_col.update_one({"_id": rid}, {"$setOnInsert": doc}, upsert=True)
    rule = await rules_col.find_one({"_id": rid})
    await activate(rule, by)
    await rules_col.update_one({"_id": conflict_doc["_id"]}, {"$set": {"state": "resolved", "by": by}})
    return rule


async def uncarded():
    try:
        return await rules_col.find({"carded": False, "state": {"$in": ["proposed", "open"]}}).limit(UNCARDED_LIMIT).to_list(UNCARDED_LIMIT)
    except Exception:
        return []


async def mark_carded(item_id, chat_id=None, message_id=None):
    await rules_col.update_one({"_id": item_id}, {"$set": {"carded": True, "card_chat": chat_id, "card_id": message_id}})


async def overview(limit=8):
    out = {"lessons": lesson_count(), "channels": len(channels_with_lessons())}
    for state in ("active", "proposed"):
        docs = await rules_col.find({"kind": "rule", "state": state}).limit(limit + 1).to_list(limit + 1)
        out[state] = docs[:limit]
        out[state + "_more"] = max(0, len(docs) - limit)
    docs = await rules_col.find({"kind": "conflict", "state": "open"}).limit(limit + 1).to_list(limit + 1)
    out["conflicts"] = docs[:limit]
    return out


def _title_missing(title):
    return not title or str(title).strip().casefold() in PLACEHOLDER_TITLES


def apply_learned(info, channel_id):
    rules = _ACTIVE.get(channel_id)
    if not rules:
        return []
    meta = info.get("_meta") or {}
    applied = []
    for r in rules:
        kind, value = r.get("type"), r.get("value")
        if kind == RULE_PREFIX:
            tokens, drop = str(info.get("title") or "").split(), str(value).split()
            if len(tokens) > len(drop) and words(" ".join(tokens[: len(drop)])) == words(value):
                info["title"] = " ".join(tokens[len(drop):])
                meta["title"] = {"value": info["title"], "conf": "medium", "source": "learned"}
                applied.append(r["_id"])
        elif kind == RULE_TITLE:
            title = info.get("title")
            if _title_missing(title) or title_relation(title, value) in ("prefix_junk", "truncated", "related"):
                if str(title or "").casefold() != str(value).casefold():
                    info["title"] = value
                    meta["title"] = {"value": value, "conf": "medium", "source": "learned"}
                    applied.append(r["_id"])
        elif kind == RULE_AUDIO:
            if not info.get("audio_langs"):
                langs = split_audio(value)
                info["audio_langs"] = langs
                info["audio"] = " + ".join(langs)
                applied.append(r["_id"])
        elif kind == RULE_SUBTITLE:
            if not info.get("subtitle"):
                info["subtitle"] = value
                applied.append(r["_id"])
    if applied:
        if info.get("title") and not _title_missing(info["title"]):
            meta["flags"] = [f for f in (meta.get("flags") or []) if f != "low_confidence"]
        info["_meta"] = meta
    return applied


def suggest(channel_id, meta):
    meta = meta or {}
    flags = set(meta.get("flags") or [])
    title = str((meta.get("title") or {}).get("value") or "")
    audio = (meta.get("audio") or {}).get("langs") or []
    lessons = list(_LESSONS.get(channel_id, {}).values())
    if not lessons:
        return None
    if ("low_confidence" in flags or _title_missing(title)):
        values = [l["truth"]["title"] for l in lessons
                  if (l.get("relations") or {}).get("title") in ("missing", "truncated", "prefix_junk", "related")
                  and (l.get("truth") or {}).get("title")]
        ranked = _count(values)
        if ranked and title_relation(title, ranked[0][0]) not in ("same", "different"):
            return {"fields": {"title": ranked[0][0]}, "support": ranked[0][1], "total": len(values)}
    if not audio:
        values = [" + ".join(l["truth"]["audio"]) for l in lessons
                  if (l.get("relations") or {}).get("audio") == "missing" and (l.get("truth") or {}).get("audio")]
        ranked = _count(values)
        if ranked:
            return {"fields": {"audio": ranked[0][0]}, "support": ranked[0][1], "total": len(values)}
    return None


async def on_bot_start(client):
    try:
        await asyncio.wait_for(load(), LOAD_TIMEOUT_S)
    except Exception as e:
        logger.warning("learner: load failed: %s", e)
