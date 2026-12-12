"""Run in the v2 directory. HTTP tests use an ephemeral loopback port."""
from http.client import HTTPConnection
import json
from threading import Thread
import unittest
from unittest.mock import patch

from blind import Game
from web import server


class BrowserAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.host = server(0)
        cls.thread = Thread(target=cls.host.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.host.shutdown()
        cls.host.server_close()
        cls.thread.join(timeout=3)

    def setUp(self):
        self.game = Game(1, 20)
        self.host.trial.game = self.game

    def request(self, path="/api/state", data=None, status=200, headers=None):
        client = HTTPConnection(*self.host.server_address, timeout=5)
        try:
            client.request("GET" if data is None else "POST", path,
                           None if data is None else json.dumps(data),
                           headers or {"Content-Type": "application/json"})
            response = client.getresponse()
            body = response.read()
            self.assertEqual(response.status, status, body)
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            return json.loads(body) if response.getheader("Content-Type").startswith("application/json") else body
        finally:
            client.close()

    def test_public_boundary(self):
        self.assertEqual(self.host.server_address[0], "127.0.0.1")
        self.assertEqual(self.request(), self.game.pub | dict(round=1, tide=0, bag=[],
                                                             status="playing", history=[]))
        for path in ("/web.py", "/blind.py", "/../generate.py", "/web/../test_v2.py",
                     "/api/key", "/api/state?debug", "/.git", "/README.md"):
            self.assertEqual(self.request(path, status=404), {})
        self.request(headers={"Host": "unrelated.example"}, status=403)
        self.request(headers={"Origin": "https://unrelated.example"}, status=403)
        self.request("/api/say", {}, 403, {"Content-Type": "text/plain"})
        for path in ("/", "/style.css", "/app.js", "/goods.svg", "/harbor.svg"):
            self.assertTrue(self.request(path))

    def test_invalid_and_stale(self):
        before = self.request()
        a, b = before["stalls"]
        verb = before["verb"]
        local = a["parts"][0][0]
        other = next(w for p in b["parts"] for w in p if w not in sum(a["parts"], []))
        data = dict(round=1, tide=0, stall=a["name"], pair=[local, verb])
        for bad in ([], {}, data | {"round": True}, data | {"tide": 0.0}, data | {"stall": "?"},
                    *(data | {"pair": pair} for pair in [None, [local], [verb, verb], [local, local],
                                                         [verb, other], [verb, {}], [0, 1]])):
            self.request("/api/say", bad, 400)
        self.request("/api/next", data, 400)
        self.assertEqual(self.request(), before)
        after = self.request("/api/say", data)
        self.assertEqual(after["tide"], 1)
        self.assertEqual(self.request("/api/say", data, 409), after)
        self.assertEqual(self.request(), after)

    def test_last_slot_reset_and_replay(self):
        game = self.game
        pos, row = game.key
        targets = game.pub["want"]
        seq = [targets[0]] * (game.pub["limit"]-len(targets)) + targets
        for tick, item in enumerate(seq):
            noun = game.names[row.index(item)+1]
            name = next(s["name"] for s in game.pub["stalls"] if item in s["items"])
            pair = [game.pub["verb"], noun]
            if pos:
                pair.reverse()
            payload = dict(round=1, tide=tick, stall=name, pair=pair)
            view = self.request("/api/say", payload)
            self.assertEqual(view["bag"], seq[:tick+1])
            self.assertEqual(view["history"][-1], dict(stall=name, pair=pair, item=item))
            self.assertEqual(view["status"], "won" if tick+1 == len(seq) else "playing")
        self.request("/api/say", payload | {"tide": len(seq)}, 400)
        with patch("web.Game", side_effect=RuntimeError()):
            self.request("/api/next", dict(round=1, tide=len(seq)), 503)
        self.assertEqual(self.request(), view)
        fresh = self.request("/api/next", dict(round=1, tide=len(seq)))
        self.assertEqual((fresh["round"], fresh["tide"], fresh["bag"], fresh["history"]),
                         (2, 0, [], []))
        self.assertEqual(self.request("/api/say", payload | {"tide": 0}, 409), fresh)
        self.request("/api/next", dict(round=2, tide=0), 400)

    def test_practice_and_skip(self):
        from web import Practice
        moves = [("阿禾", ["米拉", "塔塔"], None), ("阿禾", ["塔塔", "米拉"], "贝壳"),
                 ("小舟", ["塔塔", "米拉"], "贝壳"), ("小舟", ["塔塔", "乐其"], "小虾")]
        for turns in range(len(moves)+1):
            self.host.trial.game = Practice()
            for i, (stall, pair, item) in enumerate(moves[:turns]):
                if i == 2:
                    before = self.request()
                    self.request("/api/say", dict(round=0, tide=i, stall="阿禾", pair=pair), 400)
                    self.assertEqual(self.request(), before)
                view = self.request("/api/say", dict(round=0, tide=i, stall=stall, pair=pair))
                self.assertEqual(view["history"][-1], dict(stall=stall, pair=pair, item=item))
                self.assertEqual(view["status"], "won" if i == 3 else "playing")
            with patch("web.Game", return_value=self.game) as create:
                view = self.request("/api/next", dict(round=0, tide=turns))
                create.assert_called_once_with(1)
            self.assertEqual(view["history"], [])
            self.assertEqual(view["stalls"], self.game.pub["stalls"])
