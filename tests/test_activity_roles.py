import os
import unittest
from unittest.mock import patch
os.environ.setdefault("BOT_TOKEN", "offline-test")
import bot


def msg(text, uid=9):
    return {'chat':{'type':'supergroup','id':-90},'message_id':8,'from':{'id':uid,'first_name':'عمر'},'text':text}


class ActivityRoles(unittest.TestCase):
    def test_greeting_variety_and_unaddressed_silence(self):
        with patch.multiple(bot, remember_all=lambda *a:None,count_msg=lambda *a:None,moderate=lambda *a:False,
                            allowed=lambda *a:True), patch.object(bot,'send') as send, patch.object(bot,'ai_reply') as ai:
            bot.on_message(msg('سراج'))
            first = send.call_args.args[1]
            bot.on_message(msg('سِراج'))
            self.assertNotEqual(first,send.call_args.args[1])
            self.assertNotIn('أنا سراج',first)
            bot.on_message(msg('كيف حال الجميع اليوم؟'))
            self.assertEqual(send.call_count,2)
            ai.assert_not_called()

    def test_authority_uses_chat_role_and_other_members_still_answer(self):
        with patch.object(bot,'ACTIVITY_ADMIN',{}), patch.object(bot,'tg',return_value={'ok':True,'result':{'status':'member'}}) as tg:
            self.assertFalse(bot.activity_allowed(-90,bot.OWNER_ID,msg('سراج سؤال',bot.OWNER_ID)))
            tg.assert_called_once_with('getChatMember',chat_id=-90,user_id=bot.OWNER_ID)
        with patch.multiple(bot, remember_all=lambda *a:None,count_msg=lambda *a:None,moderate=lambda *a:False,
                            allowed=lambda *a:True,activity_allowed=lambda *a:False,is_admin=lambda *a:False), \
                patch.object(bot,'send') as send, patch.object(bot,'tg',return_value={'ok':True}) as telegram:
            for what in ('سراج سؤال','سراج مسابقة 5','سراج فزورة'):
                bot.on_message(msg(what))
            self.assertTrue(all('للمشرفين' in x.args[1] for x in send.call_args_list))
            self.assertFalse(any(x.args[0]=='sendPoll' for x in telegram.call_args_list))
            state = {'alts':['الحفره'],'exp':10**12}
            with patch.object(bot,'RIDDLE_ST',{-90:state}), patch.object(bot,'add_points') as add:
                bot.on_message(msg('الحفرة'))
                add.assert_called_once()
