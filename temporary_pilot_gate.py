"""Fail-closed constraints for an isolated Siraj pilot. No networking."""
import re

def parse_group(raw):
    if raw == '': return None
    if not re.fullmatch(r'-[1-9][0-9]{3,15}',raw): raise ValueError('Expected one negative Telegram test-group ID')
    return int(raw)

class PilotGate:
    def __init__(self, raw_group='', sender=None):
        self.group=parse_group(raw_group)
        self.sender=sender
    def allows_chat(self, value):
        return self.group is not None and type(value) is int and value==self.group
    def admits(self, update):
        if not isinstance(update,dict) or type(update.get('update_id')) is not int: return False
        if set(update)!={'update_id','message'}: return False
        msg=update.get('message')
        if not isinstance(msg,dict): return False
        chat=msg.get('chat')
        sender=msg.get('from')
        if self.sender is not None and (not isinstance(sender,dict) or isinstance(sender.get('id'),bool) or sender.get('id')!=self.sender or sender.get('is_bot') is not False): return False
        return (isinstance(chat,dict) and chat.get('type') in ('group','supergroup') and
                self.allows_chat(chat.get('id')) and isinstance(msg.get('text'),str))
    def permits_telegram(self, method, chat):
        if self.group is None: return method=='getMe' and chat is None
        return (method=='getMe' and chat is None) or self.allows_chat(chat)


def admits_fresh_group_update(update, since, poll_is_current, owner=None, bot_id=None):
    if not isinstance(update, dict) or type(update.get('update_id')) is not int or len(update) != 2:
        return False
    key = next((k for k in update if k != 'update_id'), '')
    obj = update.get(key)
    if not isinstance(obj, dict): return False
    if key == 'poll_answer':
        pid = obj.get('poll_id')
        return isinstance(pid, str) and poll_is_current(pid)
    who = obj.get('from')
    if key == 'callback_query':
        obj = obj.get('message')
        if not isinstance(obj, dict): return False
    if key not in ('message', 'my_chat_member', 'callback_query', 'channel_post'): return False
    chat = obj.get('chat')
    stamp = obj.get('date')
    if not isinstance(chat, dict) or type(chat.get('id')) is not int or type(stamp) is not int or stamp < since:
        return False
    if chat.get('type') in ('group', 'supergroup'):
        return chat['id'] < 0
    if chat.get('type') == 'channel':
        # Only a channel post or the bot's own membership change; never a channel command.
        return key in ('channel_post', 'my_chat_member') and chat['id'] < 0
    if (key not in ('message','callback_query') or owner is None or chat.get('type') != 'private'
            or chat['id'] != owner or not isinstance(who, dict) or type(who.get('id')) is not int
            or who['id'] != owner or who.get('is_bot') is not False):
        return False
    if key == 'callback_query':
        authored = obj.get('from')
        return (type(bot_id) is int and bot_id > 0 and isinstance(authored, dict)
                and type(authored.get('id')) is int and authored['id'] == bot_id and authored.get('is_bot') is True)
    return True
