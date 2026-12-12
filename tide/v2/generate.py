"""Propose public boards, certify the complete policy, only then draw a key."""

import random
from pathlib import Path
import sys

if __package__:
    from .model import planner, split, vocabulary, words, worlds
    from .verify import certify
else:  # Standalone offline scripts
    from model import planner, split, vocabulary, words, worlds
    from verify import certify

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "listen"))
import gen as listen_gen  # noqa: E402


def proposal(rng):
    cast = rng.sample(listen_gen.load_theme("ferry")["names"], 2)
    stock = "灯油 木桨 提灯 蜡烛 铜铃 竹篙 水桶 玻璃罩 缆绳 火柴 帆布".split()
    rng.shuffle(stock)
    used = set()

    def word():
        return listen_gen.make_word(rng, "hanzi", used, set(cast))

    # Temporary song alignment is discarded, never used as the actual answer.
    labels = {x: word() for x in stock}
    stalls = []
    want = rng.sample(stock[:3], rng.randrange(2))
    rng.shuffle(cast)
    for i, name in enumerate(cast):
        count = rng.choice([3, 4])
        private = stock[3+4*i:3+4*i+count]
        want.extend(rng.sample(private, 2 if i == 0 else 4-len(want)))
        items = stock[:3] + private
        rng.shuffle(items)
        song = [labels[x] for x in items]
        cut = rng.randrange(len(items))
        song = song[cut:] + song[:cut]
        lengths = [1] * 5
        for _ in range(len(items) - 5):
            lengths[rng.randrange(5)] += 1
        parts = []
        for length in lengths:
            parts.append(song[:length])
            song = song[length:]
        rng.shuffle(parts)
        stalls.append(dict(name=name, items=items, parts=parts))
    rng.shuffle(stalls)
    rng.shuffle(want)
    return dict(verb=word(), stalls=stalls, want=want)


def projections(pub, rows):
    # Require a private observation here to narrow private possibilities there.
    names = words(pub)
    a, b = map(vocabulary, pub["stalls"])
    left, right = [[names.index(w) for w in side] for side in (a-b, b-a)]

    def size(group, cols):
        return len({tuple(row[j] for j in cols) for row in group})

    for local, remote in [(left, right), (right, left)]:
        prior = size(rows, remote)
        after = min(sum(len(g) * size(g, remote) for g in split(rows, i).values())
                    for i in local)
        yield prior, after / len(rows)


def ambiguous(group, need):
    return len({tuple(row.index(x) for x in need) for row in group}) > 1


def screen(pub):
    rows = worlds(pub)
    if not 4 <= len(rows) <= 40:
        return
    n = len(rows)
    need = frozenset(pub["want"])
    if not all(before > after for before, after in projections(pub, rows)):
        return
    hits, sizes = [], []
    for i in range(len(rows[0])):
        groups = split(rows, i)
        hits.append(sum(row[i] in need for row in rows))
        sizes.append(sum(len(g)**2 for g in groups.values()))
        if hits[-1] == n or not any(ambiguous(g, need) for g in groups.values()):
            return
    best, choices = planner()
    values = list(choices(rows, need))
    if len({w for w, t, i in values}) < 2:
        return
    # A less likely hit can beat a more likely hit by separating possibilities.
    if not any(hits[i] < hits[j] and sizes[i] < sizes[j] and (w, t) < (u, v)
               for w, t, i in values for u, v, j in values):
        return
    pub["limit"] = best(rows, need)[0] + 1
    return rows, best, values


def generate(seed=None):
    rng = random.Random(seed)
    for attempt in range(1, 2001):
        pub = proposal(rng)
        result = screen(pub)
        if result:
            rows, best, values = result
            certify(pub, rows, best, values)
            key = rng.choice(rows)
            order = rng.randrange(2)
            return pub, (order, key), attempt
    raise RuntimeError("No certified board; generation stopped")
