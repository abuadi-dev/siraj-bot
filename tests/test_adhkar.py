import os, unittest
os.environ.setdefault("BOT_TOKEN", "offline-test")
import bot, adhkar

class AdhkarRoute(unittest.TestCase):
    def test_morning(self):
        for q in ("دعاء الصباح", "أذكار الصبح", "شو أقول الصبح"):
            self.assertEqual(bot.fact_route(q), (adhkar.MORNING, "fixed morning adhkar"))

    def test_evening(self):
        for q in ("دعاء المساء", "أذكار المسا"):
            self.assertEqual(bot.fact_route(q), (adhkar.EVENING, "fixed evening adhkar"))

    def test_named_item_comes_from_the_library(self):
        answer, kind = bot.fact_route("سيد الاستغفار")
        self.assertTrue(kind.startswith("fixed adhkar: سيد الاستغفار"))
        self.assertIn("اللَّهُمَّ أَنْتَ رَبِّي", answer)
        self.assertIn("حصن المسلم", answer)

    def test_library_texts_are_stored_not_generated(self):
        self.assertGreaterEqual(len(adhkar.ITEMS), 10)
        for item in adhkar.ITEMS:
            self.assertTrue(item["source"].startswith(("أبو داود", "البخاري", "مسلم", "الترمذي", "ابن ماجه", "النسائي", "أحمد", "حصن المسلم")), item["title"])

    def test_not_a_request(self):
        self.assertIsNone(adhkar.route("اليوم الجو حلو"))

    def test_scrubs(self):
        self.assertEqual(bot.fix_known_text("اللهم بك أمحينا وبك نموت"), "اللهم بك أمسينا وبك نموت")
        self.assertEqual(bot.fix_known_text("وقاية سورة الكهف"), "وقراءة سورة الكهف")
