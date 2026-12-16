import random
import unittest
from collections import Counter
from qbank import ALL_Q, CATS, EXPLANATIONS, VARIETY_CATEGORIES, VARIETY_LEVELS
from question_rotate import Rotation, question_id
from quiz_arab_cities import ARAB_CITIES, COUNTRIES, NON_ARAB_CITY_PROMPTS, city_prompt


class ArabCities(unittest.TestCase):
    def test_every_arab_city_prompt_and_every_choice_is_in_scope(self):
        expected = {city_prompt(city):(COUNTRIES[cc],level) for cc,level,city,_ in ARAB_CITIES}
        self.assertEqual(len(expected),75)
        self.assertEqual(len({x[3] for x in ARAB_CITIES}),75)
        self.assertEqual(set(c[0] for c in ARAB_CITIES),set(COUNTRIES))
        self.assertGreaterEqual(sum(cc=='DZ' for cc,_,_,_ in ARAB_CITIES),5)
        self.assertGreaterEqual(sum(cc=='MA' for cc,_,_,_ in ARAB_CITIES),5)
        self.assertGreaterEqual(sum(cc=='LY' for cc,_,_,_ in ARAB_CITIES),5)
        arab = set(COUNTRIES.values())
        self.assertEqual(set(row[0] for row in CATS['مدن']),set(expected))
        for prompt, choices, answer_index in CATS['مدن']:
            answer, tier = expected[prompt]
            self.assertEqual(choices[answer_index],answer)
            self.assertTrue(set(choices)<=arab)
            self.assertEqual(len(set(choices)),4)
            self.assertEqual(VARIETY_LEVELS[prompt],tier)
        self.assertEqual(Counter(tier for _,tier in expected.values()),{'E':27,'M':48})

    def test_mixed_uses_filtered_inventory_and_world_geography_remains(self):
        prompts = {row[0] for row in ALL_Q}
        self.assertTrue(NON_ARAB_CITY_PROMPTS.isdisjoint(prompts))
        self.assertTrue(NON_ARAB_CITY_PROMPTS.isdisjoint(EXPLANATIONS))
        self.assertFalse(any('شيتاجونج' in prompt and 'مدينة' in prompt for prompt in prompts))
        self.assertIn('ما عاصمة اليابان؟',prompts)
        self.assertIn('ما أكبر محيط في العالم؟',prompts)
        self.assertEqual({p for p in prompts if p.startswith('في أي بلد تقع مدينة ')},
                         {row[0] for row in CATS['مدن']})
        categories = {question_id(row): cat for cat,bank in CATS.items() for row in bank}
        for seed in range(20):
            draw=Rotation(lambda k:None,lambda *a,**kw:None,rng=random.Random(seed)).choose(-1,ALL_Q,20,categories)
            self.assertTrue(all(row[0] in prompts for row in draw))
            for row in draw:
                if categories[question_id(row)]=='مدن':
                    self.assertTrue(set(row[1])<=set(COUNTRIES.values()))

    def test_city_round_has_no_hard_prompts_and_retains_rotation(self):
        self.assertIn('مدن',VARIETY_CATEGORIES)
        bank=CATS['مدن']; levels={question_id(row):VARIETY_LEVELS[row[0]] for row in bank}
        rng=Rotation(lambda k:None,lambda *a,**kw:None,rng=random.Random(27))
        a=rng.choose(-3,bank,7,difficulty=levels); b=rng.choose(-3,bank,7,difficulty=levels)
        self.assertEqual(Counter(levels[question_id(row)] for row in a),{'M':5,'E':2})
        self.assertEqual(len(set(map(question_id,a+b))),14)
