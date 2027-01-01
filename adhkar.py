"""Fixed texts for the adhkar people ask for most.

Siraj answers these from a stored text instead of composing them, because a
model slip turned «اللهم بك أصبحنا، وبك أمسينا» into «اللهم بك أمحينا» in a
group on 1 Jan. A fixed text cannot be misremembered.
"""
import re

MORNING = "اللهم بك أصبحنا، وبك أمسينا، وبك نحيا، وبك نموت، وإليك النشور."
EVENING = "اللهم بك أمسينا، وبك أصبحنا، وبك نحيا، وبك نموت، وإليك المصير."

_ASK = r"(?:دعاء|دعاء|اذكار|أذكار|ورد|شو اقول|شو بقول|قولي|قول)"
_MORNING = re.compile(_ASK + r"[^\n]{0,20}?(?:صباح|صباحي|صبح|فجر)")
_EVENING = re.compile(_ASK + r"[^\n]{0,20}?(?:مساء|مسا|مسائي|الليل|ليل|مغرب|عشا)")


def route(text):
    """Return (answer, kind) for a morning/evening adhkar request, else None."""
    t = (text or "").strip()
    if not t or len(t) > 80:
        return None
    if _EVENING.search(t):
        return EVENING, "fixed evening adhkar"
    if _MORNING.search(t):
        return MORNING, "fixed morning adhkar"
    return None
