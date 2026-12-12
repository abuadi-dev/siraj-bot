"""Free Telegram outgoing-message limits for one Render process."""
from collections import deque
import threading
import time


class SendGate:
    def __init__(self, clock=time.monotonic, sleep=time.sleep):
        self.clock, self.sleep = clock, sleep
        self.lock = threading.Lock()
        self.total = deque()
        self.chats = {}
        self.resume = 0.0
        self.clean_at = 0.0

    def wait(self, chat):
        # Leave headroom for Telegram-side limits and brief deploy overlap.
        chat = str(chat)
        while True:
            with self.lock:
                now = self.clock()
                if now >= self.clean_at:
                    self.chats = {k: q for k, q in self.chats.items() if q and now - q[-1] < 61}
                    self.clean_at = now + 60
                q = self.chats.setdefault(chat, deque())
                for window, entries in ((1, self.total), (60, q)):
                    while entries and now - entries[0] >= window - 1e-8:
                        entries.popleft()
                until = self.resume
                if len(self.total) >= 24:
                    until = max(until, self.total[0] + 1.0001)
                if q:
                    until = max(until, q[-1] + 1.05)
                    if chat.startswith('-') and len(q) >= 18:
                        until = max(until, q[0] + 60.0001)
                if now >= until - 1e-8:
                    self.total.append(now)
                    q.append(now)
                    return
            self.sleep(max(0.001, until - now))

    def backoff(self, retry_after):
        try:
            n = float(retry_after)
        except (TypeError, ValueError):
            return None
        if not 0 < n <= 3600:
            return None
        with self.lock:
            self.resume = max(self.resume, self.clock() + n + .1)
        return n
