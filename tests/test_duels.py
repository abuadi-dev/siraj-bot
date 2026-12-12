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
