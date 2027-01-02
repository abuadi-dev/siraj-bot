import os, unittest
os.environ.setdefault("BOT_TOKEN", "offline-test")
import bot


def u16slice(text, offset, length):
    raw = text.encode("utf-16-le")
    return raw[offset * 2:(offset + length) * 2].decode("utf-16-le")


class ChannelFooter(unittest.TestCase):
    """Owner's spec, 2 Jan: name line, «صفحة التلجرام» link, WhatsApp share line."""

    def setUp(self):
        self.sent = []
        self._tg = bot.tg
        bot.tg = lambda method, **kw: self.sent.append((method, kw)) or {"ok": True}

    def tearDown(self):
        bot.tg = self._tg

    def post(self, text="خبر جديد عن المساعدات", entities=None):
        return {"chat": {"id": bot.FOOTER_CHANNEL_ID, "type": "channel", "title": "مساعدات ووظائف غزة"},
                "message_id": 500, "text": text, "entities": entities or [], "date": 1}

    def test_footer_text_and_links(self):
        self.assertTrue(bot.add_share_footer(self.post()))
        method, kw = self.sent[-1]
        self.assertEqual(method, "editMessageText")
        body = kw["text"]
        self.assertTrue(body.startswith("خبر جديد عن المساعدات\n\n"))
        self.assertIn("#مساعدات_ووظائف_غزة", body)
        self.assertIn("━━━━━━━━━━━━━━", body)
        self.assertIn("للمشاركة في قناة الواتساب إضغط هنا 💬", body)
        links = {e["url"]: u16slice(body, e["offset"], e["length"]) for e in kw["entities"] if "url" in e}
        bold = [u16slice(body, e["offset"], e["length"]) for e in kw["entities"] if e["type"] == "bold"]
        self.assertEqual(bold, [body])   # the whole post, footer included
        self.assertEqual(kw.get("link_preview_options"), {"is_disabled": True})
        self.assertEqual(links[bot.FOOTER_WHATSAPP_URL], "للمشاركة في قناة الواتساب إضغط هنا 💬")

    def test_the_whole_post_is_bold(self):
        text = "التسجيل مفتوح اليوم"
        ents = [{"type": "italic", "offset": 0, "length": 8}]
        bot.add_share_footer(self.post(text=text, entities=ents))
        kw = self.sent[-1][1]
        body = kw["text"]
        bold = [e for e in kw["entities"] if e["type"] == "bold"]
        self.assertEqual(len(bold), 1)
        self.assertEqual(u16slice(body, bold[0]["offset"], bold[0]["length"]), body)
        self.assertEqual(len(kw["entities"]), 4)  # kept italic + bold + hashtag + link

    def test_caption_posts_use_edit_caption(self):
        post = {"chat": {"id": bot.FOOTER_CHANNEL_ID, "type": "channel"}, "message_id": 501,
                "caption": "صورة اليوم", "caption_entities": [], "date": 1}
        self.assertTrue(bot.add_share_footer(post))
        method, kw = self.sent[-1]
        self.assertEqual(method, "editMessageCaption")
        self.assertIn("caption", kw)
        self.assertIn("caption_entities", kw)

    def test_a_post_that_already_has_the_footer_is_left_alone(self):
        first = self.post()
        bot.add_share_footer(first)
        body = self.sent[-1][1]["text"]
        self.assertFalse(bot.add_share_footer(self.post(text=body)))

    def test_an_over_long_caption_is_not_cut(self):
        post = {"chat": {"id": bot.FOOTER_CHANNEL_ID, "type": "channel"}, "message_id": 502,
                "caption": "ط" * 1010, "date": 1}
        self.assertFalse(bot.add_share_footer(post))
        self.assertEqual(self.sent, [])


    def test_a_post_that_already_has_a_link_is_left_alone(self):
        linked = self.post(text="سجل من هنا https://example.org/form")
        self.assertFalse(bot.add_share_footer(linked))
        ents = [{"type": "text_link", "offset": 0, "length": 5, "url": "https://example.org/x"}]
        self.assertFalse(bot.add_share_footer(self.post(text="سجل من هنا", entities=ents)))
        self.assertEqual(self.sent, [])

    def test_a_post_that_mentions_a_link_without_a_url_entity_is_left_alone(self):
        self.assertFalse(bot.add_share_footer(self.post(text="تفاصيل على t.me/SA3ED_2026")))
        self.assertEqual(self.sent, [])


    def test_premium_custom_emoji_survives_the_edit(self):
        post = self.post(text="🎯 خبر اليوم")
        post["entities"] = [{"type": "custom_emoji", "offset": 0, "length": 2, "custom_emoji_id": "5368324170671202286"}]
        self.assertTrue(bot.add_share_footer(post))
        ents = self.sent[-1][1]["entities"]
        self.assertEqual(ents[0]["type"], "custom_emoji")
        self.assertEqual(ents[0]["custom_emoji_id"], "5368324170671202286")


    def test_an_admin_edit_that_wipes_the_footer_gets_it_back(self):
        post = self.post(text="الاحتلال ينفذ عملية نسف مباني شمال شرق مدينة غزة")
        post["edit_date"] = 1798900000
        bot.on_channel_post(post)
        methods = [m for m, _ in self.sent]
        self.assertIn("editMessageText", methods)

    def test_an_edit_that_still_has_the_footer_is_left_alone(self):
        post = self.post(text="خبر\n\n" + "\n".join(bot.FOOTER_LINES))
        post["edit_date"] = 1798900000
        bot.on_channel_post(post)
        self.assertEqual(self.sent, [])

    def test_other_channels_get_nothing(self):
        post = self.post()
        post["chat"]["id"] = -1009999999999
        bot.on_channel_post(post)
        self.assertEqual([m for m, _ in self.sent if m.startswith("editMessage")], [])


if __name__ == "__main__":
    unittest.main()
