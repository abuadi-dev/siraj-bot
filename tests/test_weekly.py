import datetime
import os
import unittest
from unittest.mock import patch

os.environ.setdefault('BOT_TOKEN','offline-test')
import bot


class Weekly(unittest.TestCase):
    def test_lifetime_and_weekly_score_are_separate(self):
        def redis(cmd,*args):
            return 1 if cmd != 'HINCRBY' else 19
        with patch.object(bot, 'week_key', return_value='2026-50'), patch.object(bot, 'LEAGUE_EXPIRY', set()), \
                patch.object(bot,'ucmd', side_effect=redis) as store:
            self.assertEqual(bot.add_points(-1, 123, 'عمر', 2), 19)
            bot.add_points(-2, 123, 'عمر', 1)
            store.assert_any_call('HINCRBY','siraj:pts:-1',123,2)
            store.assert_any_call('ZINCRBY','siraj:league:-1:2026-50',2,123)
            store.assert_any_call('ZINCRBY','siraj:league:-2:2026-50',1,123)

    def test_champion_uses_closed_week_and_no_photo_fetch(self):
        when = datetime.datetime(2027,1,4,17,tzinfo=bot.GAZA_TZ)
        with patch.object(bot, 'weekly_leaders', return_value=[('1',9,'عمر'),('2',9,'ليلى')]) as top, \
                patch.object(bot,'_winner_avatar') as photo, patch.object(bot,'upload',return_value={'ok':True}) as send, \
                patch.object(bot,'sched_mark_done') as done:
            bot.weekly_champion_post('-1000',when)
            top.assert_called_once_with('-1000','2026-53')
            self.assertIn('أبطال الأسبوع',send.call_args.kwargs['caption'])
            photo.assert_not_called()
            done.assert_called_once_with('-1000','champion')

    def test_title_milestones_and_group_scope(self):
        self.assertEqual(bot.player_title(24), ('متسابق', (25,'نجم المجموعة')))
        self.assertEqual(bot.player_title(25), ('نجم المجموعة',(75,'خبير الفوازير')))
        self.assertIsNone(bot.player_title(600)[1])
        m = {'chat':{'id':-2},'message_id':8,'from':{'id':111}}
        with patch.multiple(bot, UP_URL='https://example.invalid', UP_TOK='offline'), \
                patch.object(bot, 'allowed', return_value=True), patch.object(bot,'ucmd',return_value=['26']) as points, \
                patch.object(bot,'send') as send:
            self.assertTrue(bot.player_rank_command(m,'رتبتي'))
            points.assert_called_once_with('HMGET','siraj:pts:-2',111)
            self.assertIn('49',send.call_args.args[1])
