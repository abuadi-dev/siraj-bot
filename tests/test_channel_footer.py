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
        self._ucmd = bot.ucmd
        self.store = {}
        self.counters = {}

        def fake_ucmd(*args, checked=False, **kw):
            cmd = args[0]
            if cmd == "INCR":
                self.counters[args[1]] = self.counters.get(args[1], 0) + 1
                return self.counters[args[1]]
            if cmd == "EXISTS":
                return 1 if args[1] in self.store else 0
            if cmd == "HGET" and args[1] == "siraj:channels":
                return "مساعدات ووظائف غزة"
            if cmd == "SET":
                self.store[args[1]] = 1
                return "OK"
            return None

        bot.ucmd = fake_ucmd
        bot.tg = lambda method, **kw: self.sent.append((method, kw)) or {"ok": True}

    def tearDown(self):
        bot.tg = self._tg
        bot.ucmd = self._ucmd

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
        fresh = self.post(text="الاحتلال ينفذ عملية نسف مباني شمال شرق مدينة غزة")
        bot.on_channel_post(fresh)          # a new post: this one gets the footer
        self.sent.clear()
        edited = self.post(text="الاحتلال ينفذ عملية نسف مباني شمال شرق مدينة غزة")
        edited["edit_date"] = 1798900000
        bot.on_channel_post(edited)
        self.assertIn("editMessageText", [m for m, _ in self.sent])

    def test_a_post_that_never_had_the_footer_is_not_given_one_on_edit(self):
        edited = self.post(text="خبر بدون فوتر")
        edited["edit_date"] = 1798900000
        bot.on_channel_post(edited)
        self.assertEqual(self.sent, [])

    def test_an_edit_that_still_has_the_footer_is_left_alone(self):
        post = self.post(text="خبر\n\n" + "\n".join(bot.FOOTER_LINES))
        post["edit_date"] = 1798900000
        bot.on_channel_post(post)
        self.assertEqual(self.sent, [])


    def test_the_footer_goes_on_one_post_out_of_three(self):
        for _ in range(4):
            self.sent.clear()
            bot.on_channel_post(self.post(text="خبر"))
            self.assertTrue(self.sent)                      # the reaction always goes on
            self.assertEqual(any(m == "editMessageText" for m, _ in self.sent),
                             self.counters.get("siraj:footercount:-1002626697787", 0) % 3 == 1)


    def test_a_post_that_cannot_take_the_footer_does_not_use_up_its_turn(self):
        for _ in range(2):
            bot.on_channel_post(self.post(text="سجل من هنا https://example.org/x"))  # has a link: skipped
        self.assertNotIn("siraj:footercount:-1002626697787", self.counters)
        self.sent.clear()
        bot.on_channel_post(self.post(text="خبر"))
        self.assertTrue(any(m == "editMessageText" for m, _ in self.sent))

    def test_a_bare_photo_gets_the_footer_as_its_caption(self):
        photo = {"chat": {"id": bot.FOOTER_CHANNEL_ID, "type": "channel"}, "message_id": 901,
                 "photo": [{"file_id": "x"}], "date": 1}
        bot.on_channel_post(photo)
        method, kw = self.sent[-1]
        self.assertEqual(method, "editMessageCaption")
        self.assertEqual(kw["caption"], "\n".join(bot.FOOTER_LINES))
        self.assertEqual(kw["caption_entities"][0]["type"], "bold")

    def test_other_channels_get_nothing(self):
        post = self.post()
        post["chat"]["id"] = -1009999999999
        bot.on_channel_post(post)
        self.assertEqual([m for m, _ in self.sent if m.startswith("editMessage")], [])


if __name__ == "__main__":
    unittest.main()
