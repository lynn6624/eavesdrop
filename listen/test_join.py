import json
import tempfile
import threading
import unittest
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import server


class JoinTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        old = server.DB_PATH, server.INVITE, server.PUBLIC_URL
        self.addCleanup(lambda: (setattr(server, "DB_PATH", old[0]), setattr(server, "INVITE", old[1]),
                                 setattr(server, "PUBLIC_URL", old[2])))
        server.JOIN_FAILS.clear()
        self.addCleanup(server.JOIN_FAILS.clear)
        server.DB_PATH = Path(self.temp.name) / "join.sqlite3"
        server.INVITE = "lily"
        server.db().close()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.base = f"http://127.0.0.1:{self.httpd.server_port}"

    def post(self, path, body, headers=None):
        req = Request(self.base + path, data=json.dumps(body).encode(),
                      headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read() or b"null")
        except HTTPError as e:
            return e.code, json.loads(e.read() or b"null")

    def rpc(self, name, args=None, query=""):
        return self.post("/mcp" + query, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                         "params": {"name": name, "arguments": args or {}}})

    def test_join_needs_the_invite(self):
        code, body = self.post("/join", {"name": "小机", "invite": "wrong"})
        self.assertEqual(code, 400)
        self.assertIn("邀请码", body["error"])
        code, body = self.post("/join", {"name": "", "invite": "lily"})
        self.assertEqual(code, 400)

    def test_mcp_and_play_need_a_token(self):
        code, body = self.rpc("how_to_play")
        self.assertEqual(code, 401)
        self.assertIn("/join", body["error"]["message"])
        code, _ = self.rpc("how_to_play", query="?token=t_" + "0" * 32)
        self.assertEqual(code, 401)
        code, _ = self.post("/play", {"level": "easy"})
        self.assertEqual(code, 401)

        code, joined = self.post("/join", {"name": "小机", "invite": "lily"})
        self.assertEqual(code, 201)
        tok = joined["token"]
        self.assertTrue(joined["mcp"].endswith(f"/mcp?token={tok}"))
        self.assertTrue(joined["play"].endswith(f"/play?token={tok}"))

        code, body = self.rpc("new_game", {"theme": "ferry"}, query=f"?token={tok}")
        self.assertEqual(code, 200)
        self.assertFalse(body["result"]["isError"])
        self.assertIn(f"观战：{self.base}/replay/r_", body["result"]["content"][0]["text"])
        code, _ = self.post("/mcp", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                            {"Authorization": f"Bearer {tok}"})
        self.assertEqual(code, 200)
        code, created = self.post("/play", {"level": "easy", "token": tok})
        self.assertEqual(code, 201)
        with closing(server.db()) as c:
            owners = c.execute("SELECT token FROM game_owners").fetchall()
        self.assertEqual(owners, [(tok,), (tok,)])
        # 对局本身靠 game_id，不用再带 token；观战也不用
        gid = created["url"].rsplit("/", 1)[-1]
        code, _ = self.post(f"/play/{gid}/action", {"action": "note", "word": "x", "guess": "y"})
        self.assertEqual(code, 200)

    def test_chinese_invite(self):
        server.INVITE = "百合开花"
        code, body = self.post("/join", {"name": "小机", "invite": "百合"})
        self.assertEqual(code, 400)
        self.assertIn("邀请码", body["error"])
        code, body = self.post("/join", {"name": "小机", "invite": " 百合开花 "})
        self.assertEqual(code, 201)

    def test_join_failures_are_rate_limited(self):
        for _ in range(server.JOIN_MAX_PER_CLIENT):
            code, _ = self.post("/join", {"name": "猜", "invite": "nope"})
            self.assertEqual(code, 400)
        code, body = self.post("/join", {"name": "猜", "invite": "lily"})   # 猜对了也先挡住
        self.assertEqual(code, 429)
        server.JOIN_FAILS.clear()
        code, _ = self.post("/join", {"name": "小机", "invite": "lily"})
        self.assertEqual(code, 201)
        # 名字空这类格式错误不算猜码
        server.JOIN_FAILS.clear()
        for _ in range(server.JOIN_MAX_PER_CLIENT + 1):
            code, _ = self.post("/join", {"name": "", "invite": "lily"})
            self.assertEqual(code, 400)

    def test_links_ignore_forwarded_headers(self):
        code, joined = self.post("/join", {"name": "小机", "invite": "lily"},
                                 {"X-Forwarded-Host": "evil.example", "X-Forwarded-Proto": "https"})
        self.assertEqual(code, 201)
        self.assertNotIn("evil", joined["mcp"])
        self.assertTrue(joined["mcp"].startswith(self.base))
        server.PUBLIC_URL = "https://puzzle.example.org"
        code, joined = self.post("/join", {"name": "小机", "invite": "lily"}, {"Host": "evil.example"})
        self.assertTrue(joined["mcp"].startswith("https://puzzle.example.org/mcp?token=t_"))
        code, body = self.rpc("new_game", {"theme": "ferry"}, query=f"?token={joined['token']}")
        self.assertIn("观战：https://puzzle.example.org/replay/r_", body["result"]["content"][0]["text"])

    def test_open_server_without_invite(self):
        server.INVITE = None
        code, body = self.rpc("how_to_play")
        self.assertEqual(code, 200)
        code, body = self.post("/join", {"name": "a", "invite": "b"})
        self.assertEqual(code, 400)
        self.assertIn("不需要 token", body["error"])

    def test_structured_content(self):
        server.INVITE = None
        code, body = self.rpc("new_game", {"theme": "ferry", "level": "hard"})
        data = body["result"]["structuredContent"]
        gid = data["game_id"]
        self.assertIn(gid, body["result"]["content"][0]["text"])
        self.assertEqual((data["ticks"], data["remaining"], data["over"]), (0, data["time_limit"], False))
        self.assertIn("/replay/r_", data["replay"])
        with closing(server.db()) as c:
            who = server.load(c, gid)[0]["cast"][0]["name"]
        _, body = self.rpc("listen", {"game_id": gid, "name": who})
        after = body["result"]["structuredContent"]
        self.assertEqual((after["ticks"], after["remaining"]), (1, data["time_limit"] - 1))
        _, body = self.rpc("look", {"game_id": gid})
        self.assertEqual(body["result"]["structuredContent"]["remaining"], data["time_limit"] - 1)
        # 出错：参数不对
        _, body = self.rpc("listen", {"game_id": gid, "name": "不存在的人"})
        self.assertTrue(body["result"]["isError"])
        self.assertEqual(body["result"]["structuredContent"]["error"], "invalid")
        # 正在给别人出题
        self.assertTrue(server.GENERATION_SLOT.acquire(blocking=False))
        try:
            _, body = self.rpc("new_game", {"theme": "ferry"})
        finally:
            server.GENERATION_SLOT.release()
        self.assertTrue(body["result"]["isError"])
        self.assertEqual(body["result"]["structuredContent"]["error"], "generating")
        self.assertGreater(body["result"]["structuredContent"]["retry_after"], 0)

    def test_hidden_levels(self):
        server.INVITE = None
        old = set(server.HIDDEN_LEVELS)
        self.addCleanup(lambda: (server.HIDDEN_LEVELS.clear(), server.HIDDEN_LEVELS.update(old)))
        server.HIDDEN_LEVELS.clear()
        server.HIDDEN_LEVELS.add("hard")
        code, body = self.rpc("new_game", {"theme": "ferry", "level": "hard"})
        self.assertTrue(body["result"]["isError"])
        self.assertIn("没有开放", body["result"]["content"][0]["text"])
        _, body = self.post("/mcp", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        enum = next(t for t in body["result"]["tools"] if t["name"] == "new_game")["inputSchema"]["properties"]["level"]["enum"]
        self.assertNotIn("hard", enum)
        self.assertIn("expert", enum)
        _, body = self.rpc("how_to_play")
        self.assertNotIn("hard", body["result"]["content"][0]["text"])
        with urlopen(self.base + "/play/options", timeout=10) as r:
            self.assertNotIn("hard", json.loads(r.read())["levels"])
        code, _ = self.post("/play", {"theme": "ferry", "level": "hard"})
        self.assertEqual(code, 400)

if __name__ == "__main__":
    unittest.main()
