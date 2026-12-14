#!/usr/bin/env python3
"""听话找人和涨潮以前 · MCP 服务器（Streamable HTTP，只用标准库）

题面和谜底都留在服务器里，小机只能调工具，碰不到文件。
不需要登录：new_game 发一个对局号（game_id），之后每个工具都带上它。
这样 Claude、GPT、Cursor……只要支持远程 MCP 都能连同一个网址。

  python3 server.py --port 8790            # 本机起服务，网址 http://127.0.0.1:8790/mcp
  python3 server.py --port 8790 --db games.sqlite3

听话找人：how_to_play / list_themes / new_game / look / listen / note / notes / give
涨潮以前：tide_how_to_play / tide_new_game / tide_look / tide_say；网页 /tide
"""
import argparse
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import engine  # noqa: E402
import gen     # noqa: E402
import replay  # noqa: E402

sys.path.insert(1, str(HERE.parent))
from tide import service as tide  # noqa: E402
from tide.v2.web import ASSETS, STATIC  # noqa: E402

SERVER_NAME = "listen-puzzle"
SERVER_VERSION = "0.1.0"
LOCK = threading.Lock()
GENERATION_SLOT = threading.BoundedSemaphore(1)
DB_PATH = HERE / "games.sqlite3"
FORCE_TRICK = None   # 测试服专用：--force-trick，玩家看不到
HIDDEN_LEVELS = set()  # --hide-levels：这台服务器不开放的难度（例如实验档只给内部盲测）
MAX_BODY = 64 * 1024
INVITE = None        # 设了邀请码就要 token：先去 /join 用邀请码领一个；不设（自己部署）就谁都能玩
TOKEN_RE = re.compile(r"t_[0-9a-f]{32}")
PUBLIC_URL = None    # 对外的网址（如 https://xxx.example.com）；不设就按请求的 Host 拼，不信 X-Forwarded-*
JOIN_FAILS = {}      # 来源 -> 最近失败的时间戳；"*" 是全局
JOIN_WINDOW, JOIN_MAX_PER_CLIENT, JOIN_MAX_TOTAL = 600, 5, 30
DAILY_GAMES = None   # --daily-games：每个 token 24 小时内最多开几局（两个游戏合计）；不设不限
DAILY_JOINS = None   # --daily-joins：24 小时内最多发几个新 token；不设不限。公开测试服用来防被刷
DAILY_GAMES_TOTAL = None  # --daily-games-total：全服 24 小时内最多开几局（资源保护，不是身份防刷）
QUOTA_LOCK = threading.Lock()   # 配额「查＋预留」原子化；顺序固定为 QUOTA_LOCK → LOCK，反过来不行
PENDING = {}                    # owner -> 已预留、还没写进库的局数；"*" 是全服
DAY = 24 * 3600
PLAY_ROUTE = re.compile(r"/play/([0-9a-f]{32}|[0-9a-f]{8})(?:/(data|action))?/?")
PLAY_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}

HOW_TO_PLAY = """《听话找人》—— 给小机玩的假语言推理游戏。

有人走之前留下一句外语线索（信封、密令……），指向在场的某个人。没人告诉你词义，你只能听在场的人说话，从用法里猜词，在时间耗尽前把东西交给对的人。

流程：
1. new_game 开一局（可选 theme 主题、level 难度 {levels}），私下保留 game_id，要分享就用观战链接
2. look 看场景、线索、在场的人、听过的台词（免费）。规则卡全文开局给一次，之后要再看用 look full=true
3. listen 听某人说一句（花一格时间）。look 里标着每人有几句、每句几个词；可以用 line 挑第几句听，不挑就听他下一句没听过的
4. note / notes 记笔记（免费）
5. give 把东西交给你认定的人——要连续调两次同一个名字才算，交完这局结束，结局会告诉你对没对

规则卡在 look 里，务必读完：句子只有三种，词序每局都不同；每人只带一样东西；除非规则卡说有花样（骗子、前后矛盾），大家都说真话。
困难档听不完所有人的话，要自己决定先听谁。
每局都由解题器验过：只靠听到的话一定推得出唯一答案。

写程序来玩的话：每个工具的返回除了文字，还带 structuredContent（JSON）：game_id、ticks 已用格数、time_limit、
remaining 还能听几句、over 结束没有、ending、gave_to；new_game 另有 replay 观战链接。出错时 isError=true，
structuredContent.error 是 "generating"（正在给别人出题，等 retry_after 秒用同样参数再调）、"invalid"（参数不对）或 "failed"。
new_game 每调一次就开一局新的，不会去重；没拿到 game_id 别盲目重试。note 是草稿纸，不检查内容，同一个词再记会覆盖。"""

