import asyncio
import re
import time
import unittest
from types import SimpleNamespace

from body import cmd_wizard as W
from body import caption_history as H


class FakeMsg:
    def __init__(self, text="", user_id=1, chat_id=10):
        self.text = text
        self.from_user = SimpleNamespace(id=user_id)
        self.chat = SimpleNamespace(id=chat_id)
        self.deleted = False
        self.edits = []

    async def delete(self):
        self.deleted = True

    async def edit_text(self, text, reply_markup=None, **kw):
        self.edits.append((text, reply_markup))

    def stop_propagation(self):
        pass


class FakeClient:
    def __init__(self):
        self.panel = FakeMsg()

    async def send_message(self, chat_id, text, **kw):
        return self.panel


def button_data(msg):
    markup = msg.edits[-1][1]
    return [b.callback_data for row in markup.inline_keyboard for b in row]


def button_for(msg, text):
    markup = msg.edits[-1][1]
    for row in markup.inline_keyboard:
        for b in row:
            if b.text == text:
                return b.callback_data
    raise AssertionError(text)


def query(data, panel, user_id=1):
    answers = []

    async def answer(text=None, show_alert=False):
        answers.append(text)

    return SimpleNamespace(
        data=data, matches=[re.match(W.SID_RE, data)], from_user=SimpleNamespace(id=user_id),
        message=panel, answer=answer, answers=answers)


def run(coro):
    W._SESSIONS.clear()
    W._ACTIVE.clear()
    W._AWAITING.clear()
    return asyncio.run(coro)


async def drain():
    await asyncio.sleep(0.05)


class WizardFlow(unittest.TestCase):
    def test_export_buttons_then_action(self):
        got = {}

        async def done(client, ctx):
            got.update(ctx.answers)
            await ctx.close()

        async def main():
            client, cmd = FakeClient(), FakeMsg("/history_export")
            await W.start(client, cmd, "T", H.export_wizard_steps(), done)
            self.assertTrue(cmd.deleted)
            panel = client.panel
            await W.wizard_cb(client, query(button_for(panel, "⚠️ Unsure only"), panel))
            self.assertIn("How many days back?", panel.edits[-1][0])
            await W.wizard_cb(client, query(button_for(panel, "7 days"), panel))
            await drain()
            self.assertEqual(got, {"mode": "unsure", "days": 7})
            self.assertTrue(panel.deleted)

        run(main())

    def test_custom_days_input_validates_and_deletes_input(self):
        got = {}

        async def done(client, ctx):
            got.update(ctx.answers)

        async def main():
            client = FakeClient()
            await W.start(client, FakeMsg("/x"), "T", H.export_wizard_steps(), done)
            panel = client.panel
            await W.wizard_cb(client, query(button_for(panel, "📋 All records"), panel))
            await W.wizard_cb(client, query(button_for(panel, "✏️ Custom"), panel))
            bad = FakeMsg("abc")
            await W.wizard_input(client, bad)
            self.assertTrue(bad.deleted)
            self.assertIn("Send only a number", panel.edits[-1][0])
            good = FakeMsg("14")
            await W.wizard_input(client, good)
            await drain()
            self.assertTrue(good.deleted)
            self.assertEqual(got, {"mode": "all", "days": 14})

        run(main())

    def test_cancel_deletes_panel_and_blocks_other_admin(self):
        async def done(client, ctx):
            raise AssertionError("should not run")

        async def main():
            client = FakeClient()
            s = await W.start(client, FakeMsg(), "T", H.export_wizard_steps(), done)
            panel = client.panel
            other = query(button_for(panel, "✖ Cancel"), panel, user_id=2)
            await W.wizard_cb(client, other)
            self.assertFalse(panel.deleted)
            await W.wizard_cb(client, query(button_for(panel, "✖ Cancel"), panel))
            await drain()
            self.assertTrue(panel.deleted)
            self.assertNotIn(s.sid, W._SESSIONS)

        run(main())

    def test_confirm_no_cancels_and_yes_runs(self):
        ran = []

        async def done(client, ctx):
            ran.append(ctx.answers)

        async def main():
            client = FakeClient()
            steps = [W.confirm_step("go", "Sure?")]
            await W.start(client, FakeMsg(), "T", steps, done)
            await W.wizard_cb(client, query(button_for(client.panel, "❌ No"), client.panel))
            await drain()
            self.assertEqual(ran, [])
            client2 = FakeClient()
            await W.start(client2, FakeMsg(), "T", [W.confirm_step("go", "Sure?")], done)
            await W.wizard_cb(client2, query(button_for(client2.panel, "✅ Yes"), client2.panel))
            await drain()
            self.assertEqual(ran, [{"go": "yes"}])

        run(main())

    def test_expired_menu_is_rejected(self):
        async def done(client, ctx):
            pass

        async def main():
            client = FakeClient()
            s = await W.start(client, FakeMsg(), "T", H.export_wizard_steps(), done)
            data = button_for(client.panel, "📋 All records")
            s.ts = time.monotonic() - W.TTL_S - 1
            q = query(data, client.panel)
            await W.wizard_cb(client, q)
            self.assertTrue(client.panel.deleted)
            self.assertIn("This menu expired. Send the command again.", q.answers)

        run(main())

    def test_paged_channel_step_and_back(self):
        got = {}

        async def opts(ctx):
            return [("📢 Ch %d" % i, -1000 - i) for i in range(20)]

        async def done(client, ctx):
            got.update(ctx.answers)

        async def main():
            client = FakeClient()
            steps = [{"key": "source", "label": "Source", "question": "Pick", "options": opts, "paged": True}]
            await W.start(client, FakeMsg(), "T", steps, done)
            panel = client.panel
            self.assertEqual(len([d for d in button_data(panel) if ":c:" in d]), W.PAGE_SIZE)
            await W.wizard_cb(client, query([d for d in button_data(panel) if ":p:" in d][0], panel))
            await W.wizard_cb(client, query(button_for(panel, "📢 Ch 8"), panel))
            await drain()
            self.assertEqual(got, {"source": -1008})

        run(main())

    def test_parse_days(self):
        self.assertEqual(H.parse_days_input(" 30 "), 30)
        for bad in ("0", "4000", "x", ""):
            with self.assertRaises(ValueError):
                H.parse_days_input(bad)


if __name__ == "__main__":
    unittest.main()
