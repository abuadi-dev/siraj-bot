"""Exercise actual release's complete contest loop with no Telegram calls."""
import os
import unittest
from unittest.mock import patch
os.environ.setdefault('BOT_TOKEN','offline-test')
import bot


class SevenRound(unittest.TestCase):
    def test_posts_all_seven_and_scores_one_vote_per_player(self):
        chat = -82
        qs = [(f'سؤال تجريبي {i}', ['1','2','3','4'], 1) for i in range(7)]
        clock = [0]
        posted = []
        round_state = {'scores':{}, 'names':{}, 'fast':{}, 'stop':False,'total':7}
        def telegram(method, **kwargs):
            assert method == 'sendPoll'
            posted.append((clock[0],kwargs))
            return {'ok':True,'result':{'poll':{'id':str(len(posted))}}}
        def sleep(delay):
            clock[0] += delay
            if posted and clock[0] == posted[-1][0] + 1:
                answer = {'poll_id':str(len(posted)), 'user':{'id':4,'first_name':'عمر'}, 'option_ids':[1]}
                bot.on_poll_answer(answer)
                bot.on_poll_answer(answer)
        with patch.object(bot, 'CONTESTS', {chat:round_state}), patch.object(bot,'POLLS',{}), \
                patch.object(bot,'tg',side_effect=telegram), patch.object(bot.time,'sleep',side_effect=sleep), \
                patch.object(bot.time,'monotonic',side_effect=lambda:clock[0]), patch.object(bot.random,'shuffle'), \
                patch.object(bot,'finish_contest') as finish, patch.object(bot,'add_points') as points:
            bot.contest_run(chat,qs,thread_id=52)
            finish.assert_called_once_with(chat)
            self.assertEqual(len(posted),7)
            self.assertEqual([t for t,_ in posted],[4,26,48,70,92,114,136])
            self.assertTrue(all(p['open_period']==15 for _,p in posted))
            self.assertEqual(points.call_count,7)
            self.assertEqual(round_state['scores'],{4:14})
            self.assertEqual(bot.POLLS,{})
            self.assertEqual(bot.CONTESTS,{})
