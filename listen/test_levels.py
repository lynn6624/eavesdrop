"""难度档在每个入口都要一模一样：gen.py 命令行（出题和 --stats）、engine.py 命令行、MCP new_game、网页 POST /play。

以前 gen.py 的 main() 手动挑几个旋钮传，expert 新加的 vis_decoy / expose / disguise / card / slack / visible
都没传到，命令行出的 expert 跟网页、MCP 出的不是同一种题。这里把 generate 换成录音机，比对每个入口实际传了什么。
"""
import inspect
import io
import json
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import engine
import gen
import server

SIG = inspect.signature(gen.generate)
# 每局各不相同、跟难度无关的参数
PER_GAME = {"theme", "seed", "alphabet", "tries", "force"}


def knobs(args, kwargs):
    b = SIG.bind(*args, **kwargs)
    b.apply_defaults()
    return {k: v for k, v in b.arguments.items() if k not in PER_GAME}


def expected(level):
    return knobs(("ferry",), gen.LEVELS[level])


class LevelConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.calls = []

        def fake(*args, **kwargs):
            self.calls.append(knobs(args, kwargs))
            return None, None, None, 1, None
        patcher = mock.patch.object(gen, "generate", side_effect=fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def take(self):
        self.assertTrue(self.calls, "generate 没被调用")
        got, self.calls = self.calls, []
        return got

    def test_public_build_has_only_regular_levels(self):
        # 公开版只带四个正式难度；实验档留在内部仓库
        self.assertEqual(list(gen.LEVELS), ["easy", "normal", "hard", "expert"])
        for level in gen.LEVELS:
            self.assertNotIn("plus", gen.LEVELS[level])

    def test_every_level_is_known_everywhere(self):
        levels = set(gen.LEVELS)
        tool = next(t for t in server.TOOLS if t["name"] == "new_game")
        self.assertEqual(set(tool["inputSchema"]["properties"]["level"]["enum"]), levels)
        html = (Path(server.__file__).parent / "replay.html").read_text(encoding="utf-8")
        for level in levels:
            self.assertIn(f'value="{level}"', html)

    def test_gen_cli(self):
        for level in gen.LEVELS:
            with self.subTest(level=level), redirect_stdout(io.StringIO()):
                out = Path(self.temp.name)
                gen.main(["--level", level, "--out", str(out / "r.json"), "--answer", str(out / "a.json")])
                self.assertEqual(self.take(), [expected(level)])

    def test_gen_cli_stats(self):
        for level in gen.LEVELS:
            with self.subTest(level=level), redirect_stdout(io.StringIO()):
                gen.main(["--level", level, "--stats", "--tries", "3", "--seed", "1"])
                self.assertEqual(self.take(), [expected(level)] * 3)

    def test_level_overrides_single_knobs(self):
        with redirect_stdout(io.StringIO()):
            gen.main(["--level", "expert", "--people", "3", "--visible", "1", "--stats", "--tries", "1"])
        self.assertEqual(self.take(), [expected("expert")])

    def test_engine_cli(self):
        for level in gen.LEVELS:
            argv = ["engine.py", "--save", str(Path(self.temp.name) / "g.sqlite3"), "new", "--level", level]
            with self.subTest(level=level), mock.patch.object(sys, "argv", argv), self.assertRaises(SystemExit):
                engine.main()
            self.assertEqual(self.take(), [expected(level)])

    def test_mcp_new_game(self):
        for level in gen.LEVELS:
            with self.subTest(level=level), self.assertRaises(RuntimeError):
                server.new_game({"theme": "ferry", "level": level})
            self.assertEqual(self.take(), [expected(level)])

    def test_web_play(self):
        old = server.DB_PATH, server.INVITE
        self.addCleanup(lambda: (setattr(server, "DB_PATH", old[0]), setattr(server, "INVITE", old[1])))
        server.DB_PATH = Path(self.temp.name) / "w.sqlite3"
        server.INVITE = None
        server.db().close()
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        for level in gen.LEVELS:
            req = Request(f"http://127.0.0.1:{httpd.server_port}/play",
                          data=json.dumps({"theme": "ferry", "level": level}).encode(),
                          headers={"Content-Type": "application/json"})
            with self.subTest(level=level):
                try:
                    urlopen(req, timeout=30).close()
                except HTTPError:
                    pass          # 假 generate 不出题，服务器会报错；这里只看它传了什么
                self.assertEqual(self.take(), [expected(level)])

    def test_unknown_level(self):
        with self.assertRaises(ValueError):
            gen.level_params("impossible")
        with self.assertRaises(ValueError):
            server.new_game({"theme": "ferry", "level": "impossible"})


class ExpertCliRealTests(unittest.TestCase):
    """不用假 generate：命令行真的出一局 expert，看新旋钮落到题面上。"""

    def test_cli_expert_round_has_expert_card_and_timing(self):
        with tempfile.TemporaryDirectory() as d, redirect_stdout(io.StringIO()):
            gen.main(["--level", "expert", "--seed", "7", "--out", f"{d}/r.json", "--answer", f"{d}/a.json"])
            pub = json.loads(Path(d, "r.json").read_text(encoding="utf-8"))
        self.assertEqual(pub.get("card"), "terse")
        self.assertEqual(len(pub["utterances"]), gen.LEVELS["expert"]["people"])
        total = sum(len(v) for v in pub["utterances"].values())
        self.assertLess(pub["time_limit"], total)


class QuietTargetTests(unittest.TestCase):
    """收信人一定看得见、一定没有「我有」长句，开局又标着每句几个词。
    「看得见又没长句」的人至少 quiet 个，不然不听也猜得中（以前平均只有 2 个，hard 能猜中 57%）。"""

    def test_target_hides_among_quiet_people(self):
        for level in ("easy", "normal", "hard", "expert"):
            L = gen.LEVELS[level]
            self.assertEqual(L["quiet"], 3)
            for seed in range(6):
                with self.subTest(level=level, seed=seed):
                    pub, ans, *_ = gen.generate("ferry", 4000 + seed, **gen.level_params(level))
                    k = len(pub["inventory"]["axes"])
                    plain = [c["name"] for c in pub["cast"] if c.get("item")
                             and not any(len(l.split()) == 2 + k for l in pub["utterances"].get(c["name"], []))]
                    self.assertIn(ans["target"], plain)
                    self.assertGreaterEqual(len(plain), L["quiet"])

    def test_card_promises_hint_is_true_and_pairs_not_global(self):
        pub, *_ = gen.generate("ferry", 4100, **gen.level_params("expert"))
        card = "\n".join(engine.rule_card(pub))
        self.assertIn("中文提示（不是外语台词）一定是真的", card)
        self.assertIn("同一对人之间最多只有一种关系", card)
        self.assertIn("同一种关系可以有好几对人", card)
        self.assertIn("不列外语词形", card)          # 盲测时有小机把词形当成「表外词」
        self.assertIn("交人（give）不花格子", card)    # 盲测时有小机以为最后一格听完就交不了


if __name__ == "__main__":
    unittest.main()
