"""Personalized plain-text replies run through the real inbound and send handlers."""
import os
import time
import unittest
from contextlib import ExitStack
from collections import OrderedDict
from unittest.mock import patch

os.environ.setdefault('BOT_TOKEN', 'offline-test')
import bot


class AdminRespectRouting(unittest.TestCase):
    chat=-710
    uid=59

    def setUp(self):
        stack=ExitStack(); self.addCleanup(stack.close)
        self.sent=[]
        self.lookups=[]
        self.status='administrator'
        self.profile={'id':self.uid,'first_name':'محمد','last_name':'علي','is_bot':False}
        self.on_lookup=None
        def telegram(method, **kw):
            if method=='getChatMember':
                self.lookups.append(kw)
                if self.on_lookup: self.on_lookup()
                if self.status is None: return {'ok':False}
                return {'ok':True,'result':{'status':self.status,'user':self.profile}}
            if method=='sendMessage' and not bot._ordinary_reply_paused(method, kw['chat_id']): self.sent.append(kw)
            return {'ok':True}
        for name, value in dict(tg=telegram, CONTESTS={}, CONTEST_WINDOWS=OrderedDict(),
                                BOT_USERNAME='SIRAJ_OFFLINE', BOT_ID=876, ADMIN_RESPECT_LAST=OrderedDict(),
                                bare_name_greeting=lambda c:'معك، تفضّل.', OWNER_ID=bot.VERIFIED_DEVELOPER_ID,
                                NEWS_RE=bot.re.compile('never-matches-fixture'),
                                ai_reply=lambda *a,**k:'هاي هي الإجابة.', is_met=lambda *a:True,
                                gender_of=lambda *a:'', load_hist=lambda *a:[], ucmd=lambda *a:None,
                                remember_all=lambda *a:None, count_msg=lambda *a:None, moderate=lambda *a:False,
                                is_admin=lambda *a:False, allowed=lambda *a:True).items():
            stack.enter_context(patch.object(bot,name,value))
        stack.enter_context(patch.object(bot.time,'sleep',return_value=None))

    def message(self,text='سراج',**kw):
        return {'chat':{'id':self.chat,'type':'supergroup'},'message_id':10,'text':text,
                'from':{'id':self.uid,'first_name':'اسم قديم', 'is_bot':False},**kw}

    def last_text(self): return self.sent[-1]['text']

    def test_bare_name_uses_newest_verified_profile_and_varies(self):
        bot.on_message(self.message())
        self.assertIn('محمد علي',self.last_text())
        self.assertNotIn('اسم قديم',self.last_text())
        self.assertEqual(self.lookups,[{'chat_id':self.chat, 'user_id':self.uid,'request_timeout':2.5}])
        first=self.last_text()
        bot.on_message(self.message())
        self.assertNotEqual(self.last_text(),first)
        self.assertNotIn('parse_mode',self.sent[-1])
        self.profile.update(first_name='محمود',last_name='')
        bot.on_message(self.message())
        self.assertIn('محمود',self.last_text()); self.assertNotIn('محمد',self.last_text())

    def test_body_keeps_answer_and_drops_duplicate_first_greeting(self):
        with patch.object(bot,'is_met',return_value=False), patch.object(bot,'uset'), patch.object(bot,'MET',set()):
            bot.on_message(self.message('سراج كيف أزرع الريحان؟'))
        self.assertIn('محمد علي',self.last_text()); self.assertIn('هاي هي الإجابة.',self.last_text())
        self.assertNotIn('أهلاً يا اسم',self.last_text())
        self.assertEqual(len(self.sent),1)

    def test_owner_group_and_dm_stay_unchanged(self):
        for c in ({'id':self.chat,'type':'supergroup'},{'id':bot.OWNER_ID,'type':'private'}):
            m=self.message(); m['chat']=c; m['from']['id']=bot.OWNER_ID
            bot.on_message(m)
            self.assertEqual(self.last_text(),bot.OWNER_GREETING)
        self.assertFalse(self.lookups)

    def test_anonymous_or_channel_sender_is_not_named_or_verified_as_person(self):
        m=self.message(sender_chat={'id':self.chat,'title':'محمد علي'})
        m['from']={'id':1087968824,'is_bot':True,'first_name':'Group'}
        bot.on_message(m)
        self.assertEqual(self.last_text(),'معك، تفضّل.')
        self.assertFalse(self.lookups)

    def test_demotion_unknown_membership_and_spoofed_identity_fail_closed(self):
        with patch.object(bot,'is_admin',return_value=True):  # legacy cache can be stale
            for status in ('member','restricted',None):
                self.status=status
                m=self.message(); m['from']['first_name']='محمد علي'
                bot.on_message(m)
                self.assertEqual(self.last_text(),'معك، تفضّل.')
        self.status='administrator'; self.profile['id']=self.uid+1
        bot.on_message(self.message())
        self.assertEqual(self.last_text(),'معك، تفضّل.')

    def test_confirmed_creator_with_unsafe_display_name_gets_generic_respect_only(self):
        self.status='creator'; self.profile['first_name']='محمد\u202e @everyone https://x.test\n<b>'
        bot.on_message(self.message())
        for unsafe in ('202e','\u202e','@everyone','https','<b>','علي','محمد'):
            self.assertNotIn(unsafe,self.last_text())
        self.assertIn('أنا معك',self.last_text())
        self.assertNotEqual(self.last_text(),'معك، تفضّل.')

    def test_new_honorific_does_not_infer_from_name_or_legacy_gender(self):
        self.profile['first_name']='أم محمود'
        with patch.object(bot,'gender_of',return_value='f'), patch.object(bot,'GENDER',{self.uid:'f'}):
            bot.on_message(self.message())
        self.assertIn('أم محمود',self.last_text())
        for term in ('مشرفتنا','مشرفنا','تفضّلي','تفضّل'):
            self.assertNotIn(term,self.last_text())

    def test_self_choice_feminine_masculine_and_neutral_are_group_scoped(self):
        store={}
        def datastore(command,key,*args,**kw):
            if command=='SET': store[key]=args[0]; return 'OK'
            if command=='DEL': return int(store.pop(key,None) is not None)
            if command=='GET': return store.get(key)
            raise AssertionError(command)
        key=f'siraj:admin-form:{self.chat}:{self.uid}'
        with patch.object(bot,'ucmd',side_effect=datastore) as db:
            bot.on_message(self.message('سراج صيغة المشرف مؤنث'))
            self.assertEqual(store,{key:'f'})
            self.assertIn('المؤنّث',self.last_text())
            bot.on_message(self.message())
            self.assertIn('مشرفتنا الغالية',self.last_text())
            self.assertIn('تفضّلي',self.last_text())
            msg=self.message(); msg['chat']['id']=-877
            bot.on_message(msg)
            self.assertNotIn('مشرفتنا',self.last_text())
            bot.on_message(self.message('سراج صيغة المشرف مذكر'))
            self.assertEqual(store,{key:'m'})
            bot.on_message(self.message())
            self.assertIn('مشرفنا الغالي',self.last_text())
            bot.on_message(self.message('سراج صيغة المشرف محايدة'))
            self.assertFalse(store)
            bot.on_message(self.message())
            self.assertNotIn('مشرفنا',self.last_text())
            self.assertEqual(len(self.lookups),7)
            self.assertTrue(all(c.kwargs.get('checked') for c in db.call_args_list))

    def test_unverified_sender_cannot_set_form_and_datastore_failure_is_not_success(self):
        self.status='member'
        with patch.object(bot,'ucmd') as db:
            bot.on_message(self.message('سراج صيغة المشرف مؤنث'))
            db.assert_not_called()
        self.assertNotIn('تم.', self.last_text())
        self.status='administrator'
        with patch.object(bot,'ucmd',side_effect=RuntimeError):
            bot.on_message(self.message('سراج صيغة المشرف مؤنث'))
            self.assertIn('ما قدرت أتأكد',self.last_text())
            bot.on_message(self.message())
            self.assertNotIn('مشرفتنا',self.last_text())

    def test_no_unsolicited_named_or_forwarded_reply(self):
        bot.on_message(self.message('صباح الخير'))
        self.assertFalse(self.sent)
        bot.on_message(self.message('سراج',forward_origin={'type':'user'}))
        self.assertEqual(self.last_text(),'معك، تفضّل.')
        self.assertFalse(self.lookups)

    def test_reply_to_bot_or_exact_username_counts_as_direct_address(self):
        bot.on_message(self.message('كيف أزرع الريحان؟',reply_to_message={'from':{'id':bot.BOT_ID}}))
        self.assertIn('محمد علي',self.last_text())
        bot.on_message(self.message('@SIRAJ_OFFLINE كيف أزرع الريحان؟'))
        self.assertIn('محمد علي',self.last_text())
        before=len(self.lookups)
        bot.on_message(self.message('المسرّاجسرج سرsirajxy لمبة؟'))
        self.assertEqual(len(self.lookups),before)

    def test_private_reply_to_non_owner_preserves_old_copy(self):
        m=self.message('سراج كيف أزرع الريحان؟'); m['chat']={'id':self.uid,'type':'private'}
        bot.on_message(m)
        self.assertEqual(self.last_text(),'هاي هي الإجابة.')
        self.assertFalse(self.lookups)

    def test_contest_and_closed_window_both_block_personalized_responses(self):
        now=int(time.time()); bot.CONTESTS[self.chat]={}
        bot.on_message(self.message())
        del bot.CONTESTS[self.chat]; bot.CONTEST_WINDOWS[(now,self.chat,now-10)]=None
        bot.on_message(self.message(date=now-2))
        self.assertFalse(self.sent); self.assertFalse(self.lookups)

    def test_contest_starts_during_role_check_still_suppresses_send(self):
        self.on_lookup=lambda:bot.CONTESTS.update({self.chat:{}})
        bot.on_message(self.message())
        self.assertEqual(len(self.lookups),1); self.assertFalse(self.sent)

    def test_context_does_not_leak_to_followup_or_unrelated_text(self):
        start=bot._reply_to_addressed_message
        def wrapped(m,t,q):
            bot.send(self.chat,'إعلان عادي بدون رد على الرسالة.')
            bot.send(self.chat,'رد على رسالة ثانية.',11)
            start(m,t,q)
            bot.send(self.chat,'تكملة عادية.',10)
        with patch.object(bot,'_reply_to_addressed_message',side_effect=wrapped):
            bot.on_message(self.message())
        self.assertEqual(len(self.lookups),1)
        self.assertIn('محمد علي',self.sent[2]['text'])
        self.assertNotIn('محمد علي','\n'.join(row['text'] for row in self.sent[:2]+self.sent[3:]))
        self.assertIsNone(getattr(bot.TLS,'admin_reply_context',None))
