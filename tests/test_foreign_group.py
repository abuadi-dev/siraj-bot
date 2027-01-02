import os, unittest
os.environ.setdefault("BOT_TOKEN", "offline-test")
import bot


class ForeignGroup(unittest.TestCase):
    """Owner's rule, 2 Jan: whoever adds Siraj, it must not work there."""

    def setUp(self):
        self.calls = []
        self.notices = []
        self.store = {}
        self._tg, self._send, self._ucmd = bot.tg, bot.send_plain, bot.ucmd
        self._groups = bot.OWNER_GROUPS
        bot.OWNER_GROUPS = {-1002897504659, -1002161571875, -1003302826527}
        bot.tg = lambda method, **kw: self.calls.append((method, kw)) or {"ok": True}
        bot.send_plain = lambda chat, text, *a, **k: self.notices.append((chat, text)) or {"ok": True}
        def fake_ucmd(cmd, *args, **kw):
            if cmd == "SET":
                key = args[0]
                if key in self.store: return None
                self.store[key] = 1; return "OK"
            return None
        bot.ucmd = fake_ucmd

    def tearDown(self):
        bot.tg, bot.send_plain, bot.ucmd = self._tg, self._send, self._ucmd
        bot.OWNER_GROUPS = self._groups

    def member_update(self, chat_id, old="left", new="member", title="مجموعة غريبة"):
        return {"chat": {"id": chat_id, "type": "supergroup", "title": title},
                "from": {"id": 8257322736, "first_name": "AYHAM"},
                "old_chat_member": {"status": old}, "new_chat_member": {"status": new}}

    def test_added_to_a_foreign_group_says_private_and_leaves(self):
        bot.on_member(self.member_update(-5475281596))
        self.assertEqual([c[0] for c in self.calls], ["leaveChat"])
        self.assertEqual(self.calls[0][1]["chat_id"], -5475281596)
        self.assertEqual(self.notices, [(-5475281596, bot.FOREIGN_GROUP_NOTICE)])
        self.assertIn("خاص", bot.FOREIGN_GROUP_NOTICE)

    def test_the_notice_is_said_once_but_the_leave_repeats(self):
        bot.on_member(self.member_update(-5475281596))
        bot.on_member(self.member_update(-5475281596))
        self.assertEqual(len(self.notices), 1)
        self.assertEqual([c[0] for c in self.calls], ["leaveChat", "leaveChat"])

    def test_a_message_in_a_foreign_group_leaves_without_answering(self):
        msg = {"chat": {"id": -5475281596, "type": "supergroup", "title": "AYHAM"},
               "message_id": 7, "from": {"id": 8257322736, "first_name": "AYHAM"},
               "text": "مرحبا سراج", "date": 1}
        bot._on_message_with_reply_context(msg)
        self.assertEqual([c[0] for c in self.calls], ["leaveChat"])
        self.assertEqual(len(self.notices), 1)

    def test_an_owner_group_is_untouched(self):
        bot.on_member(self.member_update(-1002897504659, title="غزة تجمعنا"))
        self.assertEqual([c[0] for c in self.calls if c[0] == "leaveChat"], [])
        self.assertEqual(self.notices, [])


if __name__ == "__main__":
    unittest.main()
