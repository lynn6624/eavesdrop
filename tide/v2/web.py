"""Local web host for one v2.1 participant. Run python3 web.py."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
from threading import Lock
from pathlib import Path

if __package__:
    from .blind import Game
    from .model import words
else:  # Standalone offline scripts
    from blind import Game
    from model import words

STATIC = Path(__file__).with_name("web")
ASSETS = {"/online.js": ("online.js", "text/javascript"),
          "/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/app.js": ("app.js", "text/javascript"), "/harbor.svg": ("harbor.svg", "image/svg+xml"),
          "/goods.svg": ("goods.svg", "image/svg+xml")}


class Practice(Game):
    """An independent fixture. All actions still go through Game.say."""

    def __init__(self):
        self.number = 0
        self.pub = {
            "verb": "塔塔", "limit": 4, "want": ["贝壳", "小虾"],
            "stalls": [
                dict(name="阿禾", items=["小鱼", "海螺", "贝壳", "海星"],
                     parts=[["米拉", "诺诺"], ["西西"], ["多乐"]]),
                dict(name="小舟", items=["螃蟹", "贝壳", "小虾", "小鱼"],
                     parts=[["多乐", "南南"], ["米拉", "乐其"]]),
            ],
        }
        table = dict(米拉="贝壳", 诺诺="海星", 西西="海螺", 多乐="小鱼", 南南="螃蟹", 乐其="小虾")
        self.names = [self.pub["verb"]] + words(self.pub)
        self.key = (0, tuple(table[w] for w in self.names[1:]))
        self.history = []
        self.bag = []
        self.status = "playing"


def public(game):
    v = game.view()
    moves = [dict(stall=v["stalls"][h["stall"]-1]["name"],
                  pair=[v["words"][i] for i in h["pair"]], item=h["item"])
             for h in v["history"]]
    # Explicit allowlist. Never serialize Game, the generator output or its key.
    return {k: v[k] for k in ("round", "tide", "limit", "verb", "stalls", "want",
                               "status")} | {"bag": list(v["bag"]), "history": moves}


class Trial:
    def __init__(self, game=None):
        self.game = game or Practice()

    def apply(self, path, data):
        game = self.game
        if not isinstance(data, dict) or any(type(data.get(k)) is not int for k in ("round", "tide")):
            raise ValueError
        if (data["round"], data["tide"]) != (game.number, len(game.history)):
            return 409, public(game)
        if path == "/api/next":
            if game.number == 2 or (game.number == 1 and game.status == "playing"):
                raise ValueError
            self.game = Game(game.number + 1)
        elif path == "/api/say":
            stall, pair = data.get("stall"), data.get("pair")
            if not isinstance(pair, list) or len(pair) != 2:
                raise ValueError
            if game.number == 0:
                # Guided clicks only. The fixture's key and responses stay here.
                steps = [("阿禾", ["米拉", "塔塔"]), ("阿禾", ["塔塔", "米拉"]),
                         ("小舟", ["塔塔", "米拉"]), ("小舟", ["塔塔", "乐其"])]
                if game.status != "playing" or (stall, pair) != steps[len(game.history)]:
                    raise ValueError
            index = [s["name"] for s in game.pub["stalls"]].index(stall) + 1
            a, b = [game.names.index(w) for w in pair]
            game.say(f"{index} {a} {b}")
        else:
            raise ValueError
        return 200, public(self.game)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, data, mime="application/json"):
        body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if self.path == "/api/state":
            self.send_header("X-Trial", self.server.trial_id)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def local(self):
        host = self.headers.get("Host")
        port = self.server.server_port
        return (host in (f"localhost:{port}", f"127.0.0.1:{port}") and
                self.headers.get("Origin", f"http://{host}") == f"http://{host}" and
                self.headers.get("Sec-Fetch-Site") != "cross-site")

    def do_GET(self):
        if not self.local():
            return self.reply(403, {})
        if self.path == "/api/state":
            with self.server.lock:
                snapshot = public(self.server.trial.game)
            return self.reply(200, snapshot)
        asset = self.path.removeprefix("/tide")
        if asset in ASSETS:
            name, mime = ASSETS[asset]
            return self.reply(200, (STATIC / name).read_bytes(), mime)
        self.reply(404, {})

    def do_POST(self):
        if not self.local() or self.headers.get_content_type() != "application/json":
            return self.reply(403, {})
        if self.path not in ("/api/say", "/api/next"):
            return self.reply(404, {})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 2048:
                raise ValueError
            data = json.loads(self.rfile.read(length).decode())
        except (ValueError, RecursionError):
            return self.reply(400, {})
        try:
            with self.server.lock:
                code, result = self.server.trial.apply(self.path, data)
        except ValueError:
            return self.reply(400, {})
        except RuntimeError:
            return self.reply(503, {})
        self.reply(code, result)


def server(port):
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    # Non-secret namespace for tab-local display preferences, independent of generation.
    httpd.trial_id = secrets.token_hex(12)
    httpd.trial = Trial()
    httpd.lock = Lock()
    return httpd


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8791)
    args = parser.parse_args()
    with server(args.port) as host:
        print(f"http://127.0.0.1:{host.server_port}/", flush=True)
        try:
            host.serve_forever()
        except KeyboardInterrupt:
            pass
