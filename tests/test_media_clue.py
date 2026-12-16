import os
import unittest
from unittest.mock import patch
from PIL import Image
os.environ.setdefault('BOT_TOKEN','offline-test')
import bot

class MediaClue(unittest.TestCase):
    def test_media_is_admin_only_and_poll_follows_actual_upload(self):
        m = {'chat':{'id':-2},'message_id':9}
        def upload(method, field, chat, path, mid, **kw):
            self.assertEqual((chat,mid),(-2,9))
            if field == 'photo':
                with Image.open(path) as im: self.assertEqual(im.size,(512,512))
            else:
                self.assertTrue(os.path.exists(path))
            return {'ok':True}
        result = {'ok':True,'result':{'poll':{'id':'media-test'}}}
        with patch.object(bot,'send') as send, patch.object(bot,'allowed',return_value=True), \
                patch.object(bot,'upload',side_effect=upload) as delivery, patch.object(bot,'tg',return_value=result) as tg:
            self.assertTrue(bot.media_clue_command(m,'سؤال صورة'))
            self.assertIn('للمشرفين',send.call_args.args[1]); delivery.assert_not_called()
            for name in ('سؤال صورة','سؤال صوت'):
                self.assertTrue(bot.media_clue_command(m,name,started_by_admin=True))
                self.assertEqual(tg.call_args.kwargs['open_period'],30)
                self.assertEqual(tg.call_args.kwargs['type'],'quiz')
                self.assertNotIn('hide_results_until_closes', tg.call_args.kwargs)
                self.assertEqual(len(tg.call_args.kwargs['correct_option_ids']),1)
            self.assertEqual(delivery.call_count,2)
            bot.POLLS.pop('media-test',None)
