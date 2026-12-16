import os
import unittest
from unittest.mock import Mock, patch
os.environ.setdefault('BOT_TOKEN','offline-test')
import bot
from test_topic_contests import message, sandbox


class QuizAccuracy(unittest.TestCase):
    def test_correctness_outranks_five_speed_bonuses(self):
        chat = -701
        state = {'fast': {}, 'scores': {}, 'names': {}, 'stop': False, 'total': 10}
        people = {1:'عمّ محمود', 2:'أبو عدي', 3:'زيد-علي', 4:'رانيا & ريم', 5:'ليلى', 6:'خارج القائمة'}
        with patch.object(bot, 'CONTESTS', {chat: state}), patch.object(bot, 'POLLS', {}), \
                patch.object(bot, 'add_points'), patch.object(bot, 'add_team_points'), patch.object(bot, 'get_points', return_value=0), \
                patch.object(bot, 'send_winner_celebration', return_value={}) as win:
            for j in range(10):
                pid=str(j)
                bot.POLLS[pid]={'chat':chat, 'ci':2, 'first':False}
                votes = [3, 1, 2, 4, 5, 6] if j < 5 else [2, 1, 3, 4, 5, 6]
                for person in votes:
                    valid = j < {1:10,2:9,3:8,4:7,5:6,6:5}[person]
                    ballot={'poll_id':pid, 'user':{'id':person,'first_name':people[person]}, 'option_ids':[2] if valid else [1]}
                    bot.on_poll_answer(dict(ballot, option_ids=[1,2]))  # invalid multi-select
                    bot.on_poll_answer(ballot)
                    bot.on_poll_answer(ballot)  # duplicated delivery
            self.assertEqual(state['correct'], {1:10,2:9,3:8,4:7,5:6,6:5})
            self.assertEqual(state['fast'][3], 5)
            self.assertLess(state['scores'][1], state['scores'][3])
            bot.finish_contest(chat)
            _, uid, name, correct, questions, caption = win.call_args.args
            self.assertEqual((uid,name,correct,questions),(1,'عمّ محمود',10,10))
            self.assertEqual([caption.index(f'tg://user?id={n}') for n in range(1,6)], sorted(caption.index(f'tg://user?id={n}') for n in range(1,6)))
            self.assertNotIn('خارج القائمة', caption)
            self.assertIn('رانيا &amp; ريم',caption)
            self.assertIn('زيد-علي',caption)

    def test_tie_is_shared_not_decided_by_speed(self):
        c={'correct':{10:8,11:8,12:7},'scores':{10:8,11:13,12:9},'names':{10:'سلمى',11:'ليلى',12:'سامي'},'fast':{11:5},'total':10}
        with patch.object(bot,'CONTESTS',{-701:c}), patch.object(bot,'send_html',return_value={}) as send, \
                patch.object(bot,'send_winner_celebration') as exclusive:
            bot.finish_contest(-701)
        exclusive.assert_not_called()
        caption=send.call_args.args[1]
        self.assertEqual(caption.count('المركز الأول:'),2)
        self.assertIn('المركز الثالث:',caption)

    def test_geography_quick_not_mixed_or_seven_round(self):
        terms = ['بدنا سؤال بالجغرافيا', 'سراج اريد سؤال في الجغرافيا', 'سراج سؤال واحد عن عواصم الدول']
        with sandbox(), patch.object(bot,'CONTESTS',{}), patch.object(bot,'POLLS',{}), \
                patch.object(bot,'contest_start') as contest, patch.object(bot,'QUESTION_ROTATION') as rotation, \
                patch.object(bot,'tg',return_value={'ok':True,'result':{'poll':{'id':'geo'}}}) as tg:
            row=bot.QB.CATS['جغرافيا'][0]; rotation.choose.return_value=[row]
            for text in terms:
                tg.reset_mock(); rotation.reset_mock()
                bot.on_message(message(text))
                contest.assert_not_called()
                rotation.choose.assert_called_once_with(-701,bot.QB.CATS['جغرافيا'],categories=None)
                self.assertTrue(tg.call_args.kwargs['hide_results_until_closes'])
                self.assertIn('جغرافيا',tg.call_args.kwargs['question'])
                self.assertEqual(tg.call_count,1)

    def test_followup_geography_cards_have_expected_directions(self):
        from quiz_topics import FOLLOWUP_QUESTIONS
        directions=['الجنوب','الغرب','الشمال','الشرق']
        diagonals=['الشمال الشرقي','الشمال الغربي','الجنوب الشرقي','الجنوب الغربي']
        self.assertEqual(len(FOLLOWUP_QUESTIONS),24)
        self.assertEqual(len({row[0] for _,row,_ in FOLLOWUP_QUESTIONS}),24)
        for i in range(12):
            for entry, expected in zip(FOLLOWUP_QUESTIONS[2*i:2*i+2], (directions[i%4], diagonals[i%4])):
                category,(question,choices,answer),note=entry
                self.assertEqual(category,'جغرافيا')
                self.assertEqual(len(set(choices)),4)
                self.assertEqual(choices[answer],expected)
                self.assertIn((question,choices,answer),bot.QB.CATS[category])
                self.assertIn(expected,note)

    def test_developer_display_name_spoof_does_not_get_owner_greeting(self):
        with sandbox(), patch.object(bot,'CONTESTS',{}), patch.object(bot,'DEVELOPER_JOINED',bot.OrderedDict()), patch.object(bot,'send') as send:
            real=bot.VERIFIED_DEVELOPER_ID
            fake=message('سراج',uid=999); fake['from']['first_name']='أبو عدي'
            bot.on_message(fake)
            self.assertNotIn('مطوّري',send.call_args.args[1]); send.reset_mock()
            bot.on_message(message('سراج',uid=real)); self.assertEqual(send.call_args.args[1],bot.OWNER_GREETING)
            send.reset_mock()
            bot.on_message(message('',new_chat_members=[{'id':999,'first_name':'أبو عدي'}]))
            send.assert_not_called()
            bot.on_message(message('',new_chat_members=[{'id':real,'first_name':'مختلف'}]))
            self.assertEqual(send.call_args.args[1],bot.OWNER_JOIN_GREETING)
            send.reset_mock()
            bot.on_message(message('',new_chat_members=[{'id':real}]))
            send.assert_not_called()
            bot.CONTESTS[-702]={'stop':False}
            bot.on_message(message('',chat=-702,new_chat_members=[{'id':real}]))
            send.assert_not_called()