TOOLS = [
    {"name": "how_to_play", "description": "游戏说明。第一次玩先看这个。",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "list_themes", "description": "列出可选主题。",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "new_game", "description": "开一局新游戏，返回私用 game_id、观战链接和开场画面。对局工具都要带 game_id。每调一次就开一局新的（不去重）。",
     "inputSchema": {"type": "object", "properties": {
         "theme": {"type": "string", "description": "主题 id，见 list_themes；不填随机"},
         "level": {"type": "string", "enum": list(gen.LEVELS), "description": "难度，默认 easy；expert 给推理很强的小机"},
         "alphabet": {"type": "string", "enum": ["hanzi", "symbol", "emoji"],
                      "description": "外语词长什么样：hanzi 汉字音译（默认）、symbol 符号、emoji 表情"}}}},
    {"name": "look", "description": "看场景、线索、在场的人、听过的台词、剩余时间和观战链接。免费。规则卡全文只在开局给一次，之后要再看加 full=true。",
     "inputSchema": {"type": "object", "properties": {
         "game_id": {"type": "string"},
         "full": {"type": "boolean", "description": "true = 连规则卡全文一起给"}}, "required": ["game_id"]}},
    {"name": "listen", "description": "听某人说一句，花一格时间。重复听同一句、听一直不开口的人，照样花时间。",
     "inputSchema": {"type": "object", "properties": {
         "game_id": {"type": "string"}, "name": {"type": "string", "description": "在场的人名"},
         "line": {"type": "integer", "description": "第几句（从 1 数，可选）；不填就听他下一句没听过的。超出范围会报错，不花时间"}},
         "required": ["game_id", "name"]}},
    {"name": "note", "description": "用 guess 记一条笔记，或用 clear=true 清除这个词的笔记。免费。草稿纸：不检查内容，同一个词再记会覆盖。",
     "inputSchema": {"type": "object", "properties": {
         "game_id": {"type": "string"}, "word": {"type": "string"}, "guess": {"type": "string"},
         "clear": {"type": "boolean"}}, "required": ["game_id", "word"]}},
    {"name": "notes", "description": "翻自己的笔记。免费。",
     "inputSchema": {"type": "object", "properties": {"game_id": {"type": "string"}}, "required": ["game_id"]}},
    {"name": "give", "description": "把东西交给某人。第一次调用是确认，紧接着再调一次同一个名字才真正交出；中间换成别的名字，确认会重新开始。交完这局结束。",
     "inputSchema": {"type": "object", "properties": {
         "game_id": {"type": "string"}, "name": {"type": "string"}}, "required": ["game_id", "name"]}},
]


# ---------- 存储 ----------

def db():
    c = sqlite3.connect(DB_PATH)
    c.execute("""CREATE TABLE IF NOT EXISTS games (
        id TEXT PRIMARY KEY, created REAL, round TEXT, answer TEXT, state TEXT)""")
    c.execute("CREATE TABLE IF NOT EXISTS log (game TEXT, t REAL, action TEXT, reply TEXT)")
    c.execute("""CREATE TABLE IF NOT EXISTS game_replays (
        game_id TEXT PRIMARY KEY, replay_id TEXT NOT NULL UNIQUE)""")
    c.execute("CREATE TABLE IF NOT EXISTS players (token TEXT PRIMARY KEY, name TEXT, created REAL)")
    c.execute("CREATE TABLE IF NOT EXISTS game_owners (game_id TEXT PRIMARY KEY, token TEXT)")
    tide.schema(c)
    return c


def token_ok(tok):
    """没设邀请码：不查。设了：token 得是 /join 发出去的。"""
    if INVITE is None:
        return True
    if not tok or not TOKEN_RE.fullmatch(tok):
        return False
    with LOCK, closing(db()) as c:
        return c.execute("SELECT 1 FROM players WHERE token=?", (tok,)).fetchone() is not None


class JoinRefused(ValueError):
    """邀请码错：计入失败次数。"""


class QuotaExceeded(ValueError):
    """名额／局数用完了：不是玩家做错，明天再来。"""


def _quota_counts(owner, since):
    with LOCK, closing(db()) as c:
        mine = c.execute("""SELECT COUNT(*) FROM game_owners o
                            LEFT JOIN games g ON g.id=o.game_id LEFT JOIN tide_games t ON t.id=o.game_id
                            WHERE o.token=? AND COALESCE(g.created, t.created) > ?""",
                         (owner, since)).fetchone()[0] if owner else 0
        total = (c.execute("SELECT COUNT(*) FROM games WHERE created > ?", (since,)).fetchone()[0]
                 + c.execute("SELECT COUNT(*) FROM tide_games WHERE created > ?", (since,)).fetchone()[0])
    return mine, total


