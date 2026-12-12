"""Public constraints. Rows map the sorted public vocabulary to visible goods."""

from functools import lru_cache
from itertools import permutations


def vocabulary(stall):
    return {word for part in stall["parts"] for word in part}


def words(pub):
    return sorted(set.union(*map(vocabulary, pub["stalls"])))


def placements(stall):
    # Fix one block as the origin of the song, not the origin of the shelf.
    first, *rest = stall["parts"]
    shelf = stall["items"]
    for order in permutations(rest):
        sequence = first + sum(order, [])
        for k in range(len(shelf)):
            yield dict(zip(sequence, shelf[k:] + shelf[:k]))


def worlds(pub):
    a, b = pub["stalls"]
    common = sorted(vocabulary(a) & vocabulary(b))
    goods = set(a["items"]) & set(b["items"])
    by_shared = {}
    for table in placements(a):
        signature = tuple(table[w] for w in common)
        if set(signature) == goods:
            by_shared.setdefault(signature, []).append(table)
    result = []
    names = words(pub)
    for table in placements(b):
        signature = tuple(table[w] for w in common)
        for other in by_shared.get(signature, []):
            full = other | table
            result.append(tuple(full[w] for w in names))
    return tuple(sorted(result))


def split(rows, index):
    groups = {}
    for row in rows:
        groups.setdefault(row[index], []).append(row)
    return {k: tuple(v) for k, v in groups.items()}


def planner():
    # One unit per successful grammatical request. Wrong order is a separate,
    # deterministic one-step branch, common to every choice of first word.
    @lru_cache(None)
    def best(rows, need):
        if not need:
            return 0, 0, None
        return min(choices(rows, need))

    def choices(rows, need):
        for index in range(len(rows[0])):
            groups = split(rows, index)
            if len(groups) == 1 and next(iter(groups)) not in need:
                continue
            costs = [best(group, need - {item}) for item, group in groups.items()]
            yield (1 + max(c[0] for c in costs),
                   len(rows) + sum(c[1] for c in costs), index)

    return best, choices
