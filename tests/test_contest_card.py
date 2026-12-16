import io
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from PIL import Image
import os
os.environ.setdefault('BOT_TOKEN','offline-test')
import bot
import celebrate

class ContestCard(unittest.TestCase):
    def test_permission_lookup_error_fails_closed(self):
        error=Mock(ok=False); error.json.return_value={'error':'unavailable'}
        with patch.multiple(bot,UP_URL='https://example.invalid',UP_TOK='offline'), \
                patch.object(bot.requests,'post',return_value=error), patch.object(bot,'tg') as telegram:
            self.assertIsNone(bot._winner_avatar(-1,21))
        telegram.assert_not_called()

    def test_equal_avatars_and_missing_photo_share_the_same_card(self):
        pic=Image.new('RGB',(240,160),'#6a9a90')
        with patch.object(bot,'legacy_auto_quiet',return_value=False), \
                patch.object(bot,'_winner_avatar',side_effect=[pic,None]) as photo, \
                patch.object(bot,'_podium_photo_allowed',return_value=True), \
                patch.object(celebrate,'render_podium_gif',return_value=b'gif') as render, \
                patch.object(bot,'upload',return_value={'ok':True}) as upload:
            bot.send_contest_podium(-1,[(21,'ريم'),(22,'آدم')],9,'leaderboard')
        self.assertEqual(photo.call_count,2)
        self.assertEqual(render.call_args.args[:3],([('ريم',pic),('آدم',None)],2,9))
        upload.assert_called_once()
        path=upload.call_args.args[3]
        self.assertFalse(Path(path).exists())

    def test_large_tie_skips_photos_and_media_failure_falls_back_once(self):
        with patch.object(bot,'_winner_avatar') as photo, \
                patch.object(celebrate,'render_podium_gif',return_value=b'gif') as render, \
                patch.object(bot,'upload',return_value={'ok':False,'error_code':400}) as upload, \
                patch.object(bot,'send_html') as text:
            bot.send_contest_podium(-1,[(21,'ريم'),(22,'آدم'),(23,'جود')],9,'leaderboard')
        photo.assert_not_called()
        self.assertEqual(render.call_args.args[:3],([],3,9))
        upload.assert_called_once()
        text.assert_called_once_with(-1,'leaderboard')

    def test_gif_is_animated_without_photo(self):
        gif=celebrate.render_podium_gif([('ريم',None)],1,9,bot._ar,bot._font)
        with Image.open(io.BytesIO(gif)) as im:
            self.assertGreater(im.n_frames,10)
            self.assertEqual(im.size,(560,560))
        self.assertLess(len(gif),3_000_000)

    def test_revoke_during_render_replaces_photo_before_upload(self):
        pic=Image.new('RGB',(20,20))
        with patch.object(bot,'legacy_auto_quiet',return_value=False),                 patch.object(bot,'_winner_avatar',return_value=pic),                 patch.object(bot,'_podium_photo_allowed',return_value=False),                 patch.object(celebrate,'render_podium_gif',return_value=b'gif') as render,                 patch.object(bot,'upload',return_value={'ok':True}):
            bot.send_contest_podium(-1,[(21,'ريم')],9,'leaderboard')
        self.assertEqual(render.call_count,2)
        self.assertEqual(render.call_args.args[0],[('ريم',None)])

    def test_ambiguous_network_error_does_not_send_duplicate(self):
        with patch.object(bot,'legacy_auto_quiet',return_value=True), \
                patch.object(celebrate,'render_podium_gif',return_value=b'gif'), \
                patch.object(bot,'upload',side_effect=TimeoutError()) as send, \
                patch.object(bot,'send_html') as text:
            self.assertEqual(bot.send_contest_podium(-1,[(21,'ريم')],9,'leaderboard'),{})
        send.assert_called_once()
        text.assert_not_called()
        self.assertFalse(Path(send.call_args.args[3]).exists())

    def test_local_render_failure_falls_back_with_no_upload(self):
        with patch.object(bot,'legacy_auto_quiet',return_value=True), \
                patch.object(celebrate,'render_podium_gif',side_effect=RuntimeError()), \
                patch.object(bot,'upload') as upload, patch.object(bot,'send_html') as text:
            bot.send_contest_podium(-1,[(21,'ريم')],9,'leaderboard')
        upload.assert_not_called()
        text.assert_called_once_with(-1,'leaderboard')
