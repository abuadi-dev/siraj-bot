"""Bundled recordings vetted individually for redistribution. Never fetch a user query."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Recording:
    title: str
    performer: str
    duration: int
    filename: str
    nasheed: bool
    aliases: tuple[str, ...]
    credit_html: str


CATALOG = (
    Recording(
        'حمد', 'عبد الحسيب خان', 289, 'hamd.mp3', True,
        ('حمد', 'الحمد', 'حمد عبد الحسيب خان', 'حمد لعبد الحسيب خان', 'hamd'),
        'حمد، كتابة وأداء عبد الحسيب خان. '
        '<a href="https://creativecommons.org/licenses/by/2.5/">CC BY 2.5</a> · '
        '<a href="https://archive.org/details/ABDULKHANHAMD">المصدر</a>',
    ),
    Recording(
        'تحيرت والرحمن', 'Nahem Simon', 190, 'tahayyart.mp3', False,
        ('تحيرت والرحمن', 'تحيرت و الرحمن', 'تحيرت والرحمن نعيم سيمون'),
        'تحيرت والرحمن، أداء Nahem Simon. تسجيل تراثي من 1916، '
        '<a href="https://www.loc.gov/item/jukebox-19773/">مكتبة الكونغرس</a>.',
    ),
)
