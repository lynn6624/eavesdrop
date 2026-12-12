import json
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import engine
import replay
import server


class ReplayTests(unittest.TestCase):
    level = "hard"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        old_db, old_trick = server.DB_PATH, server.FORCE_TRICK
        self.addCleanup(setattr, server, "DB_PATH", old_db)
        self.addCleanup(setattr, server, "FORCE_TRICK", old_trick)
        server.DB_PATH = Path(self.temp.name) / "replay.sqlite3"
        server.FORCE_TRICK = "muddle"
        opening = server.tool("new_game", {"theme": "starport", "level": self.level})
        self.gid = re.search(r"game_id: (\w+)", opening)[1]
        self.rid = re.search(r"观战：/replay/(r_[0-9a-f]{32})", opening)[1]
        with closing(server.db()) as c:
            self.rd, self.ans, _ = server.load(c, self.gid)

    def act(self, tool, **args):
        return server.tool(tool, {"game_id": self.gid, **args})

    def snapshot(self):
        with closing(server.db()) as c:
            return replay.data(c, self.rid)

    def test_spectator_id_cannot_change_game_state(self):
        name = self.rd["cast"][0]["name"]
        self.act("give", name=name)
        with closing(server.db()) as c:
            before = server.load(c, self.gid)[2]
            log = c.execute("SELECT action FROM log WHERE game=?", (self.gid,)).fetchall()
            self.assertTrue(replay.exists(c, self.rid))
            self.assertFalse(replay.exists(c, self.gid))
            self.assertIsNone(replay.data(c, self.gid))

        for tool, arguments in [
            ("give", {"name": name}),
            ("listen", {"name": name}),
            ("note", {"word": "测试", "guess": "测试"}),
        ]:
            with self.subTest(tool=tool):
                result = server.handle_rpc({
                    "jsonrpc": "2.0", "method": "tools/call", "id": 1,
                    "params": {"name": tool, "arguments": {"game_id": self.rid, **arguments}},
                })["result"]
                self.assertTrue(result["isError"])
                self.assertIn("观战 ID", result["content"][0]["text"])

        with closing(server.db()) as c:
            self.assertEqual(server.load(c, self.gid)[2], before)
            self.assertEqual(c.execute("SELECT action FROM log WHERE game=?", (self.gid,)).fetchall(), log)
        self.assertFalse(self.snapshot()["over"])
        self.act("give", name=name)
        ended = self.snapshot()
        self.assertTrue(ended["over"])
        self.assertEqual(ended["replay_id"], self.rid)
        self.assertNotIn("game_id", ended)
        self.assertNotIn(self.gid, json.dumps(ended))

    def test_legacy_save_can_get_a_stable_link(self):
        with closing(server.db()) as c:
            _, _, state = server.load(c, self.gid)
        old_id = "abcdef12"
        state.pop("card_shown")
        state["notes"]["伊沙"] = "我"
        server.DB_PATH = Path(self.temp.name) / "legacy.sqlite3"
        with closing(sqlite3.connect(server.DB_PATH)) as c, c:
            c.execute("CREATE TABLE games (id TEXT PRIMARY KEY, created REAL, round TEXT, answer TEXT, state TEXT)")
            c.execute("CREATE TABLE log (game TEXT, t REAL, action TEXT, reply TEXT)")
            c.execute("INSERT INTO games VALUES (?,?,?,?,?)",
                      (old_id, 1, json.dumps(self.rd), json.dumps(self.ans), json.dumps(state)))
            action = "note " + json.dumps({"game_id": old_id, "word": "伊沙", "guess": "我"})
            c.execute("INSERT INTO log VALUES (?,?,?,?)", (old_id, 2, action, "已记下"))

        look = server.tool("look", {"game_id": old_id})
        rid = re.search(r"观战：/replay/(r_[0-9a-f]{32})", look)[1]
        self.assertIn(f"观战：/replay/{rid}", server.tool("look", {"game_id": old_id}))
        self.assertEqual(server.tool("notes", {"game_id": old_id}), "伊沙：我")
        name = next(name for name, lines in self.rd["utterances"].items() if lines)
        server.tool("listen", {"game_id": old_id, "name": name})
        with closing(server.db()) as c:
            view = replay.data(c, rid)
        self.assertEqual([step["kind"] for step in view["steps"]], ["note", "listen"])
        self.assertEqual(view["steps"][0]["guess"], "我")
        self.assertNotIn(old_id, json.dumps(view))

    def test_live_projection_is_allowlisted_throughout(self):
        name = next(n for n, lines in self.rd["utterances"].items() if len(lines) >= 2)
        # A distinct marker catches disclosures even if two real lines are identical.
        hidden = "这段 台词 尚未 听过"
        lines = self.rd["utterances"][name]
        lines[0] = hidden
        secret = "未公开的内部字段"
        self.rd["cast"][0]["private"] = secret
        self.rd["hints"].append({"a": name, "b": self.rd["cast"][0]["name"], "rel": "上司",
                                 "answer": secret})
        self.rd["text"]["clock"]["gloss"] = secret
        self.rd["inventory"]["axes"][0]["gloss"] = secret
        self.rd["text"]["endings"]["right"] = secret
        self.rd["gloss"] = secret
        with closing(server.db()) as c, c:
            c.execute("UPDATE games SET round=? WHERE id=?", (json.dumps(self.rd), self.gid))
        self.act("look", full=True)
        self.act("listen", name=name, line=" 2 ", extra={"gloss": secret})
        self.act("note", word="伊沙", guess="我")
        self.act("notes")
        self.act("give", name=name)
        with closing(server.db()) as c, c:
            c.execute("UPDATE log SET reply=? WHERE game=?", (f"{hidden} {secret}", self.gid))

        view = self.snapshot()
        self.assertFalse(view["over"])
        wire = json.dumps(view, ensure_ascii=False)
        self.assertEqual(view["replay_id"], self.rid)
        for forbidden in ('"answer"', '"gloss"', '"seed"', '"reply"', '"endings"', '"game_id"',
                          self.gid, secret, hidden):
            self.assertNotIn(forbidden, wire)
        self.assertEqual(view["round"]["utterances"][name][:2], [None, lines[1]])
        self.assertEqual(view["utterance_meta"], {
            speaker: [{"n_words": len(line.split())} if speaker == name and i == 1 else None
                      for i, line in enumerate(sentences)]
            for speaker, sentences in self.rd["utterances"].items()
        })
        self.assertEqual([step["kind"] for step in view["steps"]], ["listen", "note", "give"])
        self.assertEqual(view["steps"][0]["line"], 2)
        self.assertFalse(view["steps"][-1]["confirm"])

    def test_listen_order_confirmation_and_notes(self):
        name = next(n for n, lines in self.rd["utterances"].items() if len(lines) >= 2)
        target = self.ans["target"]
        other = next(p["name"] for p in self.rd["cast"] if p["name"] != target)
        self.act("listen", name=name, line=2)
        self.act("listen", name=name)
        self.act("give", name=target)
        self.act("listen", name=name)
        self.act("give", name=target)
        self.assertFalse(self.snapshot()["over"])
        self.act("give", name=other)
        self.act("note", word="伊沙", guess="有")
        self.act("note", word="伊沙", guess="我")
        self.act("notes")
        self.act("look")
        self.act("give", name=other)
        self.act("listen", name=name)
        self.act("note", word="伊沙", guess="结局之后")
        view = self.snapshot()
        steps = view["steps"]
        self.assertTrue(view["over"])
        self.assertIn(view["ending"], ("decoy", "wrong"))
        self.assertEqual(view["gave_to"], other)
        self.assertEqual(view["answer"], self.ans)
        self.assertEqual(view["round"], self.rd)
        self.assertEqual(view["utterance_meta"], {
            speaker: [{"n_words": len(line.split())} for line in sentences]
            for speaker, sentences in self.rd["utterances"].items()
        })
        listens = [step for step in steps if step["kind"] == "listen"]
        next_line = 3 if len(self.rd["utterances"][name]) > 2 else 1
        self.assertEqual([step["line"] for step in listens], [2, 1, next_line])
        self.assertEqual(listens[0]["gloss"], self.ans["gloss"][name][1]["zh"])
        gives = [step for step in steps if step["kind"] == "give"]
        self.assertEqual([step["confirm"] for step in gives], [False, False, False, True])
        self.assertEqual([step["changed_mind"] for step in gives], [False, False, True, False])
        self.assertEqual([step["guess"] for step in steps if step["kind"] == "note"], ["有", "我"])
        self.assertEqual(steps[-1], gives[-1])

    def test_timeout_only_when_trying_to_listen_again(self):
        name = next(iter(self.rd["utterances"]))
        limit = engine.time_limit(self.rd)
        for _ in range(limit):
            self.act("listen", name=name)
        self.assertFalse(self.snapshot()["over"])
        self.act("listen", name=name)             # 第一次超额只提醒，不结束
        self.assertFalse(self.snapshot()["over"])
        self.act("listen", name=name)
        view = self.snapshot()
        self.assertEqual(view["ending"], "timeout")
        self.assertIsNone(view["gave_to"])
        self.assertEqual(len(view["steps"]), limit + 1)
        self.assertEqual(view["steps"][-1]["kind"], "timeout")
        self.assertEqual(view["ending_text"], self.rd["text"]["endings"]["timeout"])

    def test_timeout_step_comes_after_the_warning(self):
        name = next(iter(self.rd["utterances"]))
        limit = engine.time_limit(self.rd)
        for _ in range(limit + 2):
            self.act("listen", name=name)
        with closing(server.db()) as c:
            ts = [row[0] for row in c.execute("SELECT t FROM log WHERE game=? ORDER BY rowid", (self.gid,))]
        steps = self.snapshot()["steps"]
        self.assertEqual(steps[-1]["kind"], "timeout")
        self.assertEqual(steps[-1]["t"], ts[-1])          # the second over-limit listen, not the warning
        self.assertEqual(len(steps), limit + 1)

    def test_legacy_timeout_on_first_extra_listen(self):
        name = next(iter(self.rd["utterances"]))
        limit = engine.time_limit(self.rd)
        for _ in range(limit + 1):
            self.act("listen", name=name)
        with closing(server.db()) as c, c:
            _, _, st = server.load(c, self.gid)
            st.pop("time_warned")                          # an old save: one extra listen ended it
            st["over"], st["ending"] = True, "timeout"
            c.execute("UPDATE games SET state=? WHERE id=?", (json.dumps(st), self.gid))
            ts = [row[0] for row in c.execute("SELECT t FROM log WHERE game=? ORDER BY rowid", (self.gid,))]
        steps = self.snapshot()["steps"]
        self.assertEqual(steps[-1]["kind"], "timeout")
        self.assertEqual(steps[-1]["t"], ts[-1])
        self.assertEqual(len(steps), limit + 1)

    def test_can_still_give_after_the_warning(self):
        name = next(iter(self.rd["utterances"]))
        limit = engine.time_limit(self.rd)
        for _ in range(limit):
            self.act("listen", name=name)
        warning = self.act("listen", name=name)
        self.assertIn("这一下没有听", warning)
        self.assertFalse(self.snapshot()["over"])
        for _ in range(2):
            self.act("give", name=self.ans["target"])
        view = self.snapshot()
        self.assertTrue(view["over"])
        self.assertEqual(view["ending"], "right")
        self.assertEqual(view["gave_to"], self.ans["target"])
        self.assertNotIn("timeout", [step["kind"] for step in view["steps"]])
        self.assertTrue(view["steps"][-1]["confirm"])

    def test_old_heard_counts_and_zero_time_delivery(self):
        name = next(n for n, lines in self.rd["utterances"].items() if lines)
        limit = engine.time_limit(self.rd)
        for _ in range(limit):
            self.act("listen", name=name, line=1)
        with closing(server.db()) as c, c:
            _, _, st = server.load(c, self.gid)
            st["heard"][name] = 1
            c.execute("UPDATE games SET state=? WHERE id=?", (json.dumps(st), self.gid))
        self.assertEqual(self.snapshot()["round"]["utterances"][name][0], self.rd["utterances"][name][0])
        for _ in range(2):
            self.act("give", name=self.ans["target"])
        self.assertEqual(self.snapshot()["ending"], "right")

    def test_legacy_repeats_cycle_through_lines(self):
        name = next(n for n, lines in self.rd["utterances"].items() if len(lines) >= 2)
        lines = self.rd["utterances"][name]
        with closing(server.db()) as c, c:
            _, _, st = server.load(c, self.gid)
            st["heard"][name] = st["ticks"] = len(lines) + 2
            c.execute("UPDATE games SET state=? WHERE id=?", (json.dumps(st), self.gid))
            action = "listen " + json.dumps({"name": name, "game_id": self.gid})
            for i, line in enumerate(lines + lines[:2]):
                c.execute("INSERT INTO log VALUES (?,?,?,?)",
                          (self.gid, i, action, f"{name}：「{line}」"))
        self.assertEqual([step["line"] for step in self.snapshot()["steps"]],
                         list(range(1, len(lines) + 1)) + [1, 2])