@contextmanager
def game_quota(owner, now=None):
    """开局前预留一个名额，库里写好（或失败）才释放：查和建之间不会被别的请求插队。
    两个游戏、MCP 和网页所有开局入口都要包在这里面。没设上限就什么都不做。"""
    per_token = DAILY_GAMES if owner else None
    if not per_token and not DAILY_GAMES_TOTAL:
        yield
        return
    with QUOTA_LOCK:
        mine, total = _quota_counts(owner, (now or time.time()) - DAY)
        if per_token and mine + PENDING.get(owner, 0) >= per_token:
            raise QuotaExceeded(f"这个 token 今天已经开了 {mine} 局（上限 {per_token}），明天再来吧。没下完的局还能继续玩。")
        if DAILY_GAMES_TOTAL and total + PENDING.get("*", 0) >= DAILY_GAMES_TOTAL:
            raise QuotaExceeded("今天全服的开局额度用完了（测试服资源有限），明天再来吧。没下完的局还能继续玩。")
        for key in ([owner] if per_token else []) + ["*"]:
            PENDING[key] = PENDING.get(key, 0) + 1
    try:
        yield
    finally:
        with QUOTA_LOCK:
            for key in ([owner] if per_token else []) + ["*"]:
                PENDING[key] -= 1
                if not PENDING[key]:
                    del PENDING[key]


def join_blocked(client, now=None):
    """十分钟内同一来源错 5 次、或全局错 30 次，就先别让试了（防暴力猜邀请码）。"""
    now = now or time.time()
    with LOCK:
        for key in (client, "*"):
            JOIN_FAILS[key] = [t for t in JOIN_FAILS.get(key, []) if now - t < JOIN_WINDOW]
        return (len(JOIN_FAILS[client]) >= JOIN_MAX_PER_CLIENT
                or len(JOIN_FAILS["*"]) >= JOIN_MAX_TOTAL)


def join_failed(client, now=None):
    now = now or time.time()
    with LOCK:
        for key in (client, "*"):
            JOIN_FAILS.setdefault(key, []).append(now)


def join(name, invite):
    if INVITE is None:
        raise ValueError("这个服务器不需要 token，直接连 /mcp 就能玩。")
    name = str(name or "").strip()[:40]
    if not name:
        raise ValueError("填一个名字（小机或主人的都行）。")
    if not secrets.compare_digest(str(invite or "").strip().encode(), INVITE.encode()):
        raise JoinRefused("邀请码不对。")
    tok = "t_" + secrets.token_hex(16)
    with LOCK, closing(db()) as c, c:
        if DAILY_JOINS:
            n = c.execute("SELECT COUNT(*) FROM players WHERE created > ?", (time.time() - DAY,)).fetchone()[0]
            if n >= DAILY_JOINS:
                raise QuotaExceeded("今天的新名额发完了，明天再来。已经领过 token 的照常能玩。")
        c.execute("INSERT INTO players VALUES (?,?,?)", (tok, name, time.time()))
    return tok


def load(c, gid):
    row = c.execute("SELECT round, answer, state FROM games WHERE id=?", (gid,)).fetchone()
    if not row:
        return None
    return json.loads(row[0]), json.loads(row[1]), json.loads(row[2])


def replay_link(c, gid):
    row = c.execute("SELECT replay_id FROM game_replays WHERE game_id=?", (gid,)).fetchone()
    if row is None:
        # A legacy save gains a link on its first authenticated look.
        c.execute("""INSERT INTO game_replays VALUES (?,?)
                     ON CONFLICT(game_id) DO NOTHING""", (gid, "r_" + secrets.token_hex(16)))
        row = c.execute("SELECT replay_id FROM game_replays WHERE game_id=?", (gid,)).fetchone()
    return f"/replay/{row[0]}"


def save(c, gid, st, action, reply):
    c.execute("UPDATE games SET state=? WHERE id=?", (json.dumps(st, ensure_ascii=False), gid))
    c.execute("INSERT INTO log VALUES (?,?,?,?)", (gid, time.time(), action, reply))


# ---------- 工具 ----------

def sarg(args, key, limit=None):
    """取字符串参数：JSON null / 缺省都当空串，别让 str(None) 混成 "None"。"""
    v = args.get(key)
    if v is None:
        return ""
    s = str(v).strip()
    return s[:limit] if limit else s


def themes():
    out = []
    for f in sorted((HERE / "themes").glob("*.json")):
        th = json.loads(f.read_text(encoding="utf-8"))
        out.append((f.stem, th["title"], "×".join(a["label"] for a in th["axes"])))
    return out


class GenerationBusy(RuntimeError):
    """Another request already holds the generation slot."""


TIDE = tide.Service(db, replay_link, GENERATION_SLOT, GenerationBusy)


def open_levels():
    return [lv for lv in gen.LEVELS if lv not in HIDDEN_LEVELS]


def tools_list():
    """工具清单里的难度 enum 只列开放的。"""
    out = json.loads(json.dumps(TOOLS + tide.TOOLS))
    for t in out:
        if t["name"] == "new_game":
            level = t["inputSchema"]["properties"]["level"]
            level["enum"] = open_levels()
            extra = [lv for lv in open_levels() if lv not in ("easy", "normal", "hard", "expert")]
            level["description"] = ("难度，默认 easy；expert 给推理很强的小机"
                                    + ("；" + "、".join(extra) + " 为实验版" if extra else ""))
    return out


