"""Per-group question rotation using bounded, stable question IDs."""
from hashlib import blake2s
import json
import random
import threading
from collections import OrderedDict


def question_id(row):
    return blake2s(' '.join(row[0].split()).encode(), digest_size=8).hexdigest()


# Target 12 medium, five easy and three harder in a full 20-question pack.
# A typical seven-question draw targets four medium, two easy and one harder.
_LEVEL_PATTERN = tuple("MEMHMMEMMHMEMMEMHMME")


class Rotation:
    def __init__(self, read, write, window=120, groups=400, rng=random):
        self.read, self.write = read, write
        self.window, self.groups, self.rng = window, groups, rng
        self.history = OrderedDict()
        self.locks = [threading.Lock() for _ in range(64)]
        self.cache_lock = threading.Lock()

    def choose(self, chat, bank, n=1, categories=None, difficulty=None):
        if n <= 0 or not bank: return []
        chat = str(chat)
        with self.locks[hash(chat) % len(self.locks)]:
            return self._choose(chat, bank, n, categories, difficulty)

    def _choose(self, chat, bank, n, categories, difficulty):
        with self.cache_lock:
            past = self.history.pop(chat, None)
        key = f'siraj:quiz:recent:{chat}'
        if past is None:
            try:
                d = json.loads(self.read(key) or '[]')
                past = [x for x in d if isinstance(x, str) and len(x) == 16][-self.window:]
            except (TypeError, ValueError):
                past = []
        indexed = {question_id(q):q for q in bank}
        seen = set(past)
        fresh = [qid for qid in indexed if qid not in seen]
        if difficulty and not categories:
            bins = {}
            for qid in fresh:
                bins.setdefault(difficulty.get(qid), []).append(qid)
            for squad in bins.values(): self.rng.shuffle(squad)
            selected = []
            for i in range(min(n, len(fresh))):
                # Freshness and exact question count take priority when a tier is exhausted.
                target = _LEVEL_PATTERN[i % len(_LEVEL_PATTERN)]
                for tier in (target, "M", "E", "H", None):
                    if bins.get(tier):
                        selected.append(bins[tier].pop())
                        break
            self.rng.shuffle(selected)
        elif categories:
            # Keep the mixed contest varied: sample across categories when possible.
            pool = {}
            for qid in fresh: pool.setdefault(categories.get(qid), []).append(qid)
            for values in pool.values(): self.rng.shuffle(values)
            selected = []
            while pool and len(selected) < n:
                for cat in self.rng.sample(list(pool), len(pool)):
                    selected.append(pool[cat].pop())
                    if not pool[cat]: del pool[cat]
                    if len(selected) == n: break
        else:
            selected = self.rng.sample(fresh, min(n, len(fresh)))
        if len(selected) < n:
            chosen = set(selected)
            for qid in past:  # rotate oldest-first if the requested pack is small
                if qid in indexed and qid not in chosen:
                    selected.append(qid)
                    chosen.add(qid)
                    if len(selected) == n: break
        chosen = set(selected)
        saved = ([qid for qid in past if qid not in chosen] + selected)[-self.window:]
        with self.cache_lock:
            self.history[chat] = saved
            while len(self.history) > self.groups: self.history.popitem(last=False)
        self.write(key, json.dumps(saved, separators=(',', ':')), ex=30*86400)
        return [indexed[qid] for qid in selected]
