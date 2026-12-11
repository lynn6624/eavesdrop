"""Compare immutable audit cohorts using their generation request seeds."""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path

from .run import POLICIES, STRATA, containment

MODES = ("public", "coverage", "open", "original")
CONFIG = ("theme", "level", "mechanism", "alphabet")


def load_rows(directory):
    compressed = directory / "rounds.jsonl.gz"
    if compressed.exists():
        source = gzip.open(compressed, "rt", encoding="utf-8")
    else:
        source = (directory / "rounds.jsonl").open(encoding="utf-8")
    rows = {}
    with source:
        for line in source:
            row = json.loads(line)
            seed = row["seed"]
            if seed in rows:
                raise ValueError(f"duplicate request seed {seed}")
            rows[seed] = row
    return rows


def outcome(row, mode, policy=None):
    if row["accepted_seed"] is None:
        return "rejected"
    pool = row["full"] if policy is None else row["policy"][policy]
    names = pool[mode]
    if names == [row["target"]]:
        return "right"
    if len(names) > 1:
        return "ambiguous"
    return "wrong" if names else "empty"


def solver_agreement(rows):
    named = {}
    for label in ("full", *POLICIES):
        totals = Counter()
        for row in rows:
            result = row["full"] if label == "full" else row["policy"].get(label)
            if result is None:
                continue
            verdict = containment(result["public"], result["original"])
            totals["views"] += 1
            totals.update({metric: bool(value) for metric, value in verdict.items()})
        if totals:
            named[label] = dict(totals)

    phases = {}
    affected = Counter()
    for row in rows:
        row_totals = Counter()
        for phase, data in row.get("containment", {}).items():
            phases.setdefault(phase, Counter()).update(data)
            row_totals.update(data)
        affected.update({key: bool(value) for key, value in row_totals.items() if key != "views"})
    return {"full_and_policy_endpoints": named, "all_tested_by_phase": phases,
            "rounds_affected_across_all_tests": affected}


def counts(rows):
    accepted = [r for r in rows if r["accepted_seed"] is not None]
    drafts = sum(r["attempts"] for r in rows)
    return {
        "requests": len(rows), "accepted": len(accepted), "drafts": drafts,
        "draft_rejections": drafts - len(accepted),
        "generation_seconds": round(sum(r["generation_seconds"] for r in rows), 3),
        "verification_seconds": round(sum(r["verification_seconds"] for r in accepted), 3),
        "coverage_on_card": sum(r.get("relationship_coverage", False) for r in accepted),
        "production_solver_agreement": solver_agreement(accepted),
        "modes": {
            mode: {
                "full": dict(Counter(outcome(r, mode) for r in rows)),
                "with_path": sum(outcome(r, mode) == "right" and r["witness"][mode] is not None for r in accepted),
                "policy_on_coherent_rounds": {
                    policy: sum(outcome(r, mode, policy) == "right" for r in accepted
                                if outcome(r, mode) == "right" and policy in r["policy"])
                    for policy in POLICIES if any(policy in r["policy"] for r in accepted)
                },
            }
            for mode in MODES if accepted and mode in accepted[0]["full"]
        },
    }


def paired(before, after):
    if before.keys() != after.keys():
        raise ValueError("paired input cohorts must have identical seed sets")
    pairs = [(b, after[seed]) for seed, b in before.items()]
    if any(tuple(b[k] for k in CONFIG) != tuple(a[k] for k in CONFIG) for b, a in pairs):
        raise ValueError("a paired request changed its theme, difficulty, mechanism or alphabet")
    accepted = [(b, a) for b, a in pairs if b["accepted_seed"] is not None and a["accepted_seed"] is not None]
    common = [(b, a) for b, a in accepted
              if b.get("content_sha256") and b["content_sha256"] == a.get("content_sha256")]
    transitions = {}
    for mode in MODES:
        if accepted and mode in accepted[0][0]["full"] and mode in accepted[0][1]["full"]:
            transitions[mode] = dict(Counter(
                outcome(b, mode) + " -> " + outcome(a, mode) for b, a in pairs
            ))
    return {
        "same_accepted_seed": sum(b["accepted_seed"] == a["accepted_seed"] for b, a in accepted),
        "same_non_text_fixture": len(common) if any(b.get("content_sha256") for b, _ in accepted) else None,
        "full_transitions": transitions,
        "same_fixture_solver_policy_changed": {
            policy: sum(b["policy_slots"][policy] == a["policy_slots"][policy]
                        and b["policy"][policy]["original"] != a["policy"][policy]["original"]
                        for b, a in common)
            for policy in POLICIES
        } if common else {},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, default=Path(__file__).with_name("results"))
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--fixed", type=Path, required=True)
    parser.add_argument("--fresh", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    history, baseline, fixed, fresh = map(load_rows, (args.history, args.baseline, args.fixed, args.fresh))
    if (baseline.keys() | history.keys()) & fresh.keys():
        parser.error("fresh requests overlap the paired sample")
    report = {
        "prior_verifier_to_current_on_baseline": paired(history, baseline),
        "baseline_to_fixed_on_paired_seeds": paired(baseline, fixed),
        "prior_verifier": counts(history.values()),
        "baseline": counts(baseline.values()),
        "fixed": counts(fixed.values()),
        "fresh": counts(fresh.values()),
        "strata": {},
    }
    for theme, level, mechanism in STRATA:
        key = (theme, level, mechanism)
        report["strata"]["/".join(key)] = {
            label: counts([r for r in cohort.values() if tuple(r[k] for k in CONFIG[:3]) == key])
            for label, cohort in (("prior_verifier", history), ("baseline", baseline),
                                  ("fixed", fixed), ("fresh", fresh))
        }
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