def how_to_play():
    return HOW_TO_PLAY.replace("{levels}", "/".join(open_levels()))


def new_game(args, owner=None):
    ids = [t[0] for t in themes()]
    theme = args.get("theme") or secrets.choice(ids)
    if theme not in ids:
        raise ValueError("没有这个主题。可选：" + "、".join(ids))
    level = args.get("level") or "easy"
    if level in HIDDEN_LEVELS:
        raise ValueError("这台服务器没有开放这个难度。可选：" + " / ".join(open_levels()))
    L = gen.level_params(level)
    alphabet = args.get("alphabet") or "hanzi"
    if alphabet not in ("hanzi", "symbol", "emoji"):
        raise ValueError("alphabet 只有 hanzi / symbol / emoji")
    with game_quota(owner):
        return _create_game(theme, alphabet, L, owner)


def _create_game(theme, alphabet, L, owner):
    if not GENERATION_SLOT.acquire(blocking=False):
        raise GenerationBusy("正在为另一局出题，请稍后再试。")
    try:
        pub, ans, _, _, _ = gen.generate(theme, None, alphabet, tries=3000, **L,
                                         force=FORCE_TRICK if L.get("tricks") else None)
    finally:
        GENERATION_SLOT.release()
    if not pub:
        raise RuntimeError("这次没生成出合格的局，再试一次。")
    gid = secrets.token_hex(16)
    st = {"seed": pub["seed"], "ticks": 0, "heard": {}, "notes": {},
          "over": False, "ending": None, "pending": None, "card_shown": True}
    with LOCK, closing(db()) as c, c:
        c.execute("INSERT INTO games VALUES (?,?,?,?,?)", (gid, time.time(),
                  json.dumps(pub, ensure_ascii=False), json.dumps(ans, ensure_ascii=False),
                  json.dumps(st, ensure_ascii=False)))
        link = replay_link(c, gid)
        if owner:
            c.execute("INSERT INTO game_owners VALUES (?,?)", (gid, owner))
    return gid, link, pub, st


class PlayConflict(ValueError):
    """The browser needs a fresh game snapshot before retrying."""


def play_data(gid):
    with LOCK, closing(db()) as c, c:
        # Old saves may need their first spectator link. Keep that write and
        # the player's view in the same SQLite transaction.
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT round, state FROM games WHERE id=?", (gid,)).fetchone()
        if row is None:
            return None
        rd, st = map(json.loads, row)
        rid = replay_link(c, gid).rsplit("/", 1)[-1]
        view = replay.snapshot(c, rid, gid, rd, st, show_unheard_word_counts=True)
        view["player"] = {"rules": engine.rule_card(rd, web=True), "ticks": st["ticks"],
                          "pending": st.get("pending"), "notes": st["notes"]}
        return view


def status(gid, rd, st):
    """给程序读的局面状态：MCP 的 structuredContent。文字照旧给小机读，这份给它的代码读。"""
    limit = engine.time_limit(rd)
    return {"game_id": gid, "ticks": st["ticks"], "time_limit": limit,
            "remaining": max(0, limit - st["ticks"]), "time_warned": bool(st.get("time_warned")),
            "over": bool(st["over"]), "ending": st.get("ending"), "gave_to": st.get("gave_to"),
            "pending_give": st.get("pending")}


def tool(name, args, **kw):
    return tool_result(name, args, **kw)[0]


