import hashlib
import re
from collections import Counter
from datetime import datetime, timezone

from body.smart_text import analyze, normalize_text

PLACEHOLDER_TITLES = {"unknown", "n/a", "na", "none", "untitled", "file", "video"}
WORD_RE = re.compile(r"[^\W_]+")
AUDIO_SPLIT_RE = re.compile(r"\s*(?:\+|&|,|/)\s*")

TITLE_RELATIONS = ("missing", "truncated", "prefix_junk", "related")
MIN_SHARE = 0.8
MAX_OPTIONS = 3

RULE_TITLE = "title_for_channel"
RULE_PREFIX = "strip_title_prefix"
RULE_AUDIO = "audio_for_channel"
RULE_SUBTITLE = "subtitle_for_channel"
SINGLE_VALUE_RULES = (RULE_TITLE, RULE_AUDIO, RULE_SUBTITLE)


def words(text):
    return [w.casefold() for w in WORD_RE.findall(text or "")]


def split_audio(value):
    return [p.strip() for p in AUDIO_SPLIT_RE.split(str(value or "")) if p.strip()]


def engine_fields(filename, caption):
    a = analyze(normalize_text(filename or ""), normalize_text(caption or ""), normalized=True)
    return {
        "title": str((a.get("title") or {}).get("value") or ""),
        "year": str((a.get("year") or {}).get("value") or ""),
        "audio": list((a.get("audio") or {}).get("langs") or []),
        "subtitle": str((a.get("subtitle") or {}).get("tag") or ""),
        "title_conf": str((a.get("title") or {}).get("conf") or ""),
    }


def truth_from_correction(kind, value):
    if kind == "fields":
        truth = {}
        for key in ("title", "year", "subtitle"):
            if value.get(key):
                truth[key] = str(value[key])
        if value.get("audio"):
            truth["audio"] = split_audio(value["audio"])
        return truth
    parsed = engine_fields(value, "")
    truth = {}
    if parsed["title"] and parsed["title_conf"] != "low":
        truth["title"] = parsed["title"]
    if parsed["year"]:
        truth["year"] = parsed["year"]
    if parsed["audio"]:
        truth["audio"] = parsed["audio"]
    if parsed["subtitle"]:
        truth["subtitle"] = parsed["subtitle"]
    return truth


def title_relation(engine_title, truth_title):
    e, t = words(engine_title), words(truth_title)
    if not t:
        return None
    if e == t:
        return "same"
    if not e or str(engine_title).strip().casefold() in PLACEHOLDER_TITLES:
        return "missing"
    if len(e) > len(t) and e[-len(t):] == t:
        return "prefix_junk"
    if len(e) < len(t) and t[: len(e)] == e:
        return "truncated"
    if set(e) & set(t):
        return "related"
    return "different"


def junk_prefix(engine_title, truth_title):
    tokens = WORD_RE.findall(engine_title or "")
    extra = len(words(engine_title)) - len(words(truth_title))
    return " ".join(tokens[:extra]) if extra > 0 else ""


def audio_relation(engine_langs, truth_langs):
    if not truth_langs:
        return None
    e = {x.casefold() for x in engine_langs}
    t = {x.casefold() for x in truth_langs}
    if e == t:
        return "same"
    return "missing" if not e else "different"


def subtitle_relation(engine_sub, truth_sub):
    if not truth_sub:
        return None
    if str(engine_sub).casefold() == str(truth_sub).casefold():
        return "same"
    return "missing" if not engine_sub else "different"


def build_lesson(doc):
    channel_id = doc.get("channel_id")
    if channel_id is None or not doc.get("sig"):
        return None
    kind = "fields" if doc.get("fields") else "name"
    value = doc.get("fields") if kind == "fields" else doc.get("smart_name")
    if not value:
        return None
    engine = engine_fields(doc.get("original_filename"), doc.get("original_caption"))
    truth = truth_from_correction(kind, value)
    relations = {}
    if truth.get("title"):
        relations["title"] = title_relation(engine["title"], truth["title"])
    if truth.get("audio"):
        relations["audio"] = audio_relation(engine["audio"], truth["audio"])
    if truth.get("subtitle"):
        relations["subtitle"] = subtitle_relation(engine["subtitle"], truth["subtitle"])
    junk = ""
    if relations.get("title") == "prefix_junk":
        junk = junk_prefix(engine["title"], truth["title"])
    return {
        "sig": doc["sig"],
        "channel_id": channel_id,
        "relations": relations,
        "truth": truth,
        "engine": {k: engine[k] for k in ("title", "year", "audio", "subtitle")},
        "junk": junk,
        "via": doc.get("via") or "",
        "ts": datetime.now(timezone.utc),
    }


def rule_id(channel_id, rule_type, value):
    raw = "%s|%s|%s" % (channel_id, rule_type, str(value).casefold())
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def conflict_id(channel_id, rule_type):
    return hashlib.sha1(("%s|%s|conflict" % (channel_id, rule_type)).encode("utf-8")).hexdigest()[:12]


def _count(values):
    counts, raw = Counter(), {}
    for v in values:
        key = str(v).casefold()
        counts[key] += 1
        raw.setdefault(key, Counter())[str(v)] += 1
    return [(raw[k].most_common(1)[0][0], n) for k, n in counts.most_common()]


def _vote(values, rule_type, min_support, rules, conflicts):
    ranked = _count(values)
    if not ranked:
        return
    total = sum(n for _, n in ranked)
    top_value, top_n = ranked[0]
    if top_n >= min_support and top_n / total >= MIN_SHARE:
        rules.append({"type": rule_type, "value": top_value, "support": top_n})
        return
    strong = [(v, n) for v, n in ranked if n >= min_support]
    if len(strong) >= 2 or (strong and top_n / total < MIN_SHARE):
        options = [{"value": v, "support": n} for v, n in ranked[:MAX_OPTIONS]]
        conflicts.append({"type": rule_type, "options": options})


def aggregate(lessons, min_support=2):
    rules, conflicts = [], []
    titles, audios, subs, junk = [], [], [], []
    for ls in lessons:
        rel, truth = ls.get("relations") or {}, ls.get("truth") or {}
        if rel.get("title") in TITLE_RELATIONS and truth.get("title"):
            titles.append(truth["title"])
        if rel.get("title") == "prefix_junk" and ls.get("junk"):
            junk.append(ls["junk"])
        if rel.get("audio") == "missing" and truth.get("audio"):
            audios.append(" + ".join(truth["audio"]))
        if rel.get("subtitle") == "missing" and truth.get("subtitle"):
            subs.append(truth["subtitle"])
    _vote(titles, RULE_TITLE, min_support, rules, conflicts)
    _vote(audios, RULE_AUDIO, min_support, rules, conflicts)
    _vote(subs, RULE_SUBTITLE, min_support, rules, conflicts)
    for value, n in _count(junk):
        if n >= min_support:
            rules.append({"type": RULE_PREFIX, "value": value, "support": n})
    return rules, conflicts


def describe_rule(rule_type, value):
    if rule_type == RULE_TITLE:
        return "Title missing or unclear → use the title “%s”" % value
    if rule_type == RULE_PREFIX:
        return "Remove “%s” from the start of titles" % value
    if rule_type == RULE_AUDIO:
        return "No audio found → use the audio “%s”" % value
    if rule_type == RULE_SUBTITLE:
        return "No subtitle found → use “%s”" % value
    return "%s: %s" % (rule_type, value)
