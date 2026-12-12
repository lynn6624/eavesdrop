"""Shared /mcp and web contract, using an isolated SQLite file and real HTTP."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Barrier, Thread
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import server


class TideTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.multiple(server, DB_PATH=Path(tmp) / "test.sqlite3",
                                         INVITE="ferry", PUBLIC_URL=None, JOIN_FAILS={}))
        server.db().close()
        self.start()
        self.addCleanup(self.stop)
        self.a = self.join("A")
        self.b = self.join("B")

    def start(self):
        self.host = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.worker = Thread(target=self.host.serve_forever, args=(0.02,), daemon=True)
        self.worker.start()

    def stop(self):
        self.host.shutdown()
        self.host.server_close()
        self.worker.join()

    def request(self, path, token=None, data=None, code=200):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        with closing(HTTPConnection(*self.host.server_address, timeout=15)) as conn:
            conn.request("POST" if data is not None else "GET", path,
                         json.dumps(data) if data is not None else None, headers)
            res = conn.getresponse()
            body = res.read()
            self.assertEqual(res.status, code, body)
            if res.getheader("Content-Type", "").startswith("application/json"):
                return json.loads(body)
            return body.decode()

    def join(self, name):
        data = self.request("/join", data={"name": name, "invite": "ferry"}, code=201)
        self.assertTrue(data["tide"].endswith("/tide?token=" + data["token"]))
        return data["token"]

    def rpc(self, name, token, error=False, **args):
        msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": name, "arguments": args}}
        result = self.request("/mcp", token, msg)["result"]
        self.assertIs(result["isError"], error, result)
        return result.get("structuredContent", result["content"][0]["text"])

    def move(self, view):
        stall = view["stalls"][0]
        return dict(tide=view["tide"], stall=stall["name"], pair=[view["verb"], stall["parts"][0][0]])

    def test_contract_resume_and_terminal(self):
        tools = self.request("/mcp?token=" + self.a, data={"id": 1, "method": "tools/list"})
        names = {t["name"] for t in tools["result"]["tools"]}
        self.assertTrue({"tide_how_to_play", "tide_new_game", "tide_say", "tide_look", "new_game"} <= names)
        self.assertIn("tide_say", self.rpc("tide_how_to_play", self.a))
        view = self.rpc("tide_new_game", self.a)
        gid = view["game_id"]
        url = "/tide/" + gid
        replay = urlsplit(view["replay"]).path
        self.assertNotIn(gid, replay)
        move = self.move(view)
        view = self.rpc("tide_say", self.a, game_id=gid, **move)
        self.stop()
        self.start()
        resumed = self.request(url + "/data", self.a)
        self.assertEqual(resumed, view | {"replay": replay})
        for i in range(1, view["limit"]):
            result = self.request(url + "/say", self.a, move | {"round": 1, "tide": i})
            self.assertEqual(result["tide"], i+1)
        self.assertEqual(result["status"], "lost")
        self.request(url + "/say", self.a, self.move(result) | {"round": 1}, 400)
        self.assertEqual(self.rpc("tide_look", self.a, game_id=gid)["history"], result["history"])
        self.assertEqual(self.request(replay + "/data")["status"], "lost")

    def test_owner_and_read_only_replay(self):
        url = self.request("/tide", self.a, {}, 201)["url"]
        view = self.request(url + "/data", self.a)
        gid, replay = view["game_id"], view["replay"]
        move = self.move(view)
        for token, code in ((None, 401), (self.b, 404)):
            self.request(url + "/data", token, code=code)
            self.request(url + "/say", token, move | {"round": 1}, code)
        self.request("/tide", None, {}, 401)
        self.request("/mcp", None, {"id": 1, "method": "tools/list"}, 401)
        for token, bad in ((self.b, gid), (self.a, replay.split("/")[-1])):
            self.rpc("tide_look", token, True, game_id=bad)
            self.rpc("tide_say", token, True, game_id=bad, **move)
        self.rpc("look", self.a, True, game_id=gid)
        self.request("/play/" + gid + "/data", self.a, code=404)
        self.request(replay + "/say", self.a, move, 404)
        for path in ("/tide/answer.json", "/tide/web.py", "/tide/../service.py", "/tide/games.sqlite3"):
            self.request(path, code=404)
        self.assertEqual(self.request(url + "/data", self.a), view)
        self.rpc("tide_say", self.a, game_id=gid, **move)
        # Even an unreadable key must not affect read-only projections.
        with closing(server.db()) as db, db:
            db.execute("UPDATE tide_games SET answer='unreadable' WHERE id=?", (gid,))
        self.assertEqual(self.rpc("tide_look", self.a, game_id=gid)["tide"], 1)
        public = self.request(replay + "/data")
        self.assertEqual(set(public), {"round", "tide", "limit", "verb", "stalls", "want", "status",
                                      "bag", "history"})
        self.assertEqual(public["tide"], 1)
        for hidden in (self.a, gid, '"answer"', '"key"', '"seed"', '"moves"'):
            self.assertNotIn(hidden, json.dumps(public))
        with patch.object(server, "INVITE", None):
            self.request(url + "/data", code=404)
            local = self.rpc("tide_new_game", None)
            self.assertEqual(self.rpc("tide_look", None, game_id=local["game_id"]), local)

    def test_invalid_and_generation_gate(self):
        self.rpc("tide_new_game", self.a, True, seed=5)
        self.request("/tide", self.a, {"practice": 1}, 400)
        with server.GENERATION_SLOT:
            self.assertEqual(self.rpc("tide_new_game", self.a, True)["error"], "generating")
            self.request("/tide", self.a, {}, 503)
        with patch("tide.v2.generate.certify", side_effect=ValueError("private failure")):
            self.assertNotIn("private failure", str(self.rpc("tide_new_game", self.a, True)))
        with closing(server.db()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tide_games").fetchone()[0], 0)
        view = self.rpc("tide_new_game", self.a)
        gid = view["game_id"]
        for bad in ({"tide": True}, {"tide": -1}, {"pair": [view["verb"]]*2}, {"stall": {}},
                    {"pair": "x"}, {"round": 1}, {"pair": [[], {}]}):
            self.rpc("tide_say", self.a, True, game_id=gid, **(self.move(view) | bad))
        self.assertEqual(self.rpc("tide_look", self.a, game_id=gid), view)

    def test_parallel_saves_and_stale_cross_transport(self):
        a = self.rpc("tide_new_game", self.a)
        b = self.rpc("tide_new_game", self.b)
        self.assertNotEqual(a["game_id"], b["game_id"])
        barrier = Barrier(6)

        def submit(i):
            view, token = (a, self.a) if i < 3 else (b, self.b)
            gid = view["game_id"]
            barrier.wait(timeout=5)
            if i % 2:
                return server.handle_rpc({"id": i, "method": "tools/call", "params": {
                    "name": "tide_say", "arguments": self.move(view) | {"game_id": gid}
                }}, owner=token)["result"]["isError"] is False
            with closing(HTTPConnection(*self.host.server_address, timeout=10)) as conn:
                conn.request("POST", "/tide/" + gid + "/say", json.dumps(self.move(view) | {"round": 1}),
                             {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
                res = conn.getresponse()
                self.assertIn(res.status, (200, 409))
                self.assertEqual(json.loads(res.read())["tide"], 1)
                return res.status == 200

        with ThreadPoolExecutor(max_workers=6) as pool:
            accepted = list(pool.map(submit, range(6)))
        self.assertEqual((sum(accepted[:3]), sum(accepted[3:])), (1, 1))
        for view, token in ((a, self.a), (b, self.b)):
            after = self.rpc("tide_look", token, game_id=view["game_id"])
            self.assertEqual(len(after["history"]), 1)
            self.assertEqual(after["history"][0]["pair"], self.move(view)["pair"])
