"""Offline Telegram regression checks; no real token or Telegram requests."""
import os
import io
import json
from pathlib import Path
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
        def post(url, data, files, timeout):
            self.assertTrue(url.endswith("/sendPhoto"))
            self.assertEqual(data["chat_id"], -91)
            self.assertEqual(json.loads(data["reply_parameters"])["message_id"], 12)
            self.assertIn("مولّدة مسبقاً", data["caption"])
            self.assertIn(Path(files["photo"].name).name, bot.SURPRISE_ART)
            with Image.open(files["photo"]) as image:
                self.assertEqual((image.format, image.size), ("JPEG", (768, 768)))
                image.verify()
            class Response:
                def json(self):
                    return {"ok": True}
            return Response()
        with patch.object(bot.requests, "post", side_effect=post) as stub, patch.object(bot.requests, "get") as provider:
            for text, chat_type in [("بدي صورة من ذوقك", "private"),
                                    ("سراج بدي صورة من ذوقك", "supergroup")]:
                bot.on_message(msg(text, chat_type))
            self.assertEqual(stub.call_count, 2)
            provider.assert_not_called()
        for name in bot.SURPRISE_ART:
            with Image.open(Path(bot.SURPRISE_DIR) / name) as image:
                self.assertEqual((image.format, image.size), ("JPEG", (768, 768)))
                image.verify()

    def test_surprise_api_rejection(self):
        with patch.object(bot, "upload", return_value={"ok": False, "error_code": 403}), patch.object(bot.requests, "get") as provider:
            bot.on_message(msg("بدي صورة من ذوقك", "private"))
            self.assertIn("ما قدرت أبعثها", bot.tg.call_args.kwargs["text"])
            provider.assert_not_called()

    def test_custom_rate_limit_is_not_a_telegram_error(self):
        class Limited:
            status_code = 402
            def __enter__(self): return self
            def __exit__(self, *args): pass
        with patch.object(bot.requests, "get", return_value=Limited()) as fetch, patch.object(bot, "upload") as upload:
            bot.on_message(msg("بدي صورة غروب على البحر", "private"))
            self.assertIn("بعد دقيقة", bot.tg.call_args.kwargs["text"])
            self.assertFalse(fetch.call_args.kwargs["allow_redirects"])
            upload.assert_not_called()

    def test_custom_success_and_telegram_failure_are_distinguishable(self):
        buf = io.BytesIO()
        Image.new("RGB", (16, 16), "blue").save(buf, "PNG")
        class Photo:
            status_code = 200
            headers = {"Content-Type": "image/png"}
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def iter_content(self, size): return [buf.getvalue()]
        with patch.object(bot.requests, "get", return_value=Photo()), patch.object(bot, "upload", return_value={"ok": True}) as upload:
            self.assertTrue(bot.do_image(-91, "غروب على البحر", 12)["ok"])
            self.assertEqual(upload.call_args.args[:3], ("sendPhoto", "photo", -91))
            self.assertFalse(Path(upload.call_args.args[3]).exists())
            upload.return_value = {"ok": False, "error_code": 403}
            bot.do_image(-91, "غروب على البحر", 12)
            self.assertIn("ولّدت الصورة بس ما قدرت أبعثها", bot.tg.call_args.kwargs["text"])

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
        with patch.object(bot.threading, "Thread"), patch.object(bot, "activity_allowed", return_value=True):
            bot.on_message(msg("سراج فزورة"))
            self.assertTrue(bot.tg.call_args.kwargs["text"].startswith("فزورة:"))
        with patch.object(bot, "activity_allowed", return_value=True):
            bot.on_message(msg("سراج سؤال"))
        self.assertIn("offline", bot.POLLS)
        with patch.object(bot, "activity_allowed", return_value=False), patch.object(bot, "contest_start") as start:
            bot.on_message(msg("سراج مسابقة دينية 8"))
            start.assert_not_called()
        with patch.object(bot, "activity_allowed", return_value=True), patch.object(bot, "contest_start") as start:
            bot.on_message(msg("سراج مسابقة دينية 8"))
            start.assert_called_once_with(-91, 12, 8, "دين")

    def test_native_nasheed_private_and_song_in_group(self):
        def post(url, data, files, timeout):
            self.assertTrue(url.endswith("/sendAudio"))
            self.assertEqual(data["chat_id"], -91)
            self.assertEqual(json.loads(data["reply_parameters"])["message_id"], 12)
            self.assertEqual(set(files), {"audio"})
            audio = files["audio"]
            self.assertEqual(Path(audio.name).suffix, ".mp3")
            self.assertTrue(audio.read(3).startswith((b"ID3", b"\xff")))
            self.assertGreater(Path(audio.name).stat().st_size, 100_000)
            self.assertEqual(data["parse_mode"], "HTML")
            class Response:
                def json(self): return {"ok": True, "result": {"audio": {"file_id": "offline"}}}
            return Response()
        with patch.object(bot.requests, "post", side_effect=post) as deliver, patch.object(bot.requests, "get") as fetch:
            bot.on_message(msg('بدي نشيد «حَمْد»', 'private'))
            self.assertEqual(deliver.call_args.kwargs["data"]["title"], "حمد")
            self.assertIn("CC BY 2.5", deliver.call_args.kwargs["data"]["caption"])
            with patch.object(bot, "member_count", return_value=50):
                bot.on_message(msg("سراج أغنية تحيّرت والرحمن"))
            self.assertEqual(deliver.call_args.kwargs["data"]["title"], "تحيرت والرحمن")
            self.assertEqual(deliver.call_count, 2)
            fetch.assert_not_called()

    def test_known_recording_refused_in_large_or_unverified_group(self):
        with patch.object(bot, "upload") as deliver:
            for size in (0, 51):
                with patch.object(bot, "member_count", return_value=size):
                    bot.on_message(msg("سراج نشيد حمد"))
                    self.assertIn("50 عضو", bot.tg.call_args.kwargs["text"])
            deliver.assert_not_called()

    def test_unknown_track_and_user_supplied_url_never_fetch_upload_or_link_out(self):
        with patch.object(bot.requests, "get") as fetch, patch.object(bot, "upload") as deliver, patch.object(bot, "do_video") as video:
            for text in ("أغنية فيروز", "نشيد طلع البدر علينا", "أغنية https://www.tiktok.com/example"):
                bot.on_message(msg(text, "private"))
                kw = bot.tg.call_args.kwargs
                self.assertNotIn("reply_markup", kw)
                self.assertNotIn("http", kw["text"])
            fetch.assert_not_called()
            deliver.assert_not_called()
            video.assert_not_called()

    def test_audio_lists_and_delivery_failure(self):
        bot.on_message(msg("الأناشيد المتاحة", "private"))
        self.assertIn("نشيد حمد", bot.tg.call_args.kwargs["text"])
        bot.on_message(msg("الأغاني المتاحة", "private"))
        self.assertIn("أغنية تحيرت والرحمن", bot.tg.call_args.kwargs["text"])
        with patch.object(bot, "upload", return_value={"ok": False, "error_code": 403}):
            bot.on_message(msg("نشيد حمد", "private"))
            self.assertIn("ما قدرت أبعث الملف الصوتي", bot.tg.call_args.kwargs["text"])
            self.assertNotIn("reply_markup", bot.tg.call_args.kwargs)

    def test_provider_failure(self):
        with patch.object(bot.requests, "get", side_effect=TimeoutError), patch.object(bot, "upload") as up:
            bot.do_image(-91, "سماء زرقاء", 12)
            up.assert_not_called()
            self.assertIn("ما قدرت أولّد الصورة", bot.tg.call_args.kwargs["text"])

    def _finish(self, uploader):
        bot.CONTESTS[-91] = {"scores": {9: 6, 5: 3}, "names": {9: "عمر", 5: "ليلى"}, "fast": {9: 2}, "stop": False, "total": 8}
        with patch.object(bot, "upload", side_effect=uploader) as up, patch.object(bot, "ucmd", return_value=None), \
                patch.object(bot, "add_points"), patch.object(bot, "get_points", return_value=0):
            bot.finish_contest(-91)
        bot.CONTESTS.pop(-91, None)
        return up

    def test_winner_celebration_is_one_animated_message(self):
        seen = {}
        def upload(method, field, chat, path, reply, **kw):
            self.assertEqual((method, field, chat), ("sendAnimation", "animation", -91))
            with Image.open(path) as im:
                seen["frames"] = im.n_frames; seen["size"] = im.size
            seen["bytes"] = os.path.getsize(path); seen["caption"] = kw["caption"]
            return {"ok": True, "result": {"message_id": 31}}
        up = self._finish(upload)
        up.assert_called_once()
        self.assertGreater(seen["frames"], 10)
        self.assertLess(seen["bytes"], 3_000_000)
        self.assertIn("المركز الأول", seen["caption"])
        self.assertIn("4 من 8 صح، سرعة: +2", seen["caption"])  # 6 points incl. 2 fastest-answer bonuses = 4 correct
        self.assertIn("المركز الثاني", seen["caption"]); self.assertIn("3 من 8 صح، سرعة: +0", seen["caption"])
        texts = [c.kwargs.get("text", "") for c in bot.tg.call_args_list if c.args and c.args[0] == "sendMessage"]
        self.assertFalse(any("المركز الأول" in t for t in texts))

    def test_winner_celebration_falls_back_to_one_text_message(self):
        self._finish(lambda *a, **k: {"ok": False, "error_code": 400})
        texts = [c.kwargs["text"] for c in bot.tg.call_args_list if c.args[0] == "sendMessage"]
        self.assertEqual(sum("المركز الأول" in t for t in texts), 1)

    def test_avatar_requires_group_opt_in_and_falls_back(self):
        with patch.object(bot, "ucmd", return_value="off"), patch.object(bot, "tg") as t:
            self.assertIsNone(bot._winner_avatar(-91, 9))
            t.assert_not_called()
        with patch.object(bot, "ucmd", return_value=None), patch.object(bot, "tg") as t:
            self.assertIsNone(bot._winner_avatar(-91, 9))
            t.assert_not_called()
        with patch.object(bot, "ucmd", return_value="podium:on"), patch.object(bot, "tg", return_value={"result": {"photos": []}}) as t:
            self.assertIsNone(bot._winner_avatar(-91, 9))
            self.assertEqual(t.call_args.args[0], "getUserProfilePhotos")
        with patch.object(bot, "ucmd", return_value="podium:on"), patch.object(bot, "tg", side_effect=RuntimeError("x")):
            self.assertIsNone(bot._winner_avatar(-91, 9))

    def test_avatar_opt_out_commands_only_affect_sender(self):
        with patch.object(bot, "ucmd") as u:
            bot.on_message(msg("سراج لا تظهر صورتي"))
            self.assertEqual(u.call_args.args, ("HSET", "siraj:avatar_ok:-91", 9, "off"))
            bot.on_message(msg("سراج اظهر صورتي بالفوز"))
            self.assertEqual(u.call_args.args, ("HSET", "siraj:avatar_ok:-91", 9, "podium:on"))
            self.assertTrue(u.call_args.kwargs['checked'])

    def test_group_photo_revoke_can_be_recorded_without_reply_during_quiz(self):
        with patch.object(bot,'CONTESTS',{-91:{}}), patch.object(bot,'ucmd',return_value=1) as store, \
                patch.object(bot,'send') as reply:
            bot.on_message(msg('سراج لا تظهر صورتي'))
        store.assert_any_call('HSET','siraj:avatar_ok:-91',9,'off',checked=True)
        reply.assert_not_called()


if __name__ == "__main__":
    unittest.main()
