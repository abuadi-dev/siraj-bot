"""Plain-text honorifics for verified administrators in personal sender context."""
from dataclasses import dataclass
import re
import unicodedata

NAMED = (
    'حياك الله يا {name}، يعطيك العافية.',
    'يا هلا يا {name}، كل الاحترام إلك.',
    'الله يسعدك يا {name}، وشكرًا على إشرافك.',
    'أهلين يا {name}، الله يعطيك العافية.',
    'تسلم يا {name}، وجودك معنا بيفرق كتير.',
    'يا {name}، إشرافك على المجموعة مش سهل، وكل الاحترام لجهدك.',
    'الله يبارك فيك يا {name}، منيح إنك موجود.',
    'يعطيك ألف عافية يا {name}، شغلك معنا محسوب.',
)
UNNAMED = (
    'حياك الله، يعطيك العافية.',
    'أهلين، كل الاحترام إلك.',
    'الله يسعدك، وشكرًا على إشرافك.',
    'أهلين، الله يعطيك العافية.',
    'تسلم، وجودك معنا بيفرق كتير.',
    'إشرافك على المجموعة مش سهل، وكل الاحترام لجهدك.',
    'الله يبارك فيك، منيح إنك موجود.',
    'يعطيك ألف عافية، شغلك معنا محسوب.',
)


@dataclass
class AdminReplyContext:
    chat: int
    mid: int
    sender: int
    original_first: str
    bare: bool = False
    decorated: bool = False
    member_checked: bool = False
    profile: dict | None = None


def directly_addressed(message, text, names, username, bot_id):
    reply = message.get('reply_to_message') or {}
    if bot_id and (reply.get('from') or {}).get('id') == bot_id:
        return True
    candidates = set(names)
    if username: candidates.add('@' + username.lstrip('@'))
    return any(re.search(r'(?<![\w@.])' + re.escape(n) + r'(?![\w@])', text, re.I)
               for n in candidates if n)


def safe_display_name(profile):
    """Render current name as plain text, not a mention, URL, markup or bidi command."""
    fields = [profile.get('first_name') or '', profile.get('last_name') or '']
    if any(not isinstance(field, str) for field in fields): return ''
    raw = unicodedata.normalize('NFC', ' '.join(fields)).strip(' ')
    if not raw or len(raw)>64 or not unicodedata.category(raw[0]).startswith('L'): return ''
    if any(not (c == ' ' or unicodedata.category(c)[0] in 'LM') for c in raw): return ''
    return ' '.join(raw.split())


PREFERENCE_COMMANDS = {
    'صيغه المشرف مذكر': 'm',
    'صيغه المشرف مونث': 'f',
    'صيغه المشرف محايده': 'neutral',
}


def admin_opener(index, name, preference):
    title = {'m':'مشرفنا الغالي', 'f':'مشرفتنا الغالية'}.get(preference)
    if not title:
        return NAMED[index].format(name=name) if name else UNNAMED[index]
    person = f' يا {name}' if name else ''
    return (
        f'حياك الله{person}، {title}.',
        f'يا هلا{person}، {title}.',
        f'الله يسعدك{person}، {title}.',
        f'يعطيك العافية{person}، {title}.',
        f'تسلم{person}، {title}.',
        f'الله يبارك فيك{person}، {title}.',
        f'يعطيك ألف عافية{person}، {title}.',
        f'كل الاحترام إلك{person}، {title}.',
    )[index]
