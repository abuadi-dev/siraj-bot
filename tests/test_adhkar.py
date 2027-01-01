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

    def test_not_a_request(self):
        self.assertIsNone(adhkar.route("اليوم الجو حلو"))

    def test_scrubs(self):
        self.assertEqual(bot.fix_known_text("اللهم بك أمحينا وبك نموت"), "اللهم بك أمسينا وبك نموت")
        self.assertEqual(bot.fix_known_text("وقاية سورة الكهف"), "وقراءة سورة الكهف")
