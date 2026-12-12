"""Reproducible comparisons, one equally weighted observation per public board."""

import argparse
from collections import Counter
import json
from random import Random

from generate import ambiguous, generate, projections
from model import planner, split, vocabulary, words, worlds


def run(pub, key, rows, best, mode, seed):
    pos, actual = key
    names = words(pub)
    missing = frozenset(pub["want"])
    remaining = list(range(len(names)))
    stalls = pub["stalls"]
    rng = Random(f"random-baseline-{seed}")
    # All try verb-first, reversing on echo without changing the noun.
    ticks = pos
    while missing:
        if mode == "random":
            i = rng.choice(remaining)
        elif mode == "sweep":
            stall = next(s for s in stalls if missing.intersection(s["items"]))
            i = next(names.index(w) for part in stall["parts"] for w in part
                     if names.index(w) in remaining)
        elif mode == "greedy":
            i = max(remaining, key=lambda j: sum(r[j] in missing for r in rows))
        elif mode == "policy":
            i = best(rows, missing)[2]
        else:
            raise ValueError(mode)
        remaining.remove(i)
        item = actual[i]
        ticks += 1
        missing -= {item}
        rows = tuple(r for r in rows if r[i] == item)
    return ticks


def measure(seed):
    pub, key, tries = generate(seed)
    best, choices = planner()
    rows = worlds(pub)
    n = len(rows)
    need = frozenset(pub["want"])
    values = list(choices(rows, need))
    worst, total, first = min(values)
    groups = split(rows, first)
    hits = [sum(r[i] in need for r in rows) for i in range(len(rows[0]))]
    size = [sum(len(g)**2 for g in split(rows, i).values()) for i in range(len(hits))]
    ties = [i for w, t, i in values if (w, t) == (worst, total)]
    a, b = map(vocabulary, pub["stalls"])
    # Independent private projections before and after the best local observation.
    cross = list(projections(pub, rows))
    fields = dict(tries=tries, worlds=n, limit=pub["limit"],
                  prior=sum(p for p, q in cross)/2, after=sum(q for p, q in cross)/2,
                  unresolved=sum(len(g) for g in groups.values() if ambiguous(g, need))/n,
                  dictionaries_left=size[first]/n,
                  worst_gap=max(w for w, t, i in values)-worst,
                  mean_range=(max(t for w, t, i in values)-min(t for w, t, i in values))/n,
                  below_top_hit=max(hits[i] for i in ties) < max(hits),
                  not_max_info=min(size[i] for i in ties) > min(size),
                  all_top_hit=min(hits[i] for i in ties) == max(hits),
                  shared_first=words(pub)[first] in a & b,
                  expected=total/n + 0.5)
    greedy = [run(pub, (0, row), rows, None, "greedy", seed) for row in rows]
    fields["greedy_not_safe"] = max(greedy) > worst
    fields["greedy_exact_win"] = sum(t + pos <= pub["limit"]
                                     for t in greedy for pos in (0, 1))/(2*n)
    fields["greedy_expected"] = sum(greedy)/n + 0.5
    for mode in ("random", "sweep", "greedy", "policy"):
        ticks = run(pub, key, rows, best, mode, seed)
        fields[mode + "_win"] = ticks <= pub["limit"]
        fields[mode + "_ticks"] = ticks
    return fields


def report(start, count):
    samples = [measure(i) for i in range(start, start + count)]
    means = {k: round(sum(row[k] for row in samples)/count, 5) for k in samples[0]}
    hist = {k: dict(sorted(Counter(r[k] for r in samples).items()))
            for k in ("limit", "worlds", "worst_gap", "policy_ticks")}
    return dict(start=start, count=count, means=means, hist=hist,
                max_attempts=max(r["tries"] for r in samples))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--count", type=int, default=16)
    args = parser.parse_args()
    if args.count < 1:
        parser.error("count must be positive")
    print(json.dumps(report(args.start, args.count), ensure_ascii=False))
