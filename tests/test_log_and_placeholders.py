import asyncio
import importlib
import unittest
from types import SimpleNamespace

from pyrogram.errors import PeerIdInvalid

Cap = importlib.import_module("body.Caption")
LN = importlib.import_module("body.log_notify")
ST = importlib.import_module("body.smart_text")


class FakeLogClient:
    def __init__(self, fail_first=False):
        self.sent = []
        self.fail_first = fail_first
        self.chats = 0

    async def send_message(self, chat_id, text, **kw):
        if self.fail_first and not self.sent and not self.chats:
            raise PeerIdInvalid()
        self.sent.append((chat_id, text))

    async def get_chat(self, chat_id):
        self.chats += 1
        return SimpleNamespace(title="log")


class SendLog(unittest.TestCase):
    def test_numeric_string_channel_is_converted(self):
        LN.LOG_CH = "-1002904285991"
        client = FakeLogClient()
        self.assertTrue(asyncio.run(LN.send_log(client, "hi")))
        self.assertEqual(client.sent[0][0], -1002904285991)

    def test_unknown_peer_is_resolved_then_retried(self):
        LN.LOG_CH = "-1002904285991"
        client = FakeLogClient(fail_first=True)
        self.assertTrue(asyncio.run(LN.send_log(client, "hi")))
        self.assertEqual(client.chats, 1)

    def test_empty_log_channel_is_off(self):
        LN.LOG_CH = ""
        self.assertFalse(asyncio.run(LN.send_log(FakeLogClient(), "hi")))


def member(status, is_self=True):
    return SimpleNamespace(status=status, user=SimpleNamespace(is_self=is_self))


class NewChannelLog(unittest.TestCase):
    def run_update(self, old, new, owner, known=False):
        logs, dms = [], []

        async def fake_send_log(client, text):
            logs.append(text)
            return True

        class Users:
            async def find_one(self, q):
                return {"_id": q["_id"]} if known else None

        class Client:
            async def send_message(self, *a, **k):
                dms.append(a)
                raise RuntimeError("user never started the bot")

        async def noop(*a, **k):
            return None

        async def no_caption(chat_id):
            return "x"

        patched = {"send_log": fake_send_log, "users": Users(), "add_user_channel": noop,
                   "set_channel_title_cache": noop, "get_channel_caption": no_caption}
        saved = {k: getattr(Cap, k) for k in patched}
        for k, v in patched.items():
            setattr(Cap, k, v)
        try:
            update = SimpleNamespace(
                new_chat_member=member(new), old_chat_member=member(old) if old else None,
                chat=SimpleNamespace(id=-1001, title="My <Chan>", username=None), from_user=owner)
            asyncio.run(Cap.when_added_as_admin(Client(), update))
        finally:
            for k, v in saved.items():
                setattr(Cap, k, v)
        return logs

    def test_new_channel_and_new_user_logged_even_if_dm_fails(self):
        owner = SimpleNamespace(id=7, first_name="Ravi")
        logs = self.run_update("member", "administrator", owner)
        self.assertEqual(len(logs), 2)
        self.assertIn("New User", logs[0])
        self.assertIn("Bot Added to Channel", logs[1])
        self.assertIn("My &lt;Chan&gt;", logs[1])

    def test_known_user_only_channel_logged(self):
        owner = SimpleNamespace(id=7, first_name="Ravi")
        logs = self.run_update("member", "administrator", owner, known=True)
        self.assertEqual(len(logs), 1)

    def test_permission_change_is_not_a_new_channel(self):
        owner = SimpleNamespace(id=7, first_name="Ravi")
        self.assertEqual(self.run_update("administrator", "administrator", owner, known=True), [])

    def test_unknown_owner_still_logged(self):
        logs = self.run_update("member", "administrator", None)
        self.assertEqual(len(logs), 1)
        self.assertIn("Unknown", logs[0])


TEMPLATE = "{smart_file_name}¶{title}§{year}§{season}§{episode}§{audio}§{language}§{quality}§{resolution}§{source}"


def render(fn, cap="", template=TEMPLATE, correction=None):
    job = {"original_file_name": fn, "file_name": fn, "default_caption_plain": cap, "cap_template": template}
    if correction:
        sig = Cap.make_sig(fn, cap)
        from body import corrections_store as CS
        CS._OVERRIDES[sig] = correction
    try:
        out, _ = Cap.render_caption_for_job(job)
    finally:
        if correction:
            CS._OVERRIDES.pop(sig, None)
    return out


