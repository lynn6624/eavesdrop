"""Two short counterexamples for solver containment on d3c8073."""
import argparse
import json

from .run import gen, original, player_view, solver
from .verifier import candidates


def fixture():
    # World: A is S's mentor, D is C's chief. B's actual item is blue/key.
    # Lexicon: i=SELF, h=HAVE, r=mentor, q=chief, x=red, y=map.
    # The hint pins q and the direction of relationship grammar, leaving r unpinned.
    return {
        "sender": "S",
        "clue": "i r h x y",
        "cast": [
            {"name": "A", "item": ["red", "map"]},
            {"name": "B", "item": ["blue", "key"]},
            {"name": "C", "item": ["blue", "map"]},
            {"name": "D", "item": ["red", "key"]},
        ],
        "inventory": {
            "axes": [
                {"label": "颜色", "values": ["red", "blue"]},
                {"label": "物件", "values": ["map", "key"]},
            ],
            "relations": ["friend", "mentor", "chief"],
            "directed": ["mentor", "chief"],
        },
        "hints": [{"a": "D", "b": "C", "rel": "chief"}],
        "tricks": ["liar", "muddle"],
        "utterances": {"A": ["i r S"], "B": ["S r A", "i h x y"], "C": ["D q i"], "D": []},
        "time_limit": 4,
        "text": gen.load_theme("ferry"),
    }


def run(false_singleton=False):
    """Return (fixture, independent, production, production_without_lie_check)."""
    round_data = fixture()
    if false_singleton:
        round_data["utterances"]["C"].append("B r S")
        round_data["time_limit"] = 5
    slots = [(p, i) for p, lines in round_data["utterances"].items() for i in range(len(lines))]
    view = player_view(round_data, slots)
    if not view.relationship_coverage:
        raise SystemExit("The production rule card must state relationship coverage (d3c8073 or later).")
    public = sorted(candidates(view))
    production = original(round_data, slots)
    relaxed = sorted(solver.solve(round_data, lie_check=False)[0])
    return round_data, public, production, relaxed


# What d3c8073 produced before the direction fix (0c7370c). Kept to reproduce the history.
HISTORY = {False: (["A"], [], ["A"]), True: (["A", "B"], ["B"], ["A", "B"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--false-singleton", action="store_true",
                        help="add one line to turn rejection into false certification")
    parser.add_argument("--history", action="store_true",
                        help="assert the d3c8073 bug (point LANG_PUZZLES_PRODUCTION at that worktree); "
                             "default asserts the fix")
    args = parser.parse_args()
    round_data, public, production, relaxed = run(args.false_singleton)
    print(json.dumps({"fixture": round_data, "independent": public, "production": production,
                      "production_without_lie_check": relaxed}, ensure_ascii=False, indent=2))
    if args.history:
        assert (public, production, relaxed) == HISTORY[args.false_singleton]
    else:
        # Regression: the production solver keeps every legal candidate and adds none here.
        assert production == public, (production, public)


if __name__ == "__main__":
    main()
