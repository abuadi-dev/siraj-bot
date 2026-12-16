"""Router, scoring and bank checks without connecting to Telegram or Redis."""
import os
import re
import unittest
from collections import Counter
from contextlib import ExitStack
from unittest.mock import Mock, patch

os.environ.setdefault('BOT_TOKEN', 'offline-test')
import bot
from quiz_topics import TOPIC_QUESTIONS


def message(text, chat=-701, uid=77, **fields):
    return {'message_id': 10, 'chat': {'id': chat, 'type': 'supergroup'},
            'from': {'id': uid, 'first_name': 'نور'}, 'text': text, **fields}


def sandbox(**extra):
    ctx = ExitStack()
    common = {'remember_all': Mock(), 'count_msg': Mock(), 'moderate': Mock(return_value=False),
              'allowed': Mock(return_value=True), 'check_open_answer': Mock(return_value=False),
              'is_admin': Mock(return_value=False), 'activity_allowed': Mock(return_value=True),
              'is_met': Mock(return_value=True), 'tg': Mock(side_effect=AssertionError('unexpected Telegram call')), 'BOT_USERNAME': 'sirajtest', 'BOT_ID': 2323}
    ctx.enter_context(patch.multiple(bot, **(common | extra)))
    return ctx


class TopicContests(unittest.TestCase):
    def test_all_natural_examples(self):
        cases = [
            ('سراج اريد مسابقه', 7, None), ('سراج مسابقه عشوائية', 7, None),
            ('يا سراج بدي مسابقة عشوائية من ٦ أسئلة', 6, None),
            ('سراج مسابقة منوعات تكون من ستة أسئلة', 6, None),
            ('سراج اريد مسابقه في الحساب تكون من خمسة اسئلة', 5, 'رياضيات'),
            ('@sirajtest مسابقة بالسيارات ١٠', 10, 'سيارات'),
            ('سراج مسابقة مدن', 7, 'مدن'), ('سراج مسابقة في الجغرافيا', 7, 'جغرافيا'),
            ('سراج مسابقة في العمر', 7, 'عمر'), ('سراج مسابقة في الحياة', 7, 'حياة'),
            ('سراج مسابقة جماد', 7, 'جماد'), ('سراج مسابقة بالأشياء', 7, 'أشياء'),
            ('سراج مسابقه في المنازل', 7, 'منازل'), ('سراج مسابقة رياضية من 5 أسئلة', 5, 'رياضة'),
            ('سراج مسابقة طب من عشرة أسئلة', 10, 'طب'), ('سراج مسابقة طبية سبعة أسئلة', 7, 'طب'),
            ('سراج مسابقة مدن فلسطين 5', 5, 'فلسطين'),
            ('سراج مسابقة ديربي الكورة', 7, 'ديربي الكورة'),
            ('سراج مسابقة دينية 8', 8, 'دين'),
            ('سراج مسابقة 2', 3, None), ('سراج مسابقة 150', 20, None),
        ]
        with sandbox(), patch.object(bot, 'CONTESTS', {}), patch.object(bot, 'contest_start') as start:
            for text, n, cat in cases:
                with self.subTest(text=text):
                    start.reset_mock()
                    bot.on_message(message(text))
                    start.assert_called_once_with(-701, 10, n, cat)

    def test_role_and_unknown_topic_do_not_launch_quiz(self):
        with sandbox(activity_allowed=Mock(return_value=False)), patch.object(bot, 'contest_start') as start, \
                patch.object(bot, 'send') as send:
            bot.on_message(message('سراج أريد مسابقة سيارات 6'))
            self.assertIn('للمشرفين', send.call_args.args[1])
            start.assert_not_called()
        with sandbox(), patch.object(bot, 'contest_start') as start, patch.object(bot, 'send') as send:
            bot.on_message(message('سراج بدي مسابقة سيرك 6'))
            self.assertIn('ما عرفت نوع المسابقة', send.call_args.args[1])
            start.assert_not_called()

    def test_silence_and_scope_and_fresh_message_after_end(self):
        cases = [message('يا سراج'), message('@sirajtest شو الأخبار؟'), message('سراج نكتة'),
                 message('سراج مسابقة طب 5'), message('سراج أوامر'), message('سراج صورة جاهزة'),
                 message('سراج عيد السؤال'), message('سراج قصة', uid=bot.OWNER_ID),
                 message('رد عادي', reply_to_message={'from': {'id': 2323}}),
                 message('', caption='سراج كيفك؟')]
        with sandbox(), patch.object(bot, 'CONTESTS', {-701: {'stop': False}}), \
                patch.object(bot, 'send') as send, patch.object(bot, 'tg') as telegram, \
                patch.object(bot, 'ai_reply') as ai:
            for m in cases: bot.on_message(m)
            send.assert_not_called(); telegram.assert_not_called(); ai.assert_not_called()
            bot.on_message(message('سراج', chat=-702))
            send.assert_called_once(); self.assertEqual(send.call_args.args[0], -702)
            send.reset_mock()
            bot.CONTESTS.clear()
            send.assert_not_called()  # there is no deferred-reply queue
            bot.on_message(message('سراج'))
            send.assert_called_once(); self.assertEqual(send.call_args.args[0], -701)

    def test_poll_route_still_scores_and_rejects_duplicate(self):
        state = {'stop': False, 'fast': {}, 'scores': {}, 'names': {}}
        entry = {'ci': 1, 'chat': -701, 'first': False}
        def vote(uid, option):
            bot._handle({'poll_answer': {'poll_id': 'A', 'user': {'id': uid, 'first_name': 'نور'}, 'option_ids': [option]}})
        with sandbox(), patch.object(bot,'CONTESTS',{-701: state}), patch.object(bot,'POLLS',{'A': entry}), \
                patch.object(bot,'add_points') as add, patch.object(bot,'add_team_points') as team, \
                patch.object(bot,'send') as send:
            bot.on_message(message('يا سراج'))
            vote(77, 0); vote(77, 1); vote(77, 1); vote(78, 1)
            self.assertEqual(state['scores'], {77: 2, 78: 1})
            self.assertEqual(add.call_count, 2); self.assertEqual(team.call_count, 2); send.assert_not_called()

    def test_authorized_exact_stop_only(self):
        with sandbox(), patch.object(bot, 'CONTESTS', {-701: {'stop': False}}), patch.object(bot, 'send') as send:
            bot.on_message(message('سراج مسابقة خلص؟'))
            self.assertFalse(bot.CONTESTS[-701]['stop'])
            with patch.object(bot, 'activity_allowed', return_value=False): bot.on_message(message('سراج وقف المسابقة'))
            send.assert_not_called()
            self.assertFalse(bot.CONTESTS[-701]['stop'])
            bot.on_message(message('يا سراج، أوقف المسابقة.'))
            self.assertTrue(bot.CONTESTS[-701]['stop']); send.assert_called_once()
            bot.on_message(message('سراج وقف المسابقة')); send.assert_called_once()

    def test_reactive_moderation_is_silent_but_removal_remains(self):
        with patch.object(bot, 'CONTESTS', {-701: {'stop': False}}), patch.object(bot, 'BOT_USERNAME', 'sirajtest'), \
                patch.object(bot, 'is_admin', return_value=False), patch.object(bot, 'spam_msg', return_value=False), \
                patch.object(bot, 'is_profane', return_value=True), patch.object(bot, 'tg', return_value={'ok': True}) as tg, \
                patch.object(bot, 'send') as send:
            self.assertTrue(bot.moderate(message('يا سراج مع عبارة مخالفة')))
            tg.assert_called_once_with('deleteMessage', chat_id=-701, message_id=10)
            send.assert_not_called()

    def test_inflight_ordinary_reply_rechecked_before_network_send(self):
        with patch.object(bot, 'CONTESTS', {}), patch.object(bot, 'SEND_GATE') as gate, \
                patch.object(bot.TLS, 'ordinary_reply_chat', -701, create=True):
            gate.wait.side_effect = lambda chat: bot.CONTESTS.setdefault(chat, {'stop': False})
            wire = Mock()
            self.assertTrue(bot._telegram_result('sendMessage', -701, wire)['suppressed'])
            self.assertTrue(bot._telegram_result('sendChatAction', -701, wire)['suppressed'])
            wire.assert_not_called()
        with patch.object(bot, 'CONTESTS', {-701: {}}), patch.object(bot, 'SEND_GATE'):
            wire = Mock(); wire.return_value.json.return_value = {'ok': True}
            self.assertTrue(bot._telegram_result('sendPoll', -701, wire)['ok']); wire.assert_called_once()

    def test_all_reference_and_followup_terms_are_distinct_and_route_to_promised_bank(self):
        from quiz_aliases import TOPIC_ALIASES
        pairs = [(alias, None if pack == 'منوعات' else pack) for pack, words in TOPIC_ALIASES.items()
                 for alias in words.split('|')]
        self.assertEqual(len(pairs), 280)
        self.assertEqual(len({bot._qn(term) for term, _ in pairs}), 280)
        self.assertEqual(set(bot.QB.CATS), {pack for _, pack in pairs if pack})
        self.assertTrue(all(len(bank) >= 20 for bank in bot.QB.CATS.values()))
        with sandbox(), patch.object(bot, 'CONTESTS', {}), patch.object(bot, 'contest_start') as start:
            for term, pack in pairs:
                with self.subTest(term=term):
                    start.reset_mock()
                    bot.on_message(message('سراج أريد مسابقة ' + term + ' ٥'))
                    start.assert_called_once_with(-701, 10, 5, pack)

    def test_delayed_ingress_contest_boundary(self):
        from collections import OrderedDict
        chat = -701
        state = {'quiet_start': 100, 'stop': False}
        executor = Mock()
        with sandbox(), patch.object(bot, 'CONTESTS', {chat: state}),                 patch.object(bot, 'CONTEST_WINDOWS', OrderedDict()), patch.object(bot.time, 'time', return_value=160),                 patch.object(bot, 'WEBHOOK_WORKERS', executor), patch.object(bot, 'send') as send,                 patch.object(bot, 'gs_set'), patch.object(bot, 'is_dup', return_value=False):
            # It was received during the contest. A backed-up worker only gets it after finish.
            self.assertTrue(bot.queue_update({'update_id': 1, 'message': message('سراج')}))
            pending = executor.submit.call_args.args[0]
            bot._finish_contest_state(chat)
            pending()
            send.assert_not_called()
            bot.check_open_answer.assert_not_called()
            with patch.object(bot.time, 'time', return_value=162):
                bot.check_open_answer.reset_mock()
                bot._handle({'message': message('سراج', date=130)})  # late provider delivery
                bot._handle({'message': message('سراج', date=160)})  # overlapping wall-clock second
                send.assert_not_called()
                bot.check_open_answer.assert_not_called()  # not a response to a new riddle either
                bot._handle({'message': message('سراج', date=161)})
                send.assert_called_once()
                bot._handle({'message': message('سراج', date=130, chat=-702)})
                self.assertEqual(send.call_count, 2)
            self.assertEqual(bot.WEBHOOK_QUEUED, 0)

    def test_real_contest_loop_with_inbound_calls_and_scores(self):
        chat = -701
        sent, messages, poll_state = [], [], {}
        clock = [0]
        med = bot.QB.CATS['طب']
        rotation = Mock()
        rotation.choose.side_effect = lambda group, bank, n, categories: list(bank[:n])

        def fake_tg(method, **kw):
            if method != 'sendPoll': raise AssertionError(method)
            pid = str(len(sent) + 1)
            sent.append((clock[0], kw))
            poll_state.update(pid=pid, due=clock[0]+1, option=kw['correct_option_ids'][0])
            return {'ok': True, 'result': {'poll': {'id': pid}}}

        def fake_sleep(seconds):
            clock[0] += seconds
            if poll_state.get('due') != clock[0]: return
            bot._handle({'message': message('يا سراج قول نكتة')})
            bot._handle({'poll_answer': {'poll_id': poll_state['pid'], 'user': {'id': 77},
                                        'option_ids': [poll_state['option']]}})

        def save_result(group):
            self.assertEqual(group, chat)
            self.assertEqual(bot.CONTESTS[chat]['scores'], {77: 10})

        def sync_thread(*, target, args, daemon): return Mock(start=lambda: target(*args))
        with sandbox(), patch.object(bot, 'CONTESTS', {}), patch.object(bot, 'POLLS', {}),                 patch.object(bot, 'QUESTION_ROTATION', rotation), patch.object(bot, 'tg', side_effect=fake_tg),                 patch.object(bot, 'send', side_effect=lambda *args: messages.append(args)),                 patch.object(bot, 'finish_contest', side_effect=save_result) as finish,                 patch.object(bot, 'add_points') as add, patch.object(bot, 'add_team_points'),                 patch.object(bot, 'remember_last_closed') as remember,                 patch.object(bot.threading, 'Thread', side_effect=sync_thread),                 patch.object(bot.time, 'sleep', side_effect=fake_sleep),                 patch.object(bot.time, 'monotonic', side_effect=lambda: clock[0]):
            bot._handle({'message': message('سراج أريد مسابقة طب من خمسة أسئلة')})
            rotation.choose.assert_called_once_with(chat, med, 5, None)
            self.assertEqual(len(messages), 1)  # only the quiz opening, never the five calls
            self.assertEqual([t for t, _ in sent], [4, 26, 48, 70, 92])
            for (_, kwargs), (q, choices, answer) in zip(sent, med[:5]):
                self.assertTrue(kwargs['question'].endswith(q))
                self.assertEqual(kwargs['open_period'], 15)
                self.assertEqual(kwargs['options'][kwargs['correct_option_ids'][0]]['text'], choices[answer])
            self.assertEqual(add.call_count, 5)
            finish.assert_called_once_with(chat)
            remember.assert_called_once_with(chat, med[4])
            self.assertEqual(bot.CONTESTS, {})
            self.assertEqual(bot.POLLS, {})
            bot._handle({'message': message('سراج')})
            self.assertEqual(len(messages), 2)  # new calls work after finish, no replay

    def test_all_retained_typed_questions_are_valid(self):
        self.assertEqual(len(TOPIC_QUESTIONS), 975)
        categories = Counter(topic for topic, row, note in TOPIC_QUESTIONS)
        self.assertEqual(categories, {'سيارات':100, 'مدن':75, 'رياضيات':102, 'جغرافيا':100, 'عمر':100,
                                      'حياة':100, 'جماد':100, 'أشياء':100, 'منازل':100, 'طب':50, 'رياضة':2, 'أدب':10,
                                      'فلسطين':12, 'أمثالنا':12, 'ديربي الكورة':12})
        labels = [' '.join(bot._qn(q).split()).rstrip('؟') for q, _, _ in bot.QB.ALL_Q]
        counts = Counter(labels)
        self.assertEqual(len({bot.question_id(row) for _,row,_ in TOPIC_QUESTIONS}), len(TOPIC_QUESTIONS))
        for topic, row, note in TOPIC_QUESTIONS:
            q, options, index = row
            self.assertEqual(counts[' '.join(bot._qn(q).split()).rstrip('؟')], 1, q)
            self.assertEqual(len({bot._qn(option) for option in options}), 4, q)
            self.assertTrue(0 <= index < 4 and note and len(note) <= 200, q)
            self.assertTrue(len(q)+25 < 300 and all(0 < len(option) <= 100 for option in options), q)
            self.assertIn(row, bot.QB.CATS[topic])
            self.assertEqual(bot.quiz_explanation(q).get('explanation'), note)

    def test_computed_addition_answers_independently(self):
        rows = [(q,opts[ci]) for topic,(q,opts,ci),_ in TOPIC_QUESTIONS if topic == 'رياضيات']
        operators = (lambda a,b:a+b, lambda a,b:a-b, lambda a,b:a*b,
                     lambda a,b:a//b, lambda a,b:a*b//100, lambda a,b:a%b)
        for i,(q,answer) in enumerate(rows):
            a,b = map(int,re.findall(r'\d+',q))
            if i%6 == 1: a,b=b,a
            self.assertEqual(int(answer),operators[i%6](a,b),q)


if __name__ == '__main__': unittest.main()
