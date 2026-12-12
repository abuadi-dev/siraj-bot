"""No-network tests of free send limits and scheduler cost/isolated state."""
import datetime
import os
import unittest
from unittest.mock import patch

os.environ.setdefault('BOT_TOKEN', 'offline-test')
import bot
from outbound import SendGate


class Scale(unittest.TestCase):
    def test_send_gate_limits_global_and_group_windows(self):
        t = [0.0]
        gate = SendGate(lambda: t[0], lambda secs: t.__setitem__(0, t[0] + secs))
        mass = []
        for chat in range(-150, 0):
            gate.wait(chat)
            mass.append(t[0])
        self.assertTrue(all(mass[i] - mass[i-24] >= 1 for i in range(24, 150)))
        begins = t[0]
        group = []
        for _ in range(20):
            gate.wait(-100000)
            group.append(t[0])
        self.assertGreaterEqual(group[18] - group[0], 60)
        self.assertTrue(all(b-a >= 1 for a,b in zip(group, group[1:])))
        t[0] += 600
        gate.wait(-101)
        begins = t[0]
        gate.backoff(4)
        gate.wait(-102)
        self.assertGreaterEqual(t[0] - begins, 4)

    def test_scheduler_sleeps_outside_window_and_batches_150_groups(self):
        chats = [str(-n) for n in range(1,151)]
        today = '2026-12-12'
        local = lambda h,m: datetime.datetime(2026,12,12,h,m,tzinfo=bot.GAZA_TZ)
        done = set()
        def redis(cmd,*keys):
            self.assertEqual(cmd, 'MGET')
            vals = [None] * len(keys)
            if bot.sched_key('-1', 'morning') in keys:
                vals[keys.index(bot.sched_key('-1', 'morning'))] = today
                vals[keys.index('siraj:mute:-2')] = '1'
            return vals
        with patch.object(bot, 'SCHED_DONE', set()), patch.object(bot, 'LEGACY_AUTO_QUIET', {}), \
                patch.object(bot, 'ucmd', side_effect=redis) as store, \
                patch.object(bot, 'active_groups', return_value=chats) as groups, \
                patch.object(bot, 'morning_post') as morning, \
                patch.object(bot, 'get_setting', return_value='1'):
            bot.scheduler_tick(local(10,1),done)
            groups.assert_not_called()
            bot.scheduler_tick(local(8,5),done)
            bot.scheduler_tick(local(8,6),done)
            groups.assert_called_once()
            self.assertEqual(store.call_count, 3)
            self.assertEqual(morning.call_count,148)
            self.assertNotIn('-1', [x.args[0] for x in morning.call_args_list])
            self.assertNotIn('-2', [x.args[0] for x in morning.call_args_list])

    def test_restored_daily_poll_credits_one_winner(self):
        data = {'poll_id':'daily', 'user':{'id':9,'first_name':'عمر'},'option_ids':[2]}
        with patch.object(bot, 'POLLS', {}), patch.object(bot, 'uget', return_value='{"chat":-99,"ci":2,"dq":true}'), \
                patch.object(bot, 'ucmd', return_value='OK') as redis, patch.object(bot, 'uset'), \
                patch.object(bot, 'add_points') as points, patch.object(bot, 'send_html') as send:
            bot.on_poll_answer(data)
            bot.on_poll_answer(data)
            redis.assert_called_once_with('SET','siraj:daily:won:daily','1','NX','EX',172800)
            points.assert_called_once_with(-99,9,'عمر',1)
            send.assert_called_once()

    def test_redis_error_not_mistaken_for_duplicate(self):
        from collections import OrderedDict
        class ErrorResult:
            ok = False
            status_code = 429
            def json(self): return {"error": "quota"}
        with patch.object(bot, "SEEN", OrderedDict()), patch.object(bot, "UP_URL", "https://example.invalid"), \
                patch.object(bot, "UP_TOK", "offline"), patch.object(bot.requests, "get", return_value=ErrorResult()) as req:
            self.assertFalse(bot.is_dup(1, durable=False))
            req.assert_not_called()
            self.assertFalse(bot.is_dup(2, durable=True))
            self.assertTrue(bot.is_dup(2, durable=True))
            req.assert_called_once()

    def test_webhook_queue_backpressure(self):
        import threading
        captured = []
        with patch.object(bot, "WEBHOOK_SLOTS", threading.BoundedSemaphore(2)), \
                patch.object(bot, "WEBHOOK_QUEUED", 0), patch.object(bot, "SHUTTING", False), \
                patch.object(bot.WEBHOOK_WORKERS, "submit", side_effect=captured.append), \
                patch.object(bot, "handle") as handle:
            self.assertTrue(bot.queue_update({"update_id": 1}))
            self.assertTrue(bot.queue_update({"update_id": 2}))
            self.assertFalse(bot.queue_update({"update_id": 3}))
            captured[0]()
            handle.assert_called_once_with({"update_id": 1})
            self.assertTrue(bot.queue_update({"update_id": 3}))
            for callback in captured[1:]: callback()
            self.assertEqual(bot.WEBHOOK_QUEUED, 0)

    def test_duplicate_vote_does_not_change_round_score(self):
        state = {"scores": {}, "names": {}, "fast": {}, "stop": False}
        poll = {"chat": -99, "ci": 1, "first": False}
        first = {'poll_id': 'round', 'user': {'id': 1, 'first_name': 'عمر'}, 'option_ids': [1]}
        second = {'poll_id': 'round', 'user': {'id': 2, 'first_name': 'ليلى'}, 'option_ids': [1]}
        with patch.object(bot, 'CONTESTS', {-99: state}), patch.object(bot, 'POLLS', {'round': poll}), patch.object(bot, 'add_points') as add:
            bot.on_poll_answer(first)
            bot.on_poll_answer(first)
            bot.on_poll_answer(second)
            self.assertEqual(state['scores'], {1: 2, 2: 1})
            self.assertEqual(add.call_count, 2)