class PlaceholdersShareTheSmartNameBackend(unittest.TestCase):
    def parts(self, out):
        smart, rest = out.split("¶", 1)
        keys = ("title", "year", "season", "episode", "audio", "language", "quality", "resolution", "source")
        return smart, dict(zip(keys, rest.split("§")))

    def test_every_placeholder_value_is_inside_the_smart_name(self):
        for fn, cap in (
            ("Dark.S01E09.480p.DS4K.WEB-DL.Hindi.Studio.Dub-English.ESub.mkv", ""),
            ("Malena (2000) 480p HINDI FAN DUB Bluray.mkv", ""),
            ("Movie.2023.1080p.AMZN.WEB-DL.Hindi.DDP5.1.English.mkv", ""),
            ("Rusty.Blade.2022.480p.WEB-DL.HIN-CHI.x264.ESub.mkv", "Audio: Hindi"),
        ):
            smart, p = self.parts(render(fn, cap))
            for key in ("title", "season", "episode", "audio", "quality", "resolution", "source"):
                if p[key]:
                    self.assertIn(p[key], smart, (fn, key, p[key], smart))

    def test_audio_placeholder_matches_smart_audio_label(self):
        smart, p = self.parts(render("Malena (2000) 480p HINDI FAN DUB Bluray.mkv"))
        self.assertIn("{Fan Dub}", p["audio"])
        self.assertIn("(%s)" % p["audio"], smart)

    def test_smart_name_correction_feeds_the_other_placeholders(self):
        fn = "(@FlyTon_Anime) (S01E04) [Hindi] 720p.mp4"
        out = render(fn, "", correction={"smart_name": "Firefly Wedding S01 E04 (Hindi) Web Series 720p.mp4"})
        smart, p = self.parts(out)
        self.assertEqual(smart, "Firefly Wedding S01 E04 (Hindi) Web Series 720p.mp4")
        self.assertEqual((p["title"], p["season"], p["episode"]), ("Firefly Wedding", "S01", "E04"))
        self.assertEqual(p["language"], "Hindi")


class EngineFixesFromAdminReports(unittest.TestCase):
    def langs(self, fn, cap=""):
        return Cap.parse_file_info(fn, cap)["audio_langs"]

    def test_label_language_plus_extra_filename_languages(self):
        cap = "🎬 X\n🔊 Language ➥ #Hindi 🤟"
        self.assertEqual(self.langs("Rusty.Blade.2022.480p.WEB-DL.HIN-CHI.x264.mkv", cap), ["Hindi", "Chinese"])
        self.assertEqual(self.langs("Mayookha 2026 1080p WEBRip TEL-HIN DDP5.mkv", cap), ["Hindi", "Telugu"])
        self.assertEqual(self.langs("The Raid (2026) HQ HDRip - x264 - [Tam + Tel + Hin] - AAC.mkv", cap),
                         ["Hindi", "Tamil", "Telugu"])

    def test_studio_dub_then_english(self):
        self.assertEqual(self.langs("Dark.S01E09.480p.DS4K.WEB-DL.Hindi.Studio.Dub-English.ESub.mkv"), ["Hindi", "English"])
        self.assertEqual(self.langs("Dark.S01E10.720p.WEB-DL.Hindi.Studio.Dub-English.mkv", "Audio: Hindi, English"),
                         ["Hindi", "English"])

    def test_caption_only_extra_language(self):
        self.assertEqual(self.langs("State of Ramadhani 2026 720p HEVC W.mkv",
                                    "State of Ramadhani 2026 720p WEB-DL DS4K Gujarati x265.mkv\n🔊 Hindi"),
                         ["Hindi", "Gujarati"])

    def test_subtitle_language_list_is_not_audio(self):
        cap = ("Spare Me, Great Lord - S01 1080p WEB-DL Chinese/Mandarin AAC\n"
               "🔊Chinese (Mandarin)\n\n✍English; Arabic; Indonesian; Japanese; Korean; Malay; Thai; Vietnamese")
        self.assertEqual(self.langs("Spare.Me,Great.Lord.S01.1080p.AVC.mkv", cap), ["Chinese", "Mandarin"])

    def test_numeric_titles(self):
        for fn, title in (("12.12.12.2012.1080p.WEBRip.x264.mp4", "12 12 12"), ("300.2006.1080p.BluRay.x264.mp4", "300"),
                          ("1917.2019.1080p.BluRay.x264.mp4", "1917"), ("2012.2009.1080p.BluRay.mp4", "2012")):
            self.assertEqual(Cap.parse_file_info(fn, "")["title"], title)

    def test_comma_title_is_not_a_domain(self):
        self.assertEqual(Cap.parse_file_info("Spare.Me,Great.Lord.S01.1080p.AVC.mkv", "")["title"], "Spare Me, Great Lord")

    def test_title_label_prefix_removed(self):
        i = Cap.parse_file_info("Title_🎬:_Red_2010_Quality_💿:_720p_BluRay_Audio_🔊:_#Hindi_#English", "")
        self.assertEqual(i["title"], "Red")


if __name__ == "__main__":
    unittest.main(verbosity=2)
