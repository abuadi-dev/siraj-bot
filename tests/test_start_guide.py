import os
import unittest
from unittest.mock import patch
os.environ.setdefault('BOT_TOKEN','offline-test')
import bot
import start_guide

class StartGuide(unittest.TestCase):
    def test_existing_start_payload_keeps_welcome_and_add_group_link(self):
        with patch.object(bot,'send',return_value={'ok':True}) as send, patch.object(bot,'BOT_USERNAME','SERAG2029_BOT'), patch.object(bot,'allowed',return_value=True):
            for content in ('/start','/start entry_tag','/start@SERAG2029_BOT entry_tag'):
                bot.on_message({'message_id':3,'chat':{'id':10,'type':'private'},'from':{'id':10},'text':content})
                rows=send.call_args.kwargs['markup']['inline_keyboard']
                self.assertEqual(rows[-1][0]['url'],'https://t.me/SERAG2029_BOT?startgroup=true')
                self.assertNotIn('guide:owner',str(rows))

    def test_server_rechecks_owner_and_private_context_on_every_tap(self):
        def tap(chat, uid, typ, date=1):
            bot.on_callback({'id':'c1','data':'guide:owner','from':{'id':uid},'message':{'message_id':1,'date':date,'chat':{'id':chat,'type':typ}}})
        owner=bot.OWNER_ID
        with patch.object(bot,'tg',return_value={'ok':True}) as tg, patch.object(bot,'duel_callback') as duel:
            for chat,uid,typ,date in ((2,2,'private',1),(-2,owner,'supergroup',1),(owner,owner,'private',0),(owner,2,'private',1)):
                tap(chat,uid,typ,date)
            self.assertTrue(all(c.args[0]=='answerCallbackQuery' for c in tg.call_args_list))
            tap(owner,owner,'private')
            self.assertEqual(tg.call_args.args[0],'editMessageText')
            self.assertIn('/quizstats',tg.call_args.kwargs['text'])
            duel.assert_not_called()

    def test_navigation_only_edits_in_place_and_limits_button_width(self):
        with patch.object(bot,'tg',return_value={'ok':True}) as tg:
            for key in list(start_guide.PAGES)+['home']:
                msg={'message_id':17,'date':1,'chat':{'id':bot.OWNER_ID,'type':'private'}}
                self.assertTrue(bot.guide_callback({'id':'c1','data':'guide:'+key,'from':{'id':bot.OWNER_ID},'message':msg}))
                text, rows=start_guide.page(key,'SERAG2029_BOT',owner=True)
                self.assertLess(len(text), 900)
                self.assertTrue(all(len(row)==1 and len(row[0]['text'])<=31 for row in rows))
                self.assertTrue(all(len(row[0].get('callback_data','').encode())<=64 for row in rows))
            self.assertEqual({c.args[0] for c in tg.call_args_list},{'answerCallbackQuery','editMessageText'})
            with patch.object(bot,'duel_callback',return_value=True) as duel:
                bot.on_callback({'id':'x','data':'qd:a:test'})
                duel.assert_called_once()

    def test_setup_only_explains_permissions_and_preserves_plain_add_link(self):
        text, rows = start_guide.page('setup','SERAG2029_BOT')
        self.assertIn('لازم تكون عندك صلاحية تعيين مشرف',text)
        self.assertIn('ما تعطيه صلاحية إضافة مشرفين',text)
        self.assertEqual(rows[0][0]['url'],'https://t.me/SERAG2029_BOT?startgroup=true')
        self.assertNotIn('&admin=',rows[0][0]['url'])
        with patch.object(bot,'tg',return_value={'ok':True}) as tg:
            user={'id':2}
            bot.guide_callback({'id':'c1','data':'guide:setup','from':user,'message':{'message_id':1,'date':1,'chat':{'id':2,'type':'private'}}})
            self.assertEqual([c.args[0] for c in tg.call_args_list],['answerCallbackQuery','editMessageText'])
