from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import blind
from bench import generate
from policy import solve
from review_trial import report


def views(commands, machine=True):
    output, log = StringIO(), StringIO()
    with patch("blind.secrets.randbits", side_effect=[0, 1]), \
            patch("builtins.input", side_effect=commands), redirect_stdout(output):
        blind.run(machine, log)
    states = output.getvalue()
    if machine:
        states = [json.loads(row) for row in states.splitlines()]
    return states, [json.loads(row) for row in log.getvalue().splitlines()]


class BlindTests(TestCase):
    def test_no_charge_and_no_spoilers(self):
        states, events = views(["look", "rules", "2 0 0", "0 0 2", "1 0 9",
                                "1 0 厄耶", "next", "1 0 1", "quit"])
        self.assertEqual([s["tide"] for s in states], [0]*8 + [1])
        pub = generate(0)[0]
        for s in states:
            self.assertEqual(set(s), set(pub) | {"round", "status", "tide", "bag",
                                                "history", "message", "prompt"})
        self.assertEqual(events[0], dict(event="start", round=1, public=pub))
        self.assertEqual([e["event"] for e in events], ["start", "say", "exit"])
        self.assertIsNone(states[-1]["history"][-1]["item"])
        self.assertEqual(states[-1]["bag"], [])

    def test_two_rounds_from_public_interface(self):
        # 用真实子进程，只读逐行输出，验证输入输出不会缓冲或夹带额外提示。
        with TemporaryDirectory() as tmp:
            log = Path(tmp) / "trial.jsonl"
            command = [sys.executable, str(Path(blind.__file__)), "--json", "--log", str(log)]
            with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  encoding="utf-8") as process:
                def send(line):
                    print(line, file=process.stdin, flush=True)

                for number in (1, 2):
                    state = json.loads(process.stdout.readline())
                    self.assertEqual((state["round"], state["tide"], state["bag"]),
                                     (number, 0, []))
                    tree = solve(state, 7)
                    while tree:
                        i, a, b = tree["say"]
                        send(f"{i+1} {a} {b}")
                        state = json.loads(process.stdout.readline())
                        tree = tree["then"][state["history"][-1]["item"]]
                    self.assertEqual(state["status"], "won")
                    self.assertEqual(blind.SURVEY in state["prompt"], number == 2)
                    send("next" if number == 1 else "feedback 试运行")
                self.assertEqual(process.wait(timeout=5), 0)
            original = log.read_text(encoding="utf-8")
            self.assertEqual(json.loads(original.splitlines()[-1])["feedback"], "试运行")
            failed = subprocess.run(command, input="", capture_output=True, text=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertEqual(log.read_text(encoding="utf-8"), original)

    def test_repeat_loss_and_lock(self):
        states, events = views(["1 1 0"]*8 + ["next", "quit"])
        self.assertEqual(states[7]["status"], "lost")
        self.assertEqual(states[8]["bag"], ["蜡烛"]*7)
        self.assertEqual(states[9]["history"], [])
        self.assertEqual(len([e for e in events if e["event"] == "say"]), 7)

    def test_human_seventh_wins(self):
        text, events = views(["1 0 1", "1 1 0", "1 2 0", "1 6 0",
                              "2 1 0", "2 2 0", "2 8 0", "quit"], machine=False)
        for snippet in ["潮位 7/7", "递来蜡烛", "照着复述", "渡船赶在涨潮前离岸"]:
            self.assertIn(snippet, text)
        self.assertEqual(events[-1]["status"], "won")
        summary = list(report(events))
        self.assertEqual(len(summary), 4)
        self.assertIn("首件后新增目标 2/2", summary[2])
        self.assertIn("首件后新增目标 2/2", summary[3])

    def test_first_visited_is_not_always_stall_one(self):
        _, events = views(["2 0 1"]*7 + ["next", "quit"])
        summary = list(report(events))
        self.assertTrue(summary[2].startswith("摊 2"))
        self.assertIn("未开口", summary[3])
        self.assertIn("中途退出", summary[-1])
