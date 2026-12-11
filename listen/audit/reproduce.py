"""Recompute one saved candidate discrepancy, without generating a new round."""
import argparse
import gzip
import json
from pathlib import Path

from .run import engine, original, player_view
from .verifier import candidates


def replay(case, index):
    fixture = case["fixture"]
    saved = case["views"][index]
    picked = [tuple(slot) for slot in saved["selected"]]
    view = player_view(fixture, picked)
    if view.relationship_coverage != case['opening'].get('relationship_coverage', False):
        raise AssertionError('use the production revision that supplied the saved rule card')
    actual = {
        "public": sorted(candidates(view)),
        "coverage": sorted(candidates(view, exhaustive=True)),
        "original": original(fixture, picked),
        "open": sorted(candidates(view, exhaustive=False)),
    }
    if len(picked) <= view.budget:
        state = {"heard": {}, "ticks": 0, "over": False, "pending": None}
        for speaker, slot in picked:
            engine.do_listen(fixture, state, speaker, slot + 1)
        if engine.look_text(fixture, state) != saved["look"]:
            raise AssertionError("the numbered listen replies no longer match the saved observation")
    return {mode: actual[mode] for mode in saved['candidates']}, saved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seed", type=int, help="initial generation request seed")
    parser.add_argument("--view", type=int, default=0)
    parser.add_argument("--archive", type=Path, default=Path(__file__).with_name("results") / "cases.jsonl.gz")
    args = parser.parse_args()
    with gzip.open(args.archive, "rt", encoding="utf-8") as archive:
        for line in archive:
            case = json.loads(line)
            if case["row"]["seed"] == args.seed:
                break
        else:
            parser.error("seed not found")
    if not 0 <= args.view < len(case["views"]):
        parser.error(f"view must be in [0, {len(case['views'])})")
    actual, saved = replay(case, args.view)
    stat = case["row"]
    print(saved["look"])
    print(json.dumps({
        "seed": args.seed, "accepted_seed": stat["accepted_seed"], "target": case["answer"]["target"],
        "view": args.view, "view_count": len(case["views"]),
        "within_budget": len(saved["selected"]) <= case["fixture"]["time_limit"],
        "expected": saved["candidates"], "actual": actual,
    }, ensure_ascii=False, indent=2))
    if actual != saved["candidates"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