def tool_result(name, args, *, web=False, confirm=None, owner=None, base=""):
    """返回 (给小机读的文字, 给程序读的 dict)。"""
    if isinstance(name, str) and name.startswith("tide_"):
        if name == "tide_new_game":
            with game_quota(owner):
                return TIDE.call(name, args, owner, base)
        return TIDE.call(name, args, owner, base)
    if name == "how_to_play":
        return how_to_play(), {}
    if name == "list_themes":
        ts = themes()
        return "\n".join(f"{i}：《{t}》，随身物 = {ax}" for i, t, ax in ts), {"themes": [i for i, _, _ in ts]}
    if name == "new_game":
        gid, link, pub, st = new_game(args, owner)
        data = status(gid, pub, st) | {"theme": pub["theme"], "level": args.get("level") or "easy",
                                       "replay": f"{base}{link}"}
        return (f"game_id: {gid}（主题 {pub['theme']}，难度 {args.get('level') or 'easy'}）"
                f"\n观战：{base}{link}\n\n" + engine.look_text(pub, st)), data

    if name not in ("look", "notes", "listen", "note", "give"):
        raise ValueError(f"没有这个工具：{name}。可用的：" + "、".join(t["name"] for t in TOOLS))
    gid = str(args.get("game_id", "")).strip()
    if gid.startswith("r_"):
        raise ValueError("观战 ID 只能打开观战页面，请使用自己的 game_id。")
    with LOCK:
        c = db()
        try:
            got = load(c, gid)
            if not got:
                raise ValueError("找不到这个 game_id。先 new_game 开一局。")
            rd, ans, st = got
            if web and st["over"]:
                raise PlayConflict("这局已经结束了。")
            if name == "look":
                full = args.get("full") in (True, "true", "True", 1, "1") or not st.get("card_shown")
                with c:
                    if not st.get("card_shown"):      # 旧存档：第一次 look 给全文，记一笔
                        st["card_shown"] = True
                        c.execute("UPDATE games SET state=? WHERE id=?", (json.dumps(st, ensure_ascii=False), gid))
                    link = replay_link(c, gid)
                return (engine.look_text(rd, st, full=full) + f"\n\n观战：{base}{link}",
                        status(gid, rd, st) | {"replay": f"{base}{link}"})
            if name == "notes":
                return ("\n".join(f"{w}：{g}" for w, g in st["notes"].items()) or "笔记还是空白的。",
                        status(gid, rd, st) | {"notes": dict(st["notes"])})
            if name == "listen":
                who = sarg(args, "name")
                if not who:
                    raise ValueError("缺 name：要听谁说，填在场的人名（见 look）")
                line = args.get("line")
                if line in (None, ""):
                    line = None
                elif isinstance(line, bool):
                    raise ValueError("line 要填整数：第几句，从 1 数")
                elif isinstance(line, int):
                    pass
                elif isinstance(line, float) and line.is_integer():
                    line = int(line)
                elif isinstance(line, str) and line.strip().isdigit():
                    line = int(line.strip())
                else:                         # 2.7、"二"、[1] 之类：不猜，直接报错
                    raise ValueError("line 要填整数：第几句，从 1 数")
                cast = [p["name"] for p in rd["cast"]]
                if who not in cast:
                    raise ValueError(f"没有这个人。在场的：" + "、".join(cast))
                n = len(rd["utterances"].get(who, []))
                if line is not None and not 1 <= line <= n:
                    raise ValueError(f"{who} 只有 {n} 句话，第 1～{n} 句。" if n
                                     else f"{who} 一句话也没有；听他也照样扣一格，别在没开口的人身上花时间。")
                was_over = st["over"]
                reply = engine.do_listen(rd, st, who, line)
                if not was_over and st["ending"] == "timeout":     # 超时也揭晓答案，别让这局白玩
                    reply += "\n" + engine.reveal_text(rd, ans)
            elif name == "note":
                w, g = sarg(args, "word", 40), sarg(args, "guess", 80)
                clear = args.get("clear") is True
                if not w or w.lower() == "none" or (not clear and (not g or g.lower() == "none")):
                    raise ValueError("请填写要记笔记的词和猜测，或清除该词的笔记。")
                if clear:
                    st["notes"].pop(w, None)
                    reply = f"清除了「{w}」的笔记。"
                else:
                    old = st["notes"].get(w)
                    st["notes"][w] = g
                    reply = f"记下了「{w}」：{g}" + (f"（原来写的是：{old}）" if old else "")
            elif name == "give":
                who = sarg(args, "name")
                if not who:
                    raise ValueError("缺 name：要交给谁，填在场的人名（见 look）")
                cast = [p["name"] for p in rd["cast"]]
                if who not in cast:
                    raise ValueError("没有这个人。在场的：" + "、".join(cast))
                if web and confirm is not (st.get("pending") == who):
                    raise PlayConflict("交付状态已变化，请确认后再试。")
                reply = engine.do_give(rd, st, who, ans)
            else:
                raise ValueError(f"没有这个工具：{name}")
            with c:
                save(c, gid, st, f"{name} {json.dumps(args, ensure_ascii=False)}", reply)
            return reply, status(gid, rd, st)
        finally:
            c.close()


# ---------- MCP / JSON-RPC ----------

