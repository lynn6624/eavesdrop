"""Offline generator audit. Run with python -m listen.audit.run from repo root."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
import gzip
from hashlib import sha256
from itertools import combinations
import json
import os
from pathlib import Path
import random
import sys
import subprocess
from time import perf_counter

from .verifier import candidates, observe

PRODUCTION = Path(os.environ.get("LANG_PUZZLES_PRODUCTION", Path(__file__).resolve().parents[1])).resolve()
sys.path.insert(0, str(PRODUCTION))
import engine
import gen
import solver


THEMES = ("ferry", "starport", "nightmarket")
# AUDIT_LEVELS=expert 只跑 expert；默认三档，跟历史批次可配对
AUDIT_LEVELS = tuple(os.environ.get("AUDIT_LEVELS", "easy,normal,hard").split(","))
STRATA = [(theme, level, kind) for theme in THEMES for level in AUDIT_LEVELS
          for kind in (("none", "liar", "muddle") if gen.LEVELS[level].get("tricks") else ("none",))]
ALPHABETS = ("hanzi", "symbol", "emoji")
POLICIES = ("shuffle", "mixed", "adaptive")
COVERAGE_RULES = (
    "谁跟谁有关系，台词里一定有人用这门话说过",
    "谁跟谁有关系，台词里一定有说真话的人用这门话说过",
)


def player_view(fixture, picked, coverage=None):
    if coverage is None:
        coverage = any(rule in line for line in engine.rule_card(fixture) for rule in COVERAGE_RULES)
    return observe(fixture, picked, relationship_coverage=coverage)


def fingerprint(data):
    content = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(content.encode("utf-8")).hexdigest()



def original(fixture, picked):
    heard = {p: [] for p in fixture["utterances"]}
    for p, i in picked:
        heard[p].append(i)
    return sorted(solver.solve(fixture, heard=heard)[0])


def public_order(initial):
    """Interleave evidence types, ranking the hint and visible-item speakers."""
    cast_rank = {p: i for i, p in enumerate(initial.people)}
    visible = dict(initial.items)
    hinted = {p for a, b, _ in initial.hints for p in (a, b)}
    ownership = [(p, i) for p, i, n in initial.lengths if n != 3]
    relation = [(p, i) for p, i, n in initial.lengths if n == 3]
    ownership.sort(key=lambda s: (s[1], s[0] not in visible, cast_rank[s[0]]))
    relation.sort(key=lambda s: (s[1], s[0] not in hinted, cast_rank[s[0]]))
    order = []
    while ownership or relation:
        if ownership:
            order.append(ownership.pop(0))
        if relation:
            order.append(relation.pop(0))
    return order


def adaptive_slots(initial, read_view):
    """Pick numbered lines from the opening card and the evolving transcript."""
    pending = {(p, i): size for p, i, size in initial.lengths}
    order = public_order(initial)
    picked = []
    view = initial
    for _ in range(min(initial.budget, len(pending))):
        keys = set(initial.clue[:2])
        leads = {word for p, _, words in view.heard if len(words) == 3
                 and initial.sender in words and keys.intersection(words)
                 for word in (p, *words) if word in initial.people}
        seen = Counter((p, len(words)) for p, _, words in view.heard)
        rank = {slot: i for i, slot in enumerate(order)}

        def priority(slot):
            p, _ = slot
            size = pending[slot]
            return (seen[p, size], p not in leads, rank[slot])

        slot = min(pending, key=priority)
        del pending[slot]
        picked.append(slot)
        view = read_view(picked)
    return picked


def containment(public, production):
    """Classify candidate containment and its effect on singleton decisions."""
    missing = sorted(set(public) - set(production))
    extra = sorted(set(production) - set(public))
    return {
        "missing_legal": missing,
        "extra_production": extra,
        "conservative_rejection": len(public) == 1 and len(production) > 1 and not missing,
        "dangerous_singleton": len(production) == 1 and production != public,
    }


def verify(fixture, extended=False):

    initial = player_view(fixture, ())
    slots = tuple((p, i) for p, i, _ in initial.lengths)
    all_slots = frozenset(slots)
    budget = min(initial.budget, len(slots))
    read = {}

    def project(picked):
        return player_view(fixture, picked, initial.relationship_coverage)

    def check(picked):
        picked = frozenset(picked)
        if picked not in read:
            view = project(picked)
            read[picked] = {
                "public": sorted(candidates(view, exhaustive=view.relationship_coverage)),
                "coverage": sorted(candidates(view, exhaustive=True)),
                "open": sorted(candidates(view, exhaustive=False)),
                "original": original(fixture, picked),
            }
        return read[picked]

    full = check(all_slots)
    # Policies pick from the opening observation. The shuffle uses a fixed PRNG
    # independent of the generation seed or any hidden data.
    random_order = list(slots)
    random.Random(48139).shuffle(random_order)
    policies = {"shuffle": random_order, "mixed": public_order(initial),
                "adaptive": adaptive_slots(initial, project)}
    policy_results = {name: check(order[:budget]) for name, order in policies.items()}
    witnesses = dict.fromkeys(full)
    for mode, possible in full.items():
        if len(possible) != 1:
            continue
        for picked, result in read.items():
            if len(picked) == budget and result[mode] == possible:
                witnesses[mode] = sorted(picked)
                break
        if witnesses[mode] is not None or budget == len(slots) - 1:
            continue

        # A greedy deletion pass finds a certificate quickly in many hard
        # rounds. These probes are private to offline existence search.
        keep = set(slots)
        for slot in reversed(public_order(initial)):
            subset = keep - {slot}
            if mode == "original":
                possible_here = original(fixture, subset)
            else:
                coverage = {"public": None, "coverage": True, "open": False}[mode]
                possible_here = sorted(candidates(project(subset), exhaustive=coverage))
            if possible_here == possible:
                keep = subset
                if len(keep) == budget:
                    if check(keep)[mode] == possible:
                        witnesses[mode] = sorted(keep)
                    break

    # For the independent models, monotonicity makes maximum-size subsets
    # sufficient. Only full singletons qualify for a certified path.
    modes = [mode for mode in full if len(full[mode]) == 1 and witnesses[mode] is None]
    if modes or budget == len(slots) - 1:
        for subset in combinations(slots, budget):
            result = check(subset)
            for mode in modes[:]:
                if result[mode] == full[mode]:
                    witnesses[mode] = sorted(subset)
                    modes.remove(mode)
            if not modes and budget != len(slots) - 1:
                break

    extended_begin = perf_counter()
    if extended and budget:
        for count in sorted({1, max(1, budget // 2), max(1, budget - 1)}):
            check(policies["adaptive"][:count])
    extra_seconds = perf_counter() - extended_begin
    tested = {}
    disagreements = []
    for picked, result in read.items():
        classification = containment(result["public"], result["original"])
        phase = "full" if picked == all_slots else "budget" if len(picked) == budget else "partial"
        totals = tested.setdefault(phase, Counter())
        totals.update({
            "views": 1,
            "missing_legal": bool(classification["missing_legal"]),
            "extra_production": bool(classification["extra_production"]),
            "conservative_rejection": classification["conservative_rejection"],
            "dangerous_singleton": classification["dangerous_singleton"],
        })
        if any(result[mode] != result["original"] for mode in ("public", "coverage")):
            disagreements.append({"selected": sorted(picked), "candidates": result, "phase": phase,
                                  "containment": classification})

    compared = {
        "full": full, "policy": policy_results, "witness": witnesses,
        "tested_views": len(read),
        "containment": tested,
        "extra_probe_seconds": extra_seconds,
        "policy_slots": {name: order[:budget] for name, order in policies.items()},
        "drop_one_choices": len(slots) if budget == len(slots) - 1 else None,
        "drop_one": {mode: sum(len(picked) == budget and result[mode] == full["original"]
                               for picked, result in read.items())
                     for mode in full} if budget == len(slots) - 1 else None,
    }
    return compared, disagreements


def run_stratum(job):
    stratum, start, count, tries, extended, require_coverage = job
    theme, level, kind = STRATA[stratum]
    rows, cases = [], []
    while len(rows) < count:
        i = start + len(rows)
        seed = (stratum + 1) * 100_000_000 + i * 10_000
        alphabet = ALPHABETS[i % len(ALPHABETS)]
        begin = perf_counter()
        fixture, answer, acceptance, attempts, accepted_seed = gen.generate(
            theme, seed=seed, alphabet=alphabet, force=kind, tries=tries, **gen.LEVELS[level],
        )
        generated = perf_counter()
        row = dict(theme=theme, level=level, mechanism=kind, alphabet=alphabet, seed=seed,
                   accepted_seed=accepted_seed, attempts=attempts, generation_seconds=generated-begin)
        if fixture:
            observed_coverage = player_view(fixture, ()).relationship_coverage
            if require_coverage and not observed_coverage:
                raise ValueError(f"no public coverage clause for request seed {seed}")
            result, disagreements = verify(fixture, extended)
            row.update(result)
            row["target"] = answer["target"]
            row["fixture_sha256"] = fingerprint(fixture)
            row["content_sha256"] = fingerprint({k: v for k, v in fixture.items() if k != "text"})
            row["relationship_coverage"] = observed_coverage
            row["features"] = {
                "direction": bool(fixture["hints"]),
                "hidden": any(p["item"] is None for p in fixture["cast"]),
                "duplicate": any(len(lines) != len(set(lines)) for lines in fixture["utterances"].values()),
                "tight": fixture["time_limit"] < sum(map(len, fixture["utterances"].values())),
            }
            row["verification_seconds"] = perf_counter() - generated
            if disagreements or any(names != [answer["target"]] for names in result["full"].values()):
                opening = player_view(fixture, ())
                for difference in disagreements:
                    heard = {}
                    for p, line in difference["selected"]:
                        heard.setdefault(p, []).append(line)
                    state = dict(heard=heard, ticks=len(difference["selected"]), over=False)
                    difference["look"] = engine.look_text(fixture, state)
                cases.append(dict(row=row, acceptance=acceptance, fixture=fixture, answer=answer,
                                  opening=asdict(opening), views=disagreements))
        rows.append(row)
    return rows, cases


def summary(rows):
    by = {}
    for theme, level, kind in STRATA:
        group = [r for r in rows if (r["theme"], r["level"], r["mechanism"]) == (theme, level, kind)]
        if not group:
            continue
        accepted = [r for r in group if r["accepted_seed"] is not None]
        drafts = sum(r["attempts"] for r in group)
        def outcome(result, target):
            return "right" if result == [target] else "ambiguous" if len(result) > 1 else "wrong" if result else "empty"
        modes = {}
        for mode in ("public", "coverage", "open", "original"):
            modes[mode] = {
                "full": dict(Counter(outcome(r["full"][mode], r["target"]) for r in accepted)),
                "witness": sum(r["witness"][mode] is not None and r["full"][mode] == [r["target"]]
                               for r in accepted),
                "policy": {name: dict(Counter(outcome(r["policy"][name][mode], r["target"]) for r in accepted))
                           for name in POLICIES},
            }
        by["/".join((theme, level, kind))] = {
            "requests": len(group), "accepted": len(accepted), "drafts": drafts,
            "request_success_rate": len(accepted)/len(group),
            "draft_rejection_rate": (drafts-len(accepted))/drafts,
            "generation_seconds": sum(r["generation_seconds"] for r in group),
            "verification_seconds": sum(r["verification_seconds"] for r in accepted),
            "features": dict(Counter(k for r in accepted for k, v in r["features"].items() if v)),
            "normal_below_half": {mode: sum(r["drop_one"] is not None
                                           and 2*r["drop_one"][mode] < r["drop_one_choices"]
                                           for r in accepted) for mode in modes} if level == "normal" else None,
            "modes": modes,
        }
    return by


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--per-stratum", type=int, default=200)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--tries", type=int, default=3000)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--production-commit", default="HEAD",
                        help="expected Git revision of the production worktree (default: whatever is checked out)")
    parser.add_argument("--extended-views", action="store_true", help="also compare three adaptive prefixes")
    parser.add_argument("--require-coverage", action="store_true", help="require the rendered card to disclose coverage")
    args = parser.parse_args()
    if not (0 <= args.start < 10000 and 0 < args.per_stratum <= 10000-args.start and 0 < args.tries <= 3000):
        parser.error("invalid seed range or retry count")
    def git(*argv):
        return subprocess.check_output(("git", "-C", PRODUCTION, *argv), text=True).strip()

    commit = git("rev-parse", "HEAD")
    if commit != git("rev-parse", args.production_commit):
        parser.error(f"production HEAD is {commit}, expected {args.production_commit}")
    if git("status", "--porcelain", "--", "gen.py", "solver.py", "engine.py", "themes"):
        parser.error("production inputs have local changes")
    args.output.mkdir(parents=True, exist_ok=False)
    jobs = [(s, start, min(5, args.start + args.per_stratum - start),
             args.tries, args.extended_views, args.require_coverage)
            for start in range(args.start, args.start + args.per_stratum, 5) for s in range(len(STRATA))]
    began = perf_counter()
    gathered = []
    case_count = 0
    with ProcessPoolExecutor(max_workers=args.workers) as pool, (
        args.output / "cases.jsonl.gz"
    ).open("wb") as compressed, gzip.GzipFile(fileobj=compressed, mode="wb", mtime=0) as log, (
        args.output / "rounds.jsonl"
    ).open("w", encoding="utf-8") as rounds:
        for batch, cases in pool.map(run_stratum, jobs):
            for case in cases:
                log.write((json.dumps(case, ensure_ascii=False) + "\n").encode())
            for row in batch:
                rounds.write(json.dumps(row, ensure_ascii=False) + "\n")
            gathered.extend(batch)
            case_count += len(cases)
            if len(gathered) % 75 == 0 or len(gathered) == len(STRATA)*args.per_stratum:
                print(f"{len(gathered)} requests, {case_count} case files, {perf_counter()-began:.1f}s", flush=True)
    report = dict(production_commit=commit, extended_views=args.extended_views, start=args.start, per_stratum=args.per_stratum,
                  retry_limit=args.tries, workers=args.workers, wall_seconds=perf_counter()-began, case_rounds=case_count,
                  requests=len(gathered), accepted=sum(r["accepted_seed"] is not None for r in gathered),
                  strata=summary(gathered))
    (args.output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n",
                                               encoding="utf-8")


if __name__ == "__main__":
    main()
