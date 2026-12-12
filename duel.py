"""In-memory opt-in quiz duels. No contact disclosure or photo lookup."""
from dataclasses import dataclass, field
from secrets import token_hex
import threading
import time


@dataclass
class Match:
    token: str
    players: tuple
    names: tuple
    questions: list
    expires: float
    started: bool = False
    issuer: int | None = None
    index: int = -1
    answers: dict = field(default_factory=dict)
    scores: dict = field(default_factory=dict)
    wake: object = field(default_factory=threading.Event)


class Duels:
    def __init__(self, now=time.monotonic):
        self.now = now
        self.lock = threading.Lock()
        self.states = {}

    def invite(self, chat, players, names, questions, issuer=None):
        with self.lock:
            now = self.now()
            for key in [key for key, val in self.states.items() if val.expires <= now]:
                self.states.pop(key, None)
            if chat in self.states or len(self.states) >= 64: return None
            match = Match(token_hex(6), players, names, questions, now + 180, issuer=issuer, scores={uid: 0 for uid in players})
            self.states[chat] = match
            return match

    def accept(self, chat, uid, token):
        with self.lock:
            m = self.states.get(chat)
            if not m or m.token != token or m.expires <= self.now(): return None, 'الدعوة خلص وقتها.'
            if uid != m.players[1]: return None, 'بس اللاعب المتحدّى بقدر يقبل.'
            if m.started: return None, 'التحدي بلّش.'
            m.started = True
            m.expires = self.now() + 150
            return m, 'قبلت التحدّي.'

    def open_round(self, chat, match, index):
        with self.lock:
            if self.states.get(chat) is not match: return False
            match.index = index
            match.answers.clear(); match.wake.clear()
            return True

    def close_round(self, chat, match, correct):
        with self.lock:
            if self.states.get(chat) is not match: return
            for uid, choice in match.answers.items():
                if choice == correct: match.scores[uid] += 1
            match.index = -1
            match.answers.clear()

    def answer(self, chat, uid, token, index, choice):
        with self.lock:
            m = self.states.get(chat)
            if not m or m.token != token or not m.started or m.expires <= self.now() or m.index != index: return 'هذا السؤال خلص.'
            if uid not in m.players: return 'الإجابة للاعبين الاثنين بس.'
            if uid in m.answers: return 'إجابتك اتحسبت.'
            if choice not in range(4): return 'الخيار مش متاح.'
            m.answers[uid] = choice
            if len(m.answers) == 2: m.wake.set()
            return 'إجابتك اتحسبت.'

    def active(self, chat):
        with self.lock:
            m = self.states.get(chat)
            return bool(m and m.started and m.expires > self.now())

    def clear(self, chat, match):
        with self.lock:
            if self.states.get(chat) is match: self.states.pop(chat, None)
