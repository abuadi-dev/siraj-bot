import os
import unittest
from unittest.mock import patch
os.environ.setdefault('BOT_TOKEN','offline-test')
import bot
import start_guide

class StartGuide(unittest.TestCase):
    def test_existing_start_payload_keeps_welcome_and_add_group_link(self):
        with patch.object(bot,'send',return_value={'ok':True}) as send, patch.object(bot,'BOT_USERNAME','SERAG2029_BOT'), patch.object(bot,'allowed',return_value=True), patch.object(bot,'is_known_user',return_value=True):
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

    def test_first_private_start_shows_channel_gate_then_confirm_opens_guide(self):
        user={'id':10}
        with patch.object(bot,'send',return_value={'ok':True}) as send, patch.object(bot,'is_known_user',return_value=False), patch.object(bot,'CHANNEL','SERAG2029'):
            bot.on_message({'message_id':3,'chat':{'id':10,'type':'private'},'from':user,'text':'/start'})
            self.assertIn('قناة تحديثات سراج',send.call_args.args[1])
            rows=send.call_args.kwargs['markup']['inline_keyboard']
            self.assertEqual(rows[0][0]['url'],'https://t.me/SERAG2029')
            self.assertEqual(rows[1][0]['callback_data'],'sub:confirm')
        cq={'id':'c1','data':'sub:confirm','from':user,'message':{'message_id':5,'date':1,'chat':{'id':10,'type':'private'}}}
        calls=[]
        def fake_tg(method,**kw):
            calls.append(method)
            if method=='getChatMember': return {'ok':True,'result':{'status':'member'}}
            return {'ok':True}
        with patch.object(bot,'tg',side_effect=fake_tg), patch.object(bot,'ucmd',return_value=1) as ucmd, patch.object(bot,'is_known_user',return_value=False):
            self.assertTrue(bot.sub_callback(cq))
            self.assertEqual(ucmd.call_args.args[:2],('HSET','siraj:pu:10'))
            self.assertEqual(calls,['getChatMember','answerCallbackQuery','editMessageText'])

    def test_gate_confirm_requires_real_membership_and_private_context(self):
        user={'id':10}
        def cq(chat=10,uid=10,typ='private',data='sub:confirm'):
            return {'id':'c1','data':data,'from':{'id':uid},'message':{'message_id':5,'date':1,'chat':{'id':chat,'type':typ}}}
        with patch.object(bot,'tg',return_value={'ok':True,'result':{'status':'left'}}) as tg, patch.object(bot,'ucmd') as ucmd, patch.object(bot,'CHANNEL','SERAG2029'):
            bot.sub_callback(cq())
            self.assertEqual(tg.call_args.args[0],'answerCallbackQuery')
            self.assertIn('لسا ما ظهر اشتراكك',tg.call_args.kwargs['text'])
            ucmd.assert_not_called()
        with patch.object(bot,'tg',return_value={'ok':False,'description':'Bad Request: member list is inaccessible'}) as tg, patch.object(bot,'ucmd') as ucmd, patch.object(bot,'CHANNEL','SERAG2029'):
            bot.sub_callback(cq())
            self.assertEqual(tg.call_args.args[0],'answerCallbackQuery')
            self.assertIn('ما قدرت أتحقق',tg.call_args.kwargs['text'])
            ucmd.assert_not_called()
        def slow(method,**kw):
            if method=='getChatMember': raise TimeoutError('slow')
            return {'ok':True}
        with patch.object(bot,'tg',side_effect=slow) as tg, patch.object(bot,'CHANNEL','SERAG2029'):
            bot.sub_callback(cq())
            self.assertIn('ما قدرت أتحقق',tg.call_args.kwargs['text'])
        with patch.object(bot,'tg',return_value={'ok':True,'result':{'status':'restricted','is_member':True}}) as tg, patch.object(bot,'ucmd',return_value=1), patch.object(bot,'CHANNEL','SERAG2029'):
            bot.sub_callback(cq())
            self.assertEqual([c.args[0] for c in tg.call_args_list],['getChatMember','answerCallbackQuery','editMessageText'])
        with patch.object(bot,'tg',return_value={'ok':True}) as tg:
            for bad in (cq(chat=-5,uid=10,typ='supergroup'),cq(chat=10,uid=11),cq(data='sub:other')):
                bot.sub_callback(bad)
            self.assertTrue(all(c.args[0]=='answerCallbackQuery' for c in tg.call_args_list))

    def test_owner_and_known_users_skip_gate_and_storage_outage_fails_open(self):
        with patch.object(bot,'send',return_value={'ok':True}) as send, patch.object(bot,'BOT_USERNAME','SERAG2029_BOT'):
            bot.on_message({'message_id':3,'chat':{'id':bot.OWNER_ID,'type':'private'},'from':{'id':bot.OWNER_ID},'text':'/start'})
            self.assertIn('دليل الميزات',send.call_args.args[1])
        with patch.object(bot,'ucmd',side_effect=RuntimeError('down')):
            self.assertTrue(bot.is_known_user(10))
