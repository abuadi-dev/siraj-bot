import os
import unittest
from unittest.mock import patch
os.environ.setdefault('BOT_TOKEN','offline-test')
import bot

class QuizReplay(unittest.TestCase):
    def test_group_replay_never_awards_points_and_has_no_open_answer(self):
        m = {'chat':{'id':-2},'message_id':7}
        with patch.object(bot,'CONTESTS',{-2:{}}), patch.object(bot,'allowed',return_value=True), \
                patch.object(bot,'uget',return_value='{"question":"سؤال","answer":"جواب","explanation":"شرح"}') as get, \
                patch.object(bot,'send') as send, patch.object(bot,'add_points') as add:
            self.assertTrue(bot.quiz_replay_command(m,'إعادة السؤال'))
            get.assert_not_called()
            bot.CONTESTS.clear()
            self.assertTrue(bot.quiz_replay_command(m,'إعادة السؤال'))
            get.assert_called_once_with('siraj:quiz:replay:-2')
            self.assertIn('شرح',send.call_args.args[1])
            add.assert_not_called()