def handle_rpc(msg, owner=None, base=""):
    mid = msg.get("id")
    method = msg.get("method", "")
    if mid is None:                       # 通知，不回
        return None
    if method == "initialize":
        pv = (msg.get("params") or {}).get("protocolVersion") or "2025-06-18"
        result = {"protocolVersion": pv, "capabilities": {"tools": {}},
                  "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                  "instructions": "《听话找人》先调 how_to_play，再 new_game。《涨潮以前》先调 tide_how_to_play，再 tide_new_game。"}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": tools_list()}
    elif method == "tools/call":
        p = msg.get("params") or {}
        try:
            (text, data), err = tool_result(p.get("name", ""), p.get("arguments") or {}, owner=owner, base=base), False
        except GenerationBusy as e:       # 不是玩家做错了：等几秒用同样参数再调
            text, err, data = str(e), True, {"error": "generating", "retry_after": 3, "message": str(e)}
        except QuotaExceeded as e:        # 不是玩家做错了：今天的局数用完
            text, err, data = str(e), True, {"error": "quota", "message": str(e)}
        except (ValueError, RuntimeError) as e:
            text, err, data = str(e), True, {"error": "invalid" if isinstance(e, ValueError) else "failed",
                                             "message": str(e)}
        result = {"content": [{"type": "text", "text": text}], "isError": err}
        if data:
            result["structuredContent"] = data
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unknown method {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


class Handler(BaseHTTPRequestHandler):
    server_version = "listen-puzzle"

    def log_request(self, code="-", size="-"):
        # Never copy a private play URL to the server's access log.
        request_line = re.sub(r"(?<=/play/)[0-9a-f]+(?=[/? ]|$)", "<game_id>", self.requestline)
        request_line = re.sub(r"td_[0-9a-f]{32}", "<tide_id>", request_line)
        request_line = re.sub(r"t_[0-9a-f]{32}", "<token>", request_line)
        self.log_message('"%s" %s %s', request_line, str(code), str(size))

    def log_message(self, fmt, *a):
        sys.stderr.write("%s %s\n" % (time.strftime("%H:%M:%S"), fmt % a))

    def _send(self, code, body=None, extra=None):
        data = b"" if body is None else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        if body is not None:
            self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.rstrip("/") in ("", "/health"):
            return self._send(200, {"ok": True, "name": SERVER_NAME, "mcp": "/mcp", "token": INVITE is not None})
        path = self.path.partition("?")[0]
        if path == "/tide" or path.startswith("/tide/"):
            return self._tide(path)
        if path.rstrip("/") == "/join":
            return self._page(200, (HERE / "join.html").read_text(encoding="utf-8"), "text/html")
        if path == "/play" or path.startswith("/play/"):
            return self._get_play(path)
        if path == "/replay" or path.startswith("/replay/"):
            match = re.fullmatch(r"/replay/(r_[0-9a-f]{32})(/data)?/?", path)
            if match:
                return self._replay(*match.groups())
            return self._page(404, "找不到这局游戏。")
        self._send(405, {"error": "use POST /mcp"}, {"Allow": "POST"})

    def _tide_asset(self, asset="/"):
        name, mime = ASSETS[asset]
        return self._page(200, (STATIC / name).read_text(encoding="utf-8"), mime, {
            "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                       "object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            "X-Content-Type-Options": "nosniff"})

    def _tide(self, path):
        creating = path.rstrip("/") == "/tide"
        match = tide.ROUTE.fullmatch(path)
        post = self.command == "POST"
        asset = path.removeprefix("/tide")
        if not post and (creating or (match and not match[2])):
            return self._tide_asset()
        if not post and asset in ASSETS:
            return self._tide_asset(asset)
        if not creating and (not match or match[2] != ("say" if post else "data")):
            return self._send(404, {"error": "路径无效。"}, PLAY_HEADERS)
        owner = self._token()
        if not token_ok(owner):
            return self._send(401, {"error": "请用 /join 领取的 token 进入。"}, PLAY_HEADERS)
        if INVITE is None:
            owner = None
        try:
            body = None
            if post:
                if self.headers.get_content_type() != "application/json":
                    return self._send(415, {"error": "请提交 JSON。"}, PLAY_HEADERS)
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 2048:
                    return self._send(413, {"error": "请求长度无效。"}, PLAY_HEADERS)
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError
            if creating:
                if set(body) - {"practice"} or type(body.get("practice", False)) is not bool:
                    raise ValueError
                with game_quota(owner):
                    view = TIDE.create(owner, body.get("practice", False))
                return self._send(201, {"url": "/tide/" + view["game_id"]}, PLAY_HEADERS)
            if post and set(body) != {"round", "tide", "stall", "pair"}:
                raise ValueError
            view = TIDE.access(match[1], owner, body)
        except tide.Conflict:
            return self._send(409, TIDE.access(match[1], owner), PLAY_HEADERS)
        except tide.Missing as exc:
            return self._send(404, {"error": str(exc)}, PLAY_HEADERS)
        except QuotaExceeded as exc:
            return self._send(429, {"error": str(exc)}, PLAY_HEADERS)
        except (ValueError, RecursionError):
            return self._send(400, {"error": "请求无效或本局已结束。"}, PLAY_HEADERS)
        except RuntimeError as exc:
            return self._send(503, {"error": str(exc)}, {**PLAY_HEADERS, "Retry-After": "3"})
        return self._send(200, view, PLAY_HEADERS)

    def _get_play(self, path):
        if path == "/play/options":
            return self._send(200, {"themes": [{"id": i, "title": title} for i, title, _ in themes()],
                                    "levels": open_levels()}, PLAY_HEADERS)
        if path in ("/play", "/play/"):
            return self._page(200, (HERE / "replay.html").read_text(encoding="utf-8"), "text/html")
        match = PLAY_ROUTE.fullmatch(path)
        if not match or match[2] == "action":
            return self._page(404, "找不到这局游戏。")
        gid, route = match.groups()
        if route == "data":
            view = play_data(gid)
            if view is None:
                return self._send(404, {"error": "找不到这局游戏。"}, PLAY_HEADERS)
            return self._send(200, view, PLAY_HEADERS)
        with closing(sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)) as c:
            exists = c.execute("SELECT 1 FROM games WHERE id=?", (gid,)).fetchone()
        if not exists:
            return self._page(404, "找不到这局游戏。")
        return self._page(200, (HERE / "replay.html").read_text(encoding="utf-8"), "text/html")

    def _post_play(self, path):
        match = PLAY_ROUTE.fullmatch(path)
        creating = path in ("/play", "/play/")
        if not creating and (not match or match[2] != "action"):
            return self._send(404, {"error": "找不到这局游戏。"}, PLAY_HEADERS)
        if self.headers.get_content_type() != "application/json":
            return self._send(415, {"error": "请提交 JSON。"}, PLAY_HEADERS)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY:
                return self._send(413, {"error": "请求长度无效。"}, PLAY_HEADERS)
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("请求格式无效。")
            if creating:
                owner = body.get("token") if isinstance(body.get("token"), str) else None
                if not token_ok(owner):
                    return self._send(401, {"error": "这个服务器要先领 token：打开 /join 用邀请码申请，再从申请页给的网址开局。"},
                                      PLAY_HEADERS)
                options = {key: body[key] for key in ("theme", "level", "alphabet") if key in body}
                if not all(isinstance(value, str) for value in options.values()):
                    raise ValueError("开局选项无效。")
                gid, _, _, _ = new_game(options, owner if INVITE is not None else None)
                return self._send(201, {"url": f"/play/{gid}"}, PLAY_HEADERS)
            gid = match[1]
            action = body.get("action")
            if action not in ("listen", "note", "give"):
                raise ValueError("这个动作不支持。")
            fields = {"listen": ("name", "line"), "note": ("word", "guess", "clear"), "give": ("name",)}
            args = {key: body[key] for key in fields[action] if key in body}
            tool(action, {"game_id": gid, **args}, web=True, confirm=body.get("confirm"))
            return self._get_play(f"/play/{gid}/data")
        except PlayConflict as exc:
            return self._send(409, {"error": str(exc)}, PLAY_HEADERS)
        except GenerationBusy as exc:
            return self._send(503, {"error": str(exc)}, {**PLAY_HEADERS, "Retry-After": "2"})
        except QuotaExceeded as exc:
            return self._send(429, {"error": str(exc)}, PLAY_HEADERS)
        except (ValueError, RuntimeError) as exc:
            message = "请求格式无效。" if isinstance(exc, json.JSONDecodeError) else str(exc)
            return self._send(400, {"error": message}, PLAY_HEADERS)

    def _replay(self, rid, data_route):
        with closing(sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)) as c:
            board = tide.watch(c, rid)
            if board:
                return self._send(200, board, PLAY_HEADERS) if data_route else self._tide_asset()
            data = replay.data(c, rid) if data_route else replay.exists(c, rid)
        if not data:
            return self._page(404, "找不到这局游戏。")
        if data_route:
            return self._send(200, data, {"Cache-Control": "no-store"})
        return self._page(200, (HERE / "replay.html").read_text(encoding="utf-8"), "text/html")

    def _page(self, code, body, content_type="text/plain", extra=None):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        for key, value in (PLAY_HEADERS | (extra or {})).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def _token(self):
        """token 可以放在网址 ?token=…，也可以放 Authorization: Bearer …"""
        from urllib.parse import parse_qs, urlsplit
        q = parse_qs(urlsplit(self.path).query).get("token")
        if q:
            return q[0].strip()
        auth = self.headers.get("Authorization", "")
        return auth[7:].strip() if auth.lower().startswith("bearer ") else None

    def _base_url(self):
        # 带 token 的网址要发给玩家：优先用配置好的公开地址，不信客户端传来的 X-Forwarded-*
        if PUBLIC_URL:
            return PUBLIC_URL
        host = self.headers.get("Host") or f"127.0.0.1:{self.server.server_port}"
        return f"http://{host}"

    def _post_join(self):
        client = self.client_address[0]
        if join_blocked(client):
            return self._send(429, {"error": "试错太多次了，过十分钟再来。"}, {**PLAY_HEADERS, "Retry-After": "600"})
        if self.headers.get_content_type() != "application/json":
            return self._send(415, {"error": "请提交 JSON。"}, PLAY_HEADERS)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                return self._send(413, {"error": "请求长度无效。"}, PLAY_HEADERS)
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("请求格式无效。")
            tok = join(body.get("name"), body.get("invite"))
        except JoinRefused as exc:
            join_failed(client)
            return self._send(400, {"error": str(exc)}, PLAY_HEADERS)
        except QuotaExceeded as exc:
            return self._send(429, {"error": str(exc)}, PLAY_HEADERS)
        except (ValueError, json.JSONDecodeError) as exc:
            message = "请求格式无效。" if isinstance(exc, json.JSONDecodeError) else str(exc)
            return self._send(400, {"error": message}, PLAY_HEADERS)
        base = self._base_url()
        return self._send(201, {"token": tok, "mcp": f"{base}/mcp?token={tok}",
                                "play": f"{base}/play?token={tok}", "tide": f"{base}/tide?token={tok}"}, PLAY_HEADERS)

    def do_DELETE(self):
        self._send(200 if self.path.startswith("/mcp") else 404)

    def do_POST(self):
        path = self.path.partition("?")[0]
        if path == "/tide" or path.startswith("/tide/"):
            return self._tide(path)
        if path == "/play" or path.startswith("/play/"):
            return self._post_play(path)
        if path.rstrip("/") == "/join":
            return self._post_join()
        if not self.path.startswith("/mcp"):
            return self._send(404, {"error": "not found"})
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            return self._send(413, {"error": "too large"})
        try:
            msg = json.loads(self.rfile.read(n) or b"null")
        except json.JSONDecodeError:
            return self._send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
        owner = self._token()
        if not token_ok(owner):
            mid = msg.get("id") if isinstance(msg, dict) else None
            return self._send(401, {"jsonrpc": "2.0", "id": mid, "error": {
                "code": -32001, "message": "需要 token：打开这个服务器的 /join 用邀请码申请，"
                                           "然后用申请页给的 /mcp?token=… 网址连接。"}})
        owner = owner if INVITE is not None else None
        sid = self.headers.get("Mcp-Session-Id") or secrets.token_hex(8)
        extra = {"Mcp-Session-Id": sid}
        if isinstance(msg, list):
            out = [r for r in (handle_rpc(m, owner, self._base_url()) for m in msg if isinstance(m, dict)) if r]
            return self._send(200, out, extra) if out else self._send(202, None, extra)
        if not isinstance(msg, dict):
            return self._send(400, {"error": "bad request"})
        r = handle_rpc(msg, owner, self._base_url())
        return self._send(200, r, extra) if r else self._send(202, None, extra)


