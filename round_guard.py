"""Runtime drain gate; operator authentication and HTTP routing stay in bot.py."""
import threading
import time
from contextlib import contextmanager


class RoundGuard:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._drain_end = 0
        self._rounds = {}

    def reserve(self, chat, kind):
        """Atomically forbid new starts during drain and one round per group."""
        with self._lock:
            if self._drain_end > self._clock(): return None, 'maintenance'
            if chat in self._rounds: return None, 'busy'
            entry = object()
            self._rounds[chat] = (entry,kind)
            return entry, None

    def done(self, chat, entry):
        with self._lock:
            current = self._rounds.get(chat)
            if current and current[0] is entry:
                del self._rounds[chat]
                self._condition.notify_all()

    def begin_drain(self, seconds=720):
        with self._lock:
            self._drain_end = max(self._drain_end, self._clock() + seconds)
            return self.state()

    def state(self):
        with self._lock:
            active = {'contest':0,'duel':0}
            for _,kind in self._rounds.values(): active[kind] = active.get(kind,0) + 1
            return {'draining':self._drain_end > self._clock(), 'active':active,
                    'safe_to_deploy':self._drain_end > self._clock() and not self._rounds}
