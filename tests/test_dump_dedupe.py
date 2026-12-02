import asyncio
import importlib
import unittest
from types import SimpleNamespace

from pymongo.errors import DuplicateKeyError

Cap = importlib.import_module("body.Caption")
DD = importlib.import_module("body.dump_dedupe")


class FakeSeen:
    def __init__(self):
        self.keys = set()

    async def insert_one(self, doc):
        key = (doc["dest"], doc["fuid"])
        if key in self.keys:
            raise DuplicateKeyError("dup")
        self.keys.add(key)

    async def delete_one(self, flt):
        self.keys.discard((flt["dest"], flt["fuid"]))


class FakeClient:
    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail

    async def copy_message(self, **kw):
        self.calls.append(kw)
        if self.fail:
            raise self.fail
        return SimpleNamespace(id=900 + len(self.calls))


class Patch:
    def __init__(self, **attrs):
        self.attrs = attrs

    def __enter__(self):
        self.saved = {k: getattr(Cap, k) for k in self.attrs}
        for k, v in self.attrs.items():
            setattr(Cap, k, v)

    def __exit__(self, *a):
        for k, v in self.saved.items():
            setattr(Cap, k, v)


def job(**kw):
    base = {"_id": "j1", "chat_id": -100, "message_id": 5, "file_unique_id": "UQ1", "file_name": "Movie 2023",
            "original_file_name": "Movie.2023.1080p.WEB-DL.Hindi.mkv", "default_caption_plain": "",
            "default_caption_html": "", "cap_template": "", "dump_only": True}
    base.update(kw)
    return base


class DedupeStore(unittest.TestCase):
    def test_claim_release(self):
        async def main():
            DD.dump_seen = FakeSeen()
            self.assertTrue(await DD.claim_dump(-1, "A"))
            self.assertFalse(await DD.claim_dump(-1, "A"))
            self.assertTrue(await DD.claim_dump(-2, "A"))
            await DD.release_dump(-1, "A")
            self.assertTrue(await DD.claim_dump(-1, "A"))
            self.assertTrue(await DD.claim_dump(-1, None))
            self.assertTrue(await DD.claim_dump(-1, None))
        asyncio.run(main())


class DumpOnce(unittest.TestCase):
    def setUp(self):
        self.seen = FakeSeen()
        DD.dump_seen = self.seen
        self.origins, self.dumps = [], []

        async def save_origin(dest, mid, ch, msg):
            self.origins.append((dest, mid, ch, msg))

        self.patch = Patch(save_dump_origin=save_origin, record_dump=lambda ch: self.dumps.append(ch))
        self.patch.__enter__()

    def tearDown(self):
        self.patch.__exit__()

    def test_same_file_is_copied_once_per_destination(self):
        async def main():
            client = FakeClient()
            self.assertTrue(await Cap._dump_once(client, job(), -500, "cap"))
            self.assertFalse(await Cap._dump_once(client, job(chat_id=-200, message_id=9), -500, "cap"))
            self.assertTrue(await Cap._dump_once(client, job(chat_id=-200, message_id=9), -600, "cap"))
            self.assertEqual(len(client.calls), 2)
            self.assertEqual(len(self.origins), 2)
        asyncio.run(main())

    def test_failed_copy_releases_claim(self):
        async def main():
            bad = FakeClient(fail=RuntimeError("boom"))
            with self.assertRaises(RuntimeError):
                await Cap._dump_once(bad, job(), -500, "cap")
            self.assertTrue(await Cap._dump_once(FakeClient(), job(), -500, "cap"))
        asyncio.run(main())


class DumpOnly(unittest.TestCase):
    def setUp(self):
        self.seen = FakeSeen()
        DD.dump_seen = self.seen
        self.done, self.copies = [], []

        async def mark_done(i):
            self.done.append(i)

        async def save_origin(*a):
            return None

        self.skip = False
        self.dest = None

        async def is_skip(ch):
            return self.skip

        async def get_dest(ch):
            return self.dest

        self.patch = Patch(mark_done=mark_done, save_dump_origin=save_origin, record_dump=lambda ch: None,
                           is_dump_skip=is_skip, get_dump_destination=get_dest, get_channel_delay=lambda ch: 0)
        self.patch.__enter__()

    def tearDown(self):
        self.patch.__exit__()

    def test_dumps_with_smart_caption_to_default_channel(self):
        async def main():
            client = FakeClient()
            await Cap._handle_dump_only(client, job(), 0)
            self.assertEqual(self.done, ["j1"])
            self.assertEqual(client.calls[0]["chat_id"], Cap.CP_CH)
            self.assertIn("Hindi", client.calls[0]["caption"])
        asyncio.run(main())

    def test_respects_admin_destination_and_skip(self):
        async def main():
            client = FakeClient()
            self.dest = -777
            await Cap._handle_dump_only(client, job(), 0)
            self.assertEqual(client.calls[0]["chat_id"], -777)
            self.skip = True
            await Cap._handle_dump_only(client, job(file_unique_id="UQ2", _id="j2"), 0)
            self.assertEqual(len(client.calls), 1)
            self.assertEqual(self.done, ["j1", "j2"])
        asyncio.run(main())

    def test_repeated_file_is_not_dumped_twice(self):
        async def main():
            client = FakeClient()
            await Cap._handle_dump_only(client, job(), 0)
            await Cap._handle_dump_only(client, job(_id="j2", chat_id=-300, message_id=8), 0)
            self.assertEqual(len(client.calls), 1)
            self.assertEqual(self.done, ["j1", "j2"])
        asyncio.run(main())


class ReCapNoTemplate(unittest.TestCase):
    def run_recap(self, cap_doc, skip=False):
        queued = []

        async def get_cached(ch):
            return cap_doc

        async def enqueue(j):
            queued.append(j)

        async def is_skip(ch):
            return skip

        msg = SimpleNamespace(
            edit_date=None, media=True, id=11, chat=SimpleNamespace(id=-100), caption=None, from_user=None,
            video=SimpleNamespace(file_unique_id="UQ9", file_name="A.B.2023.mkv", file_size=1000))
        with Patch(get_channel_cached=get_cached, enqueue_caption=enqueue, is_dump_skip=is_skip):
            asyncio.run(Cap.reCap(None, msg))
        return queued

    def test_channel_without_template_is_queued_for_dump_only(self):
        queued = self.run_recap({})
        self.assertEqual(len(queued), 1)
        self.assertTrue(queued[0]["dump_only"])
        self.assertEqual(queued[0]["file_unique_id"], "UQ9")

    def test_skipped_channel_without_template_is_ignored(self):
        self.assertEqual(self.run_recap({}, skip=True), [])

    def test_channel_with_template_is_unchanged(self):
        queued = self.run_recap({"caption": "{default_caption}"})
        self.assertEqual(len(queued), 1)
        self.assertNotIn("dump_only", queued[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