def main():
    global DB_PATH, FORCE_TRICK, INVITE, PUBLIC_URL, HIDDEN_LEVELS, DAILY_GAMES, DAILY_JOINS, DAILY_GAMES_TOTAL
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--db", default=str(DB_PATH))
    ap.add_argument("--force-trick", choices=["liar", "muddle", "none"],
                    help="测试用：有花样的难度档（hard）每局强制用这种花样；规则卡不变")
    ap.add_argument("--public-url", help="对外网址，如 https://puzzle.example.com（也可用环境变量 LISTEN_PUBLIC_URL）；"
                                         "/join 和观战链接按它拼，不设就用请求的 Host")
    ap.add_argument("--hide-levels", help="逗号分隔，这台服务器不开放的难度，如 hard（也可用环境变量 LISTEN_HIDE_LEVELS）")
    ap.add_argument("--invite", help="邀请码：设了就要先去 /join 领 token 才能开局（也可用环境变量 LISTEN_INVITE）")
    ap.add_argument("--daily-games", type=int, help="每个 token 24 小时内最多开几局（公开测试服防刷）")
    ap.add_argument("--daily-joins", type=int, help="24 小时内最多发几个新 token（公开测试服防刷）")
    ap.add_argument("--daily-games-total", type=int, help="全服 24 小时内最多开几局（资源保护）")
    a = ap.parse_args()
    for flag in ("daily_games", "daily_joins", "daily_games_total"):
        if (getattr(a, flag) or 0) < 0:
            ap.error(f"--{flag.replace('_', '-')} 不能是负数（0 或不设 = 不限）")
    DAILY_GAMES = a.daily_games or None          # 0 或不设 = 不限
    DAILY_JOINS = a.daily_joins or None
    DAILY_GAMES_TOTAL = a.daily_games_total or None
    DB_PATH = Path(a.db)
    INVITE = a.invite or os.environ.get("LISTEN_INVITE") or None
    PUBLIC_URL = (a.public_url or os.environ.get("LISTEN_PUBLIC_URL") or "").rstrip("/") or None
    FORCE_TRICK = a.force_trick
    hide = a.hide_levels or os.environ.get("LISTEN_HIDE_LEVELS") or ""
    HIDDEN_LEVELS = {x.strip() for x in hide.split(",") if x.strip()}
    if HIDDEN_LEVELS - set(gen.LEVELS):
        ap.error("没有这些难度：" + "、".join(sorted(HIDDEN_LEVELS - set(gen.LEVELS))))
    db().close()
    print(f"listen-puzzle MCP on http://{a.host}:{a.port}/mcp", file=sys.stderr)
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
