import os
from unittest.mock import patch
os.environ.setdefault("BOT_TOKEN", "offline-test")
import bot
import unittest
from duel import Duels


class DuelRules(unittest.TestCase):
    def test_accept_and_answers_are_scoped_to_the_group_and_players(self):
        now = [0.0]
        game = Duels(lambda: now[0])
        match = game.invite(-1, (2,3), ('أ','ب'), [1]*5)
        self.assertIsNone(game.accept(-2,3,match.token)[0])
        self.assertIsNone(game.accept(-1,2,match.token)[0])
        self.assertIs(game.accept(-1,3,match.token)[0],match)
        self.assertTrue(game.active(-1))
        self.assertTrue(game.open_round(-1,match,0))
        self.assertIn('بس',game.answer(-1,4,match.token,0,1))
        game.answer(-1,2,match.token,0,1)
        game.answer(-1,2,match.token,0,3)
        game.answer(-1,3,match.token,0,0)
        self.assertTrue(match.wake.is_set())
        game.close_round(-1,match,1)
        self.assertEqual(match.scores,{2:1,3:0})
        self.assertIn('خلص',game.answer(-1,2,match.token,0,1))
        now[0] = 200
        self.assertFalse(game.active(-1))
        self.assertIsNotNone(game.invite(-1,(2,3),('أ','ب'),[1]*5))

    def test_command_defends_admin_boundary_and_accept_defends_target(self):
        m = {'chat':{'id':-1},'message_id':8,'from':{'id':2,'first_name':'عمر'},
             'reply_to_message':{'from':{'id':3,'first_name':'ليلى'}}}
        with patch.object(bot,'DUELS',Duels()), patch.object(bot,'allowed',return_value=True), \
                patch.object(bot,'send',return_value={'ok':True}) as send, patch.object(bot,'tg') as tg, \
                patch.object(bot.threading,'Thread') as launch:
            self.assertTrue(bot.duel_command(m,'تحدي'))
            self.assertIn('للمشرفين',send.call_args.args[1])
            self.assertFalse(bot.DUELS.states)
            self.assertTrue(bot.duel_command(m,'تحدي',started_by_admin=True))
            token = bot.DUELS.states[-1].token
            for uid in (99,3):
                bot.duel_callback({'id':str(uid),'data':'qd:a:'+token,'from':{'id':uid},'message':{'chat':{'id':-1}}})
                if uid==99: launch.assert_not_called()
            launch.assert_called_once()
