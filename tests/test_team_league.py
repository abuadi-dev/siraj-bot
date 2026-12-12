import os
import unittest
from unittest.mock import patch
os.environ.setdefault('BOT_TOKEN','offline-test')
import bot


class TeamLeague(unittest.TestCase):
    def test_only_admin_enables_and_any_member_can_join(self):
        m = {'chat':{'id':-10}, 'from':{'id':19}, 'message_id':8}
        with patch.object(bot,'allowed',return_value=True), patch.object(bot,'send'), \
                patch.object(bot,'get_setting',return_value='1'), patch.object(bot,'set_setting') as settings, \
                patch.object(bot,'ucmd',return_value=1) as store:
            self.assertTrue(bot.team_command(m,'شغّل دوري الفرق'))
            settings.assert_not_called()
            self.assertTrue(bot.team_command(m,'شغّل دوري الفرق',admin=True))
            settings.assert_called_once_with(-10,'team_league','1')
            self.assertTrue(bot.team_command(m,'فريق الزيتون'))
            store.assert_any_call('HSET','siraj:team:members:-10',19,'olive')

    def test_dates_groups_and_member_scope_for_team_points(self):
        def db(cmd,key,*args):
            if cmd=='HGET': return 'olive' if key.endswith(':-10') else None
            return 1
        with patch.object(bot,'get_setting',return_value='1'),patch.object(bot,'week_key',return_value='2026-50'), \
                patch.object(bot,'TEAM_EXPIRY',set()),patch.object(bot,'ucmd',side_effect=db) as store:
            bot.add_team_points(-10,19,2)
            bot.add_team_points(-11,19,2)
            hits=[c.args for c in store.call_args_list if c.args[0]=='HINCRBY']
            self.assertEqual(hits,[('HINCRBY','siraj:team:score:-10:2026-50','olive',2)])
