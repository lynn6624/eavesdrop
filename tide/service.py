"""Tide v2.1 adapter for the shared Listen service. One save per board."""
from contextlib import closing
import json
import re
import secrets
import time

from .v2.blind import Game, RULES
from .v2.web import Practice, Trial, public

GAME_ID = r"td_[0-9a-f]{32}"
ROUTE = re.compile(rf"/tide/({GAME_ID})(?:/(data|say))?/?")
HELP = RULES.replace("编号只方便输入，跟位置无关。", "") + """
先 tide_new_game。私存 game_id，只分享 replay。tide_look 免费查看。
stalls 中 name 是摊主，items 按箭头排列，parts 是歌段。verb 表示「给我」。
tide_say 提交 game_id、当前 tide、摊主原名 stall 和按所说顺序排列的两个原词 pair。
history 按时间顺序列出开口和反馈，item 为空表示复述。status 为 won 或 lost 后本局结束。
若网络中断或进度变化，先 tide_look 核对历史，不要自动重发。"""


def tool(name, description, **properties):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties,
                            "required": list(properties), "additionalProperties": False}}


ID = {"type": "string", "pattern": f"^{GAME_ID}$", "description": "私用对局号"}
TOOLS = [
    tool("tide_how_to_play", "《涨潮以前》规则和操作方式，首次先读。"),
    tool("tide_new_game", "《涨潮以前》新开一局，返回私用 game_id、公开题面和只读观战链接。"),
    tool("tide_look", "《涨潮以前》查看进度、历史与观战链接，不涨潮。", game_id=ID),
    tool("tide_say", "《涨潮以前》按给定顺序开口一次。使用最新 tide 防止重复提交。",
         game_id=ID, tide={"type": "integer", "minimum": 0}, stall={"type": "string"},
         pair={"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 2}),
]


class Missing(ValueError):
    """Do not distinguish a wrong owner from a nonexistent save."""


class Conflict(ValueError):
    """A concurrent action advanced the game."""


def schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS tide_games (
        id TEXT PRIMARY KEY, created REAL NOT NULL, board TEXT NOT NULL,
        answer TEXT NOT NULL, progress TEXT NOT NULL)""")


def watch(c, rid):
    row = c.execute("""SELECT board, progress FROM tide_games g
                       JOIN game_replays r ON g.id=r.game_id WHERE r.replay_id=?""", (rid,)).fetchone()
    return public(Game.restore(json.loads(row[0]), json.loads(row[1]))) if row else None


class Service:
    def __init__(self, db, replay_link, slot, busy):
        self.db, self.replay_link = db, replay_link
        self.slot, self.busy = slot, busy

    def create(self, owner, practice=False):
        if practice:
            game = Practice()
        else:
            if not self.slot.acquire(blocking=False):
                raise self.busy("正在为另一局出题，请稍后再试。")
            try:
                game = Game(1)
            except (ValueError, RuntimeError) as exc:
                raise RuntimeError("未生成通过验收的题目，请重新开局。") from exc
            finally:
                self.slot.release()
        gid = "td_" + secrets.token_hex(16)
        with closing(self.db()) as c, c:
            c.execute("INSERT INTO tide_games VALUES (?,?,?,?,?)",
                      (gid, time.time(), json.dumps(game.pub), json.dumps(game.key), json.dumps(game.progress())))
            if owner:
                c.execute("INSERT INTO game_owners VALUES (?,?)", (gid, owner))
            link = self.replay_link(c, gid)
        return public(game) | {"game_id": gid, "replay": link}

    def access(self, gid, owner, action=None):
        if not isinstance(gid, str) or not re.fullmatch(GAME_ID, gid):
            raise Missing("找不到这局游戏。")
        with closing(self.db()) as c, c:
            # Serialize read-check-write across processes, not just HTTP threads.
            if action is not None:
                c.execute("BEGIN IMMEDIATE")
            row = c.execute("""SELECT board,progress,r.replay_id
                               FROM tide_games g JOIN game_replays r ON r.game_id=g.id
                               LEFT JOIN game_owners o ON o.game_id=g.id
                               WHERE g.id=? AND o.token IS ?""", (gid, owner)).fetchone()
            if not row:
                raise Missing("找不到这局游戏。")
            game = Game.restore(json.loads(row[0]), json.loads(row[1]))
            if action is not None:
                # Only an authorized write needs the answer, never look or replay.
                game.key = json.loads(c.execute("SELECT answer FROM tide_games WHERE id=?", (gid,)).fetchone()[0])
                try:
                    code, _ = Trial(game).apply("/api/say", {"round": game.number, **action})
                except ValueError as exc:
                    raise ValueError("请检查局面、摊主、两个原词和当前潮位。") from exc
                if code == 409:
                    raise Conflict("进度已变化，请先查看最新局面。")
                c.execute("UPDATE tide_games SET progress=? WHERE id=?", (json.dumps(game.progress()), gid))
            return public(game) | {"game_id": gid, "replay": "/replay/" + row[2]}

    def call(self, name, args, owner, base):
        spec = next((t for t in TOOLS if t["name"] == name), None)
        if not spec or not isinstance(args, dict) or set(args) != set(spec["inputSchema"]["required"]):
            raise ValueError("请检查《涨潮以前》的工具名和参数。")
        if name == "tide_how_to_play":
            return HELP, {}
        if name == "tide_new_game":
            data = self.create(owner)
        else:
            gid = args["game_id"]
            action = {k: args[k] for k in ("tide", "stall", "pair")} if name == "tide_say" else None
            data = self.access(gid, owner, action)
        data["replay"] = base + data["replay"]
        return json.dumps(data, ensure_ascii=False), data
