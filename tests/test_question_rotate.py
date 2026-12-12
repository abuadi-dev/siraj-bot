"""Rotation tests use an in-memory store and seeded RNG only."""
import random
import unittest
from question_rotate import Rotation, question_id


class Questions(unittest.TestCase):
    def test_group_restart_and_small_packs(self):
        values = {}
        read = values.get
        def write(key, value, ex): values[key] = value
        bank = [(f'سؤال {i}', ['أ', 'ب', 'ج', 'د'], 0) for i in range(8)]
        rot = Rotation(read, write, rng=random.Random(2))
        a = rot.choose(-1, bank, 4)
        b = Rotation(read, write, rng=random.Random(2)).choose(-1, bank, 4)
        self.assertFalse(set(map(question_id,a)) & set(map(question_id,b)))
        self.assertEqual(a, Rotation(read, write, rng=random.Random(2)).choose(-2, bank, 4))
        self.assertEqual(len({question_id(q) for q in rot.choose(-1, bank, 20)}), 8)

    def test_mixed_draw_uses_distinct_categories_first(self):
        bank = [(f'سؤال {i}', ['أ', 'ب', 'ج', 'د'], 0) for i in range(12)]
        cats = {question_id(q): i % 4 for i,q in enumerate(bank)}
        rot = Rotation(lambda k: None, lambda *a, **k: None, rng=random.Random(0))
        self.assertEqual(len({cats[question_id(q)] for q in rot.choose(-1,bank,4,cats)}),4)

    def test_catalog_has_unique_ids_and_tg_safe_options(self):
        import qbank as qb
        self.assertGreaterEqual(len(qb.ALL_Q), 330)
        self.assertEqual(len(qb.ALL_Q), len({question_id(row) for row in qb.ALL_Q}))
        for question, answers, correct in qb.ALL_Q:
            self.assertTrue(0 < len(question) < 260)
            self.assertEqual(len(set(answers)), 4)
            self.assertIn(correct, range(4))
            self.assertTrue(all(0 < len(x) <= 100 for x in answers))
        self.assertTrue(all(0 < len(note) <= 200 for note in qb.EXPLANATIONS.values()))
