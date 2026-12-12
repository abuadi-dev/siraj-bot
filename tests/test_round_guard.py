import hashlib
import hmac
import os
import unittest
from unittest.mock import patch
os.environ.setdefault('BOT_TOKEN','offline-test')
import bot
from round_guard import RoundGuard

class ReleaseGuard(unittest.TestCase):
    def test_drain_waits_for_both_kinds_without_interrupting_them(self):
        now=[22.0]
        gate=RoundGuard(lambda:now[0])
        a,_=gate.reserve(-177,'contest')
        b,_=gate.reserve(-178,'duel')
        self.assertFalse(gate.begin_drain()['safe_to_deploy'])
        self.assertEqual(gate.reserve(-179,'contest'),(None,'maintenance'))
        gate.done(-177,object())
        self.assertEqual(gate.state()['active'],{'contest':1,'duel':1})
        gate.done(-177,a); self.assertFalse(gate.state()['safe_to_deploy'])
        gate.done(-178,b); self.assertTrue(gate.state()['safe_to_deploy'])
        now[0]+=721
        self.assertFalse(gate.state()['safe_to_deploy'])
        self.assertIsNotNone(gate.reserve(-177,'duel')[0])

    def test_admin_change_not_exposed_to_telegram_or_unauthenticated_users(self):
        with patch.object(bot,'TOKEN','mock-telegram-secret'):
            token=hmac.new(b'mock-telegram-secret',b'siraj:round-drain:v1',hashlib.sha256).hexdigest()
            self.assertTrue(bot.maintenance_ok('Bearer '+token))
            self.assertFalse(bot.maintenance_ok('Bearer mock-telegram-secret'))
            self.assertFalse(bot.maintenance_ok(None))
