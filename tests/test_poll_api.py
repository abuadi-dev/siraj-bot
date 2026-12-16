"""Offline regression checks for all Telegram quiz poll entry points."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("BOT_TOKEN", "offline-test")
import bot


class PollAPI(unittest.TestCase):
    def test_all_quiz_senders_use_current_api(self):
        expected_periods = [15, 60, None]
        chat = -18
        m = {"chat": {"id": chat}, "message_id": 102}
        result = {"ok": True, "result": {"poll": {"id": "offline"}}}
        with patch.object(bot, "tg", return_value=result) as tg, patch.object(bot, "time"), \
                patch.object(bot, "finish_contest"), patch.object(bot, "sched_mark_done"), \
                patch.object(bot, "allowed", return_value=True), patch.object(bot.random, "shuffle"):
            bot.CONTESTS[chat] = {"stop": False}
            try:
                bot.contest_run(chat, [("سؤال", ["أ", "ب", "ج", "د"], 2)])
                self.assertTrue(bot.oneq_command(m, "سؤال"))
                bot.morning_post(chat)
                polls = [call.kwargs for call in tg.call_args_list if call.args[0] == "sendPoll"]
                self.assertEqual(len(polls), 3)
                for kwargs, period in zip(polls, expected_periods):
                    self.assertEqual(kwargs.get("open_period"), period)
                    self.assertNotIn("correct_option_id", kwargs)
                    self.assertEqual(kwargs["type"], "quiz")
                    if period is not None: self.assertIs(kwargs.get("hide_results_until_closes"), True)
                    self.assertEqual(len(kwargs["correct_option_ids"]), 1)
                    self.assertIn(kwargs["correct_option_ids"][0], range(4))
                    self.assertTrue(all(set(o) == {"text"} and o["text"] for o in kwargs["options"]))
                self.assertEqual(polls[0]["correct_option_ids"], [2])
            finally:
                bot.CONTESTS.pop(chat, None)
                bot.POLLS.pop("offline", None)
