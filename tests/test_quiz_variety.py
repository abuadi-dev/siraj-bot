import collections
import json
import random
import re
import unicodedata
import unittest

import qbank
from question_rotate import Rotation, question_id
from quiz_variety import PACKS, SOURCES, VARIETY


def norm(text):
    text = unicodedata.normalize('NFKC', text).casefold().translate(str.maketrans('أإآىة','ااايه'))
    return re.sub(r'[\W\u064B-\u065F]+', '', text)


class Variety(unittest.TestCase):
    def test_each_new_answer_key_matches_authored_source_manifest_and_no_bank_duplicate(self):
        expected = {}
        for pack, text in PACKS.items():
            rows = [line.split('|') for line in text.strip().splitlines()]
            self.assertEqual(len(rows), 20)
            for level, ref, prompt, answer, *wrong in rows:
                self.assertNotIn((pack,norm(prompt)), expected)
                expected[(pack,norm(prompt))] = (answer, set(wrong))
        counts = collections.Counter(norm(row[0]) for row in qbank.ALL_Q)
        positions = set()
        for category, (prompt, options, correct), note, tier, source in VARIETY:
            self.assertEqual(len(options), 4)
            self.assertTrue(all(0 < len(o) <= 100 for o in options))
            self.assertLessEqual(len(prompt), 210)
            self.assertEqual(len(set(map(norm,options))), 4)
            wanted, distractors = expected[(category,norm(prompt))]
            self.assertEqual(options[correct], wanted)
            self.assertEqual(set(options)-{wanted}, distractors)
            self.assertIn(wanted, note)
            self.assertTrue(SOURCES[source].startswith('https://'))
            self.assertEqual(qbank.VARIETY_LEVELS[prompt], tier)
            self.assertEqual(counts[norm(prompt)],1)
            positions.add(correct)
        self.assertEqual(positions,{0,1,2,3})
        self.assertEqual(len(qbank.ALL_Q),1463)

    def test_medium_mix_and_freshness(self):
        lookup = {question_id(row): qbank.VARIETY_LEVELS[row[0]] for row in qbank.ALL_Q if row[0] in qbank.VARIETY_LEVELS}
        for i, name in enumerate(PACKS):
            persisted = {}
            def write(key,value,ex=None): persisted[key]=value
            rng = Rotation(persisted.get, write, rng=random.Random(i))
            bank = qbank.CATS[name]
            a = rng.choose(-8,bank,7,difficulty=lookup)
            self.assertEqual(collections.Counter(lookup[question_id(row)] for row in a), {'M':4,'E':2,'H':1})
            b=Rotation(persisted.get,write,rng=random.Random(88)).choose(-8,bank,7,difficulty=lookup)
            self.assertEqual(len(set(map(question_id,a+b))),14)
            c=rng.choose(-9,bank,20,difficulty=lookup)
            self.assertEqual(collections.Counter(lookup[question_id(row)] for row in c), {'M':12,'E':5,'H':3})
            self.assertEqual(len(set(map(question_id,c))),20)
            stored=json.loads(persisted['siraj:quiz:recent:-9'])
            self.assertEqual(len(stored),20)
