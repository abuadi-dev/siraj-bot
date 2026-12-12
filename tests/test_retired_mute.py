"""Legacy group silencing never blocks an addressed quiz."""
import os
import unittest
from unittest.mock import patch
os.environ.setdefault('BOT_TOKEN', 'offline-test')
import bot


def message(chat, text):
    return {'chat': {'type': 'supergroup', 'id': chat}, 'message_id': 8,
            'from': {'id': bot.OWNER_ID, 'first_name': 'عمر'}, 'text': text}


class RetiredMute(unittest.TestCase):
    def test_both_groups_can_use_quiz_and_mute_command_never_mutates(self):
        with patch.multiple(bot, remember_all=lambda *a: None, count_msg=lambda *a: None,
                            moderate=lambda *a: False, allowed=lambda *a: True, admin_command=lambda *a: False, activity_allowed=lambda *a: True), \
                patch.object(bot, 'uget', side_effect=lambda key: '1' if key == 'siraj:mute:-1' else None), \
                patch.object(bot, 'uset') as write, patch.object(bot, 'LEGACY_AUTO_QUIET', {}), \
                patch.object(bot, 'tg', return_value={'ok': True, 'result': {'poll': {'id': 'offline'}}}) as telegram:
            for chat in (-1,-2):
                bot.on_message(message(chat,'سراج لا ترد'))
                bot.on_message(message(chat,'سراج سؤال'))
            polls = [c.kwargs['chat_id'] for c in telegram.call_args_list if c.args[0] == 'sendPoll']
            self.assertEqual(polls, [-1,-2])
            self.assertTrue(bot.legacy_auto_quiet(-1))
            self.assertFalse(bot.legacy_auto_quiet(-2))
            self.assertFalse(any(c.args and str(c.args[0]).startswith('siraj:mute:') for c in write.call_args_list))
            bot.POLLS.pop('offline', None)

    def test_legacy_quiet_does_not_expand_unsolicited_or_profile_photo_output(self):
        with patch.object(bot, 'legacy_auto_quiet', return_value=True), patch.object(bot, 'ai_reply') as ai, \
                patch.object(bot, '_winner_avatar') as avatar, patch.object(bot, 'upload', return_value={'ok':True}):
            bot.maybe_auto_reply(message(-1, 'كيف حال المجموعة اليوم؟'), 'كيف حال المجموعة اليوم؟')
            bot.send_winner_celebration(-1, 9, 'عمر', 2, 4, 'الفائز')
            ai.assert_not_called()
            avatar.assert_not_called()
