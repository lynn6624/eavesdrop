"""Independent auditor: no imports from the generator, planner or CLI."""

from functools import lru_cache
from itertools import permutations


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def enumerate_keys(pub):
    # Assign words to goods directly, then check each observed adjacent pair.
    a, b = pub["stalls"]
    vocab = []
    for s in (a, b):
        seq = [w for p in s["parts"] for w in p]
        require(len(set(seq)) == len(seq) == len(set(s["items"])) == len(s["items"]),
                "non-bijective stall")
        require(all(s["parts"]) and pub["verb"] not in seq, "invalid words")
        vocab.append(set(seq))
    x, y = vocab
    common = x & y
    shared = set(a["items"]) & set(b["items"])
    require(len(common) == len(shared) == 3, "shared goods")
    require(len(pub["want"]) == len(set(pub["want"])) == 4
            and set(pub["want"]) <= set(a["items"] + b["items"]), "targets")
    names = sorted(x | y)

    def local(stall, private, base):
        ring = stall["items"]
        successor = dict(zip(ring, ring[1:] + ring[:1]))
        edges = [(u, v) for p in stall["parts"] for u, v in zip(p, p[1:])]
        for perm in permutations(sorted(set(ring) - shared)):
            d = base | dict(zip(sorted(private), perm))
            if all(successor[d[u]] == d[v] for u, v in edges):
                yield d

    for perm in permutations(sorted(shared)):
        core = dict(zip(sorted(common), perm))
        for left in local(a, x-y, core):
            for right in local(b, y-x, core):
                d = left | right
                yield tuple(d[w] for w in names)


def certify(pub, rows, best, values):
    keys = sorted(enumerate_keys(pub))
    require(tuple(keys) == rows and len(keys) >= 4, "candidate mismatch")
    targets = frozenset(pub["want"])
    # Inverted posting lists. Grammar is checked separately by replay below.
    masks = []
    for col in zip(*keys):
        by_item = {}
        for k, item in enumerate(col):
            by_item[item] = by_item.get(item, 0) | (1 << k)
        masks.append(by_item)
    full = (1 << len(keys)) - 1

    @lru_cache(None)
    def cost(mask, remaining):
        if not remaining:
            return 0, 0
        return min(options(mask, remaining))[:2]

    def options(mask, remaining):
        for i, buckets in enumerate(masks):
            children = [(mask & bits, remaining - {item}) for item, bits in buckets.items()
                        if mask & bits]
            if (mask, remaining) in children:
                continue
            scores = [cost(*child) for child in children]
            yield (max(w for w, t in scores) + 1,
                   sum(t for w, t in scores) + mask.bit_count(), i)

    audited = list(options(full, targets))
    require(sorted(audited) == sorted(values), "action costs")
    require(len({w for w, t, i in audited}) > 1, "flat costs")
    # Verify the cross-stall and information/target tradeoffs independently.
    local = [{w for part in stall["parts"] for w in part} for stall in pub["stalls"]]
    names = sorted(set.union(*local))
    for side in (0, 1):
        here = [names.index(w) for w in local[side] - local[1-side]]
        there = [names.index(w) for w in local[1-side] - local[side]]
        remote = [tuple(k[j] for j in there) for k in keys]
        require(any({remote[j] for j in range(len(keys)) if bits & (1 << j)} < set(remote)
                    for i in here for bits in masks[i].values()), "independent stalls")
    hits = [sum(row[i] in targets for row in keys) for i in range(len(names))]
    sizes = [sum(bits.bit_count()**2 for bits in group.values()) for group in masks]
    require(max(hits) < len(keys), "certain hit")
    require(any(hits[i] < hits[j] and sizes[i] < sizes[j] and (w, t) < (u, v)
                for w, t, i in audited for u, v, j in audited), "no tradeoff")
    for buckets in masks:
        possible = False
        for bits in buckets.values():
            layouts = {tuple(k.index(x) for x in targets)
                       for j, k in enumerate(keys) if bits & (1 << j)}
            possible |= len(layouts) > 1
        require(possible, "one-shot resolution")
    require(pub["limit"] == cost(full, targets)[0] + 1, "budget")

    # Wrong syntax gives exactly the same history in every dictionary.
    def replay(mask, need, ticks):
        if not need:
            return ticks
        require(ticks < pub["limit"], "overtime")
        subset = tuple(k for j, k in enumerate(keys) if mask & (1 << j))
        choice = best(subset, need)
        require(choice in list(options(mask, need)) and choice[:2] == cost(mask, need),
                "invalid policy")
        return max(replay(bits & mask, need - {x}, ticks + 1)
                   for x, bits in masks[choice[2]].items() if bits & mask)

    require(max(replay(full, targets, t) for t in (0, 1)) == pub["limit"], "slack")
