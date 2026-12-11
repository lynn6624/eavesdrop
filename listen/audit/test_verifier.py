from itertools import product
import json
from pathlib import Path
import unittest

from listen import engine

from .verifier import candidates, observe


def puzzle():
    return {
        "sender": "S", "clue": "i r h x y",
        "cast": [
            {"name": "A", "item": ["red", "map"]},
            {"name": "B", "item": ["red", "map"]},
            {"name": "C", "item": ["blue", "map"]},
        ],
        "inventory": {
            "axes": [{"values": ["red", "blue"]}, {"values": ["map", "key"]}],
            "relations": ["friend", "mentor"], "directed": ["mentor"],
        },
        "utterances": {"A": ["i r S"], "B": [], "C": ["i h z y"]},
        "time_limit": 2,
    }


def full(fixture):
    return observe(fixture, [(p, i) for p, lines in fixture["utterances"].items()
                             for i in range(len(lines))])


class VerifierTests(unittest.TestCase):
    def test_item_strings_reveal_exactly_the_visible_tuple(self):
        themes = Path(engine.HERE) / "themes"
        for theme_path in sorted(themes.glob("*.json")):
            with self.subTest(theme=theme_path.stem):
                theme = json.loads(theme_path.read_text(encoding="utf-8"))
                tuples = list(product(*(axis["values"] for axis in theme["axes"])))
                visible = {theme["item_text"].format(*item) for item in tuples}
                self.assertEqual(len(visible), len(tuples))
                self.assertNotIn(theme["hidden_text"], visible)

    def test_unmentioned_relationship_and_hidden_item(self):
        fixture = puzzle()
        self.assertEqual(candidates(full(fixture)), {"A", "B"})
        self.assertEqual(candidates(full(fixture), exhaustive=True), {"A"})
        fixture["cast"][0]["item"] = None
        fixture["utterances"]["A"].append("i h z y")
        self.assertEqual(candidates(full(fixture), exhaustive=True), set())

    def test_coverage_from_the_observed_card_can_be_overridden_for_controls(self):
        fixture = puzzle()
        disclosed = observe(fixture, [("A", 0), ("C", 0)], relationship_coverage=True)
        self.assertEqual(candidates(disclosed), {"A"})
        self.assertEqual(candidates(disclosed, exhaustive=False), {"A", "B"})
        partial = observe(fixture, [("A", 0)], relationship_coverage=True)
        # The remaining unheard own sentence cannot attest to another relation.
        self.assertEqual(candidates(partial), {"A"})

    def test_speaker_must_use_self_in_relation_statement(self):
        fixture = puzzle()
        fixture["utterances"]["A"] = ["A r S"]
        self.assertEqual(candidates(full(fixture)), set())

    def test_word_order_and_direction_with_hint(self):
        fixture = puzzle()
        fixture["clue"] = "r i x h y"
        fixture["hints"] = [{"a": "C", "b": "B", "rel": "mentor"}]
        fixture["utterances"] = {
            "A": ["r i S"], "B": ["r C i", "x h i y"], "C": ["r S i", "z h i y"],
        }
        self.assertEqual(candidates(full(fixture), exhaustive=True), {"A"})
        fixture["utterances"]["A"] = ["r S i"]
        self.assertEqual(candidates(full(fixture), exhaustive=True), set())

    def test_hint_requires_a_truthful_relation_slot(self):
        fixture = puzzle()
        fixture["hints"] = [{"a": "B", "b": "C", "rel": "mentor"}]
        self.assertTrue(candidates(observe(fixture, ())))
        self.assertFalse(candidates(full(fixture)))

    def test_liar_cannot_make_a_true_claim(self):
        fixture = puzzle()
        fixture["liar_rule"] = "one"
        fixture["utterances"]["C"] = []
        fixture["utterances"]["B"] = ["i h x y"]
        # A's lie cannot be the only true statement connecting the candidate
        # to the sender. B's claim matches the clue and B visibly shares A's item.
        self.assertEqual(candidates(full(fixture), exhaustive=True), set())
        fixture["liar_rule"] = "maybe"
        self.assertEqual(candidates(full(fixture), exhaustive=True), {"A"})
        fixture["liar_rule"] = "one"
        fixture["utterances"]["B"] = ["i h z y"]
        self.assertEqual(candidates(full(fixture), exhaustive=True), {"A"})

    def test_liar_may_hide_an_item_but_cannot_echo_a_true_relation(self):
        fixture = puzzle()
        fixture["liar_rule"] = "one"
        fixture["cast"][1]["item"] = None
        fixture["utterances"]["C"] = []
        fixture["utterances"]["B"] = ["i h x y"]
        self.assertEqual(candidates(full(fixture), exhaustive=True), {"A"})
        fixture["utterances"]["B"].append("A r S")
        self.assertEqual(candidates(full(fixture), exhaustive=True), set())

    def test_muddle_echo_and_unheard_content(self):
        fixture = puzzle()
        fixture["tricks"] = ["muddle"]
        fixture["utterances"]["C"] = ["i h x y", "i h z y"]
        self.assertEqual(candidates(full(fixture), exhaustive=True), {"A"})
        picked = [("A", 0), ("C", 0)]
        before = observe(fixture, picked)
        fixture["utterances"]["C"][1] = "i h x y"
        self.assertEqual(before, observe(fixture, picked))
        self.assertEqual(candidates(before, exhaustive=True), {"A"})
        self.assertEqual(candidates(full(fixture), exhaustive=True), set())

    def test_containment_reports_false_elimination_and_extra_candidates_separately(self):
        from .run import containment

        self.assertTrue(containment(["A"], ["A", "B"])["conservative_rejection"])
        narrowed = containment(["A", "B"], ["A"])
        self.assertEqual(narrowed["missing_legal"], ["B"])
        self.assertTrue(narrowed["dangerous_singleton"])
        rejected = containment(["A"], [])
        self.assertEqual(rejected["missing_legal"], ["A"])
        self.assertFalse(rejected["dangerous_singleton"])
        accepted_impossible = containment([], ["A"])
        self.assertFalse(accepted_impossible["missing_legal"])
        self.assertTrue(accepted_impossible["dangerous_singleton"])

    def test_engine_budget_and_numbered_listen(self):
        fixture = puzzle()
        fixture["utterances"]["C"].append("i h z y")
        fixture["text"] = {
            "clock": dict.fromkeys(("label", "zero", "low", "half", "plenty"), ""),
            "endings": {"timeout": "timeout", "right": "right"}, "confirm": "{name}",
            "reveal": "{relation} {item}", "clue_name": "letter", "place": "place",
        }
        state = {"heard": {}, "ticks": 0, "over": False, "pending": None}
        engine.do_listen(fixture, state, "C", 2)
        engine.do_listen(fixture, state, "C", 2)
        self.assertEqual(state["heard"], {"C": [1]})
        self.assertEqual(state["ticks"], 2)
        answer = {"target": "A", "decoys": [], "target_item": "map", "relation": "friend"}
        engine.do_give(fixture, state, "A", answer)
        engine.do_give(fixture, state, "A", answer)
        self.assertEqual(state["ending"], "right")
        state = {"heard": {}, "ticks": 2, "over": False, "pending": None}
        # #16: the first listen past the budget only warns; the second one times out.
        self.assertIn("这一下没有听", engine.do_listen(fixture, state, "A", 1))
        self.assertFalse(state["over"])
        self.assertEqual(state["ticks"], 2)
        self.assertEqual(engine.do_listen(fixture, state, "A", 1), "timeout")
        self.assertEqual(state["ending"], "timeout")



class DirectionRegressionTests(unittest.TestCase):
    def test_reversed_lie_with_unpinned_word(self):
        from .reproduce_direction import run
        for false_singleton, want in ((False, ["A"]), (True, ["A", "B"])):
            with self.subTest(false_singleton=false_singleton):
                _, public, production, _ = run(false_singleton)
                self.assertEqual(public, want)
                self.assertEqual(production, public)

if __name__ == "__main__":
    unittest.main()
