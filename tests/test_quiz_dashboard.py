import os
import unittest
from unittest.mock import patch
os.environ.setdefault('BOT_TOKEN','offline-test')
import bot


class QuizDashboard(unittest.TestCase):
    def test_only_owner_in_private_can_see_dashboard(self):
        with patch.object(bot, 'send') as send, patch.object(bot,'flush_counts'), \
                patch.object(bot,'allowed',return_value=True), patch.object(bot,'active_groups',return_value=['-2']), \
                patch.object(bot,'ucmd',return_value=['contest', '2', 'cat:علوم', '3', 'answers','12']):
            base = {'chat':{'type':'private','id':1}, 'from':{'id':2}, 'text':'/quizstats'}
            self.assertFalse(bot.quiz_owner_stats(base))
            base['from']['id']=bot.OWNER_ID
            base['chat']['type']='supergroup'
            self.assertFalse(bot.quiz_owner_stats(base))
            send.assert_not_called()
            base['chat']['type']='private'
            self.assertTrue(bot.quiz_owner_stats(base))
            self.assertIn('علوم',send.call_args.args[1])
            self.assertIn('12',send.call_args.args[1])
