import json
from pathlib import Path
import subprocess
import sys
from unittest import TestCase
from unittest.mock import patch

from bench import run
from blind import Game, render
from generate import generate, screen
from model import planner, split, vocabulary, words, worlds
from verify import certify, enumerate_keys


class Verification(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pub, cls.key, _ = generate(1)

    def test_public_certificate_and_mutations(self):
        pub = self.pub
        rows, best, values = screen(pub)
        certify(pub, rows, best, values)
        with self.assertRaisesRegex(ValueError, "candidate mismatch"):
            certify(pub, rows[:-1], best, values)
        with self.assertRaisesRegex(ValueError, "action costs"):
            certify(pub, rows, best, values[1:])
        with self.assertRaisesRegex(ValueError, "budget"):
            certify(dict(pub, limit=pub["limit"]-1), rows, best, values)
        with self.assertRaisesRegex(ValueError, "invalid policy"):
            certify(pub, rows, lambda *_: (1, 1, -1), values)

    def test_probe_choice_witness(self):
        pub, _, _ = generate(18)
        rows, _, values = screen(pub)
        score = {i: (w, total) for w, total, i in values}
        self.assertEqual(len(rows), 16)
        self.assertEqual(score[1], (6, 82))
        self.assertEqual(score[2], (6, 84))
        self.assertEqual(score[7], (7, 84))
        for i, hits, size in [(1, 8, 88), (2, 12, 96), (7, 8, 64)]:
            self.assertEqual(sum(r[i] in pub["want"] for r in rows), hits)
            self.assertEqual(sum(len(g)**2 for g in split(rows, i).values()), size)

    def test_complete_songs_not_admitted(self):
        pub = self.pub
        _, key = self.key
        reverse = dict(zip(key, words(pub)))
        full = [dict(s, parts=[[reverse[x] for x in s["items"]]]) for s in pub["stalls"]]
        self.assertIsNone(screen(dict(pub, stalls=full)))

    def test_all_keys_both_orders_through_game(self):
        for seed in (0, 1, 7, 12):
            game = Game(1, seed)
            pub = game.pub
            best, _ = planner()
            keys = tuple(sorted(enumerate_keys(pub)))
            self.assertEqual(keys, worlds(pub))
            costs = []
            for key in keys:
                for order in (0, 1):
                    game.key = order, key
                    game.bag, game.history, game.status = [], [], "playing"
                    rows, need = keys, frozenset(pub["want"])
                    pos = 0
                    while game.status == "playing":
                        i = best(rows, need)[2]
                        stall = next(j for j, s in enumerate(pub["stalls"], 1)
                                     if game.names[i+1] in vocabulary(s))
                        pair = f"{i+1} 0" if pos else f"0 {i+1}"
                        game.say(f"{stall} {pair}")
                        item = game.history[-1]["item"]
                        if item is None:
                            self.assertEqual(len(game.history), 1)
                            pos = 1
                        else:
                            rows = split(rows, i)[item]
                            need -= {item}
                    self.assertEqual(game.status, "won")
                    self.assertEqual(run(pub, game.key, keys, best, "policy", seed),
                                     len(game.history))
                    costs.append(len(game.history))
            self.assertEqual(max(costs), pub["limit"])
            self.assertEqual(sum(costs), 2*best(keys, frozenset(pub["want"]))[1] + len(keys))

    def test_independent_gate_fails_closed(self):
        with patch("generate.certify", side_effect=ValueError("invalid")):
            with self.assertRaisesRegex(ValueError, "invalid"):
                generate(1)

    def test_cross_stall_and_input(self):
        game = Game(1, 1)
        a, b = map(vocabulary, game.pub["stalls"])
        bad = game.names.index(next(iter(b - a)))
        for line in ("", "1 0 0", "2 -2 0", f"1 {bad} 0", "1 2 3", "3 0 1"):
            with self.assertRaises(ValueError):
                game.say(line)
        self.assertFalse(game.history)
        i = game.names.index(next(iter(a & b)))
        for s in (1, 2):
            game.say(f"{s} 0 {i}" if game.key[0] == 0 else f"{s} {i} 0")
        self.assertEqual(game.bag[0], game.bag[1])
        self.assertEqual(render(game.view()).count("首尾相接"), 2)

    def test_cli_public_only_two_rounds(self):
        lines = ["rules", "look", "1 0 0", "quit"]
        script = str(Path(__file__).with_name("blind.py"))
        cmd = [sys.executable, script, "--json"]
        out = subprocess.check_output(cmd, text=True, input="\n".join(lines)+"\n", timeout=10)
        for line in out.splitlines():
            state = json.loads(line)
            self.assertEqual(state["tide"], 0)
            self.assertEqual(set(state), {"verb", "words", "stalls", "want", "limit",
                                          "round", "history", "tide", "bag", "status",
                                          "message", "prompt"})
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.PIPE,
                              encoding="utf-8") as proc:
            for number in (1, 2):
                state = json.loads(proc.stdout.readline())
                self.assertEqual(state["round"], number)
                self.assertEqual(state["history"], [])
                word = state["stalls"][0]["parts"][0][0]
                for _ in range(state["limit"] + 1):
                    print("1 0", state["words"].index(word), file=proc.stdin, flush=True)
                    state = json.loads(proc.stdout.readline())
                self.assertEqual(state["status"], "lost")
                self.assertEqual(state["tide"], state["limit"])
                print("next" if number == 1 else "done", file=proc.stdin, flush=True)
            self.assertEqual(proc.wait(timeout=5), 0)
