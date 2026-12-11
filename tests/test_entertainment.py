"""Offline Telegram regression checks; no real token or Telegram requests."""
import os
import unittest
from unittest.mock import patch

os.environ["BOT_TOKEN"] = "offline-test"
for key in ("GEMINI_API_KEY", "UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN"):
    os.environ.pop(key, None)
import bot
from PIL import Image


def msg(text, kind="supergroup"):
    return {"chat": {"type": kind, "id": -91}, "message_id": 12,
            "from": {"id": 9, "first_name": "عمر"}, "text": text}


class Entertainment(unittest.TestCase):
    def setUp(self):
        def tg(method, **kwargs):
            if method == "sendPoll":
                return {"ok": True, "result": {"poll": {"id": "offline"}}}
            return {"ok": True, "result": {"message_id": 23}}
        for name, replacement in [("tg", tg), ("allowed", lambda *a: True), ("moderate", lambda *a: False),
                                  ("count_msg", lambda *a: None), ("remember_all", lambda *a: None),
                                  ("human_send", bot.send)]:
            p = patch.object(bot, name, side_effect=replacement)
            p.start()
            self.addCleanup(p.stop)
        bot.RIDDLE_ST.clear()
        bot.POLLS.clear()

    def test_arabic_image_request(self):
        with patch.object(bot, "do_image") as handler:
            bot.on_message(msg("سراج بدي صورة غروب على البحر"))
            handler.assert_called_once_with(-91, "غروب على البحر", 12, False)
        self.assertIsNone(bot.tg_image_request("كيف بعمل تصميم؟"))

    def test_surprise_image_private_and_addressed_group(self):
        with patch.object(bot, "do_image") as handler:
            for text, chat_type in [("بدي صورة من ذوقك", "private"),
                                    ("سراج بدي صورة من ذوقك", "supergroup")]:
                bot.on_message(msg(text, chat_type))
                chat, idea, mid, design = handler.call_args.args
                self.assertEqual((chat, mid, design), (-91, 12, False))
                self.assertIn(idea, bot.ART_IDEAS)
            self.assertEqual(handler.call_count, 2)

    def test_arabic_card(self):
        def upload(method, field, chat, path, reply, **kw):
            self.assertEqual((method, field, chat, reply), ("sendPhoto", "photo", -91, 12))
            self.assertEqual(kw["caption"], "بِسْمِ اللَّهِ الرَّحْمَنِ الرَّحِيمِ")
            with Image.open(path) as img:
                self.assertEqual(img.size, (1080, 1080))
                img.verify()
            return {"ok": True}
        with patch.object(bot, "upload", side_effect=upload) as stub:
            bot.on_message(msg("سراج بطاقة بِسْمِ اللَّهِ الرَّحْمَنِ الرَّحِيمِ"))
            stub.assert_called_once()
            self.assertFalse(os.path.exists(stub.call_args.args[3]))

    def test_joke_riddle_question_and_permissions(self):
        bot.on_message(msg("سراج احكيلي نكتة"))
        self.assertIn(bot.tg.call_args.kwargs["text"], bot.QB.JOKES)
        with patch.object(bot.threading, "Thread"):
            bot.on_message(msg("سراج فزورة"))
            self.assertTrue(bot.tg.call_args.kwargs["text"].startswith("فزورة:"))
        bot.on_message(msg("سراج سؤال"))
        self.assertIn("offline", bot.POLLS)
        with patch.object(bot, "is_admin", return_value=False), patch.object(bot, "contest_start") as start:
            bot.on_message(msg("سراج مسابقة دينية 8"))
            start.assert_not_called()
        with patch.object(bot, "is_admin", return_value=True), patch.object(bot, "contest_start") as start:
            bot.on_message(msg("سراج مسابقة دينية 8"))
            start.assert_called_once_with(-91, 12, 8, "دين")

    def test_media_search_and_group_limit(self):
        with patch.object(bot, "member_count", return_value=50):
            bot.on_message(msg("سراج شغل نشيد طلع البدر علينا"))
            btn = bot.tg.call_args.kwargs["reply_markup"]["inline_keyboard"][0][0]
            self.assertTrue(btn["url"].startswith("https://soundcloud.com/search/sounds?q="))
        with patch.object(bot, "member_count", return_value=51):
            bot.on_message(msg("سراج أغنية فيروز"))
            self.assertIn("50 عضو", bot.tg.call_args.kwargs["text"])

    def test_provider_failure(self):
        with patch.object(bot.requests, "get", side_effect=TimeoutError), patch.object(bot, "upload") as up:
            bot.do_image(-91, "سماء زرقاء", 12)
            up.assert_not_called()
            self.assertIn("مش متاح", bot.tg.call_args.kwargs["text"])


if __name__ == "__main__":
    unittest.main()
