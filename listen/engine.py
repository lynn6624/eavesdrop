#!/usr/bin/env python3
"""听话找人 · 引擎（跟主题无关）

出题只读 round.json（公开的，主题文案也在里面）。answer.json 只在交出去那一刻读，用来判结局。

用法：
  python3 engine.py themes                          # 有哪些主题
  python3 engine.py new [--theme ferry] [--seed N] [--alphabet hanzi|symbol|emoji]
                        [--people 4] [--decoys 1]   # 开新的一局
  python3 engine.py look                            # 看场景、线索、在场的人、规则卡、剩余时间
  python3 engine.py listen <名字>                    # 听某人说一句（花时间）
  python3 engine.py note <词> <猜测>                 # 记笔记
  python3 engine.py notes                           # 翻笔记
  python3 engine.py log                             # 看走过的路
  python3 engine.py give <名字>                      # 交出去（要连说两次，第二次才算）
"""
import argparse
import json
import random
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROUND_FILE = HERE / "round.json"
ANSWER_FILE = HERE / "answer.json"


def load_round():
    if not ROUND_FILE.exists():
        sys.exit("还没有局。先跑：python3 engine.py new")
    return json.loads(ROUND_FILE.read_text(encoding="utf-8"))


def time_limit(rd):
    """全部台词听一遍，再多两句余量；重复听也算时间。"""
    return rd.get("time_limit") or sum(len(v) for v in rd["utterances"].values()) + 2


def get_state(db, rd):
    row = db.execute("SELECT state FROM game WHERE id=1").fetchone()
    if row:
        st = json.loads(row[0])
        if st.get("seed") == rd["seed"]:
            return st
    return {"seed": rd["seed"], "ticks": 0, "heard": {}, "notes": {},
            "over": False, "ending": None, "pending": None}


def clock(rd, st):
    T = rd["text"]["clock"]
    if st["over"]:
        return "这一局已经结束了。重开一局再来。"
    lim = time_limit(rd)
    left = lim - st["ticks"]
    feel = T["zero"] if left <= 0 else T["low"] if left <= 2 else T["half"] if left <= lim // 2 else T["plenty"]
    return f"{T['label']} · 还能听 {max(left, 0)} 句（交出去不花时间）· {feel}"


TRICK_TEXT = {
    "liar": "骗子：有一个人说的每一句都是假话",
    "muddle": "前后矛盾：有一个人两次说自己带着什么，说得不一样——其中恰好一句是错的，他别的话都对"
              "（把同一句「我有……」原样说两遍的人也有，那不算矛盾）",
}


def trick_card(tricks):
    if not tricks:
        return []
    return ["⚠ 这局可能有花样，最多一种，也可能什么都没有。可能的花样："] + \
        [f"    · {TRICK_TEXT[t]}" for t in tricks] + \
        ["  是哪一种、在谁身上，都不告诉你——得从台词里自己察觉。"]


def rule_card(rd, *, web=False):
    inv = rd["inventory"]
    k = len(inv["axes"])
    total = sum(len(v) for v in rd["utterances"].values())
    labels = "」「".join(a["label"] for a in inv["axes"])
    directed = inv.get("directed", [])
    sym = [r for r in inv["relations"] if r not in directed]
    dir_note = f"「{'」「'.join(sym)}」不分方向（A 和 B 是{sym[0]} = B 和 A 是{sym[0]}）"
    if directed and rd.get("hints"):
        dir_note += (f"；「{'」「'.join(directed)}」有方向（A 是 B 的{directed[0]} ≠ B 是 A 的{directed[0]}），"
                     "这门话里，3 词句的两个人名里排在固定一个位置的那位才是「{0}」那一方，是前是后每门话不一样。"
                     "上面那条中文提示说的关系，台词里一定有人用这门话说过".format(directed[0]))
        if rd.get("card") != "terse":     # expert 的卡只讲规则，不教解法
            dir_note += ("——听到那句（说提示里那两人关系的 3 词句；当事人自己说的话，其中一个名字会换成「我」），"
                         "对一下谁在前，就能直接定下这门话的规矩；没听到的话，就得结合别的线索去推")
    elif directed:
        dir_note += f"；「{'」「'.join(directed)}」有方向，不过这局的台词里没用到它们（所以也没有提示）"
    words = ["我", "有"] + inv["relations"] + [v for a in inv["axes"] for v in a["values"]]
    # 成分清单每局打乱：免得「我、有、颜色、徽章」这种固定排法被当成词序
    rng = random.Random(rd.get("seed", 0))
    axes = [f"一个{x['label']}" for x in inv["axes"]]
    own_parts = ["我", "有"] + axes
    clue_parts = ["我", "一个关系词", "有"] + axes
    rng.shuffle(own_parts)
    rng.shuffle(clue_parts)
    clue_dir = ""
    if directed and rd.get("hints"):
        clue_dir = (f"。有方向的关系照字面读：{rd['text']['clue_name']}上的「我的{directed[0]}」"
                    f"= 那位是写{rd['text']['clue_name']}的人的{directed[0]}（不是反过来）")
    clue_rules = [
        f"  · {rd['text']['clue_name']}上 {3 + k} 个词：意思是「我的某种关系、带着某样东西的那位」。成分（不分先后）："
        + "、".join(clue_parts)
        + f"。开头两个词是「我」和关系词（谁前谁后得自己摸）；后面是「有」加随身物，顺序跟 {2 + k} 个词那种句子去掉「我」之后一模一样"
        + clue_dir
    ]
    if rd.get("plus"):
        flags = rd["plus"]
        hop = "hop" in flags
        clue_rules = [
            ("收信人也可能说假话或前后矛盾。" if "mask" in flags else "")
            + "同类句子的词序固定。物品的各属性词连在一起，每个维度恰取一个值，顺序固定。"
            "不同人可带相同物品，每对不同的人至多有一条关系（含方向）。",
            "每个意思只有一个词形。" + ("关系和属性可以同形，各自类别内一词一义，其余词不重用。"
                                  if "poly" in flags else "每个词形也只有一个意思。"),
            f"  · {rd['text']['clue_name']}上 {3 + k + hop} 个词，头两个是写信人的「我」和关系词，先后未知。"
            + ("第三词是第二个关系词。先找写信人的第一种关系人，再找此人的第二种关系人。"
               "中间人可有多个，任一路径成立即可。" if hop else "找写信人的这种关系人。")
            + "每一步「甲的某关系人乙」都表示乙是甲的这种关系人。"
            + "末尾是物品句去掉「我」，顺序不变。收信人须同时满足关系和全部属性条件。"
        ]
        if "relay" in flags:
            clue_rules.append("第一步只在以下人中选中间人：" + "、".join(rd["relay"]) + "。")
        if "negative" in flags:
            clue_rules.append("属性词前的 ≠ 表示该维度取清单中这个值以外的任一值，其余维度须相同。")
    return [
        f"{rd['text']['card_intro']}（下面列的是这门话里可能出现的全部意思，不一定每个都用上。"
        "只列中文意思，不列外语词形，哪个外语词对哪个意思得自己摸；台词里的外语词一定对得上这里的某个意思）：",
        "  " + "、".join(words),
        "  其中「" + "」「".join(inv["relations"]) + "」是关系；"
        + "；".join(f"{a['label']}：" + "、".join(a["values"]) for a in inv["axes"]),
        "人名在这门话里照原样念。其他的词——包括「我」「有」——都是这门话里的词，得自己认。",
        "",
        "这门话里的句子只有三种意思。下面只列每种句子由哪些词组成，并不代表顺序——词序每门话都不一样，得自己从台词里摸：",
        f"  · {2 + k} 个词：说话的人说自己带着什么。成分（不分先后）：" + "、".join(own_parts),
        "  · 3 个词：某两人是什么关系。成分：两个人名（说的是自己就用「我」）、一个关系词。" + dir_note,
        *clue_rules,
        "每人身上只带一样东西：看得见的就是他全部的家当，说「我有……」说的也是这一样。",
        "同一对人之间最多只有一种关系（甲和乙是邻居，就不会同时是朋友）。同一种关系可以有好几对人"
        "（好几个人都可以是同一个人的邻居、上司……），这不代表有人说谎。谁跟谁有关系，台词里一定有说真话的人用这门话说过（骗子、说错的那句不算数）；全听完了都没有真话提到的两个人，就是没关系。",
        *(["开场那条中文提示（不是外语台词）一定是真的。"] if rd.get("hints") else []),
        ("除了花样里说的那些，" if rd.get("tricks") else "除了骗子，" if rd.get("liar_rule") else "") + "大家说的都是真话。有的人话少，有的人一直不开口；看不见的东西只能靠听。",
        ("灰色格子标着第几句和词数，点灰格子听那一句。点身份表里的「已听」按钮，可以听下一句没听过的台词。"
         if web else "每个人有几句话、每句几个词，上面都标着；可以挑第几句听（listen 名字 句号），不挑就听他下一句没听过的。"),
    ] + ({"maybe": ["⚠ 这局可能混着一个骗子：他说的每一句都是假话。也可能根本没有骗子。"],
          "one": ["⚠ 这局一定混着一个骗子：他说的每一句都是假话。"]}.get(rd.get("liar_rule"), [])) \
      + trick_card(rd.get("tricks")) + ([f"时间不够把所有人的话都听完（一共 {total} 句，只能听 {time_limit(rd)} 句）；"
          "没听到的话里可能还有关系，别把「没听到」当成「没有」。"]
         if time_limit(rd) < total else []) \
      + ["交人（give）不花格子：最后一格听完照样可以交。"
         "时间用完以后就只能交了：再听会先被拦下提醒一次（不算数），第二次还要听，就算来不及、这局结束。"]


def short_card(rd):
    """第二次起的 look：规则卡只给一句提醒和这局的要点，全文用 look full 再看。"""
    out = ["（规则卡开局时给过全文；要再看用 look 加 full=true。要点：句子只有三种，词序自己摸；"
           "每人只带一样东西；人名照原样念，其他词都得自己认。）"]
    if rd.get("tricks"):
        out.append("⚠ 这局可能有花样（" + "、".join(TRICK_TEXT[t].split("：")[0] for t in rd["tricks"])
                   + "），最多一种，也可能没有。")
    elif rd.get("liar_rule"):
        out.append("⚠ 这局" + ("可能" if rd["liar_rule"] == "maybe" else "一定") + "混着一个骗子。")
    return out


def look_text(rd, st, full=True):
    T = rd["text"]
    lines = [l.format(sender=rd["sender"], clue=rd["clue"]) for l in T["intro"]]
    if st["over"]:
        lines = ["【这局已经结束了】" + (f"（交给了 {st['gave_to']}）" if st.get("gave_to") else "（时间到了）"), ""] + lines
    for h in rd.get("hints", []):
        lines.append(T["hint_text"].format(a=h["a"], b=h["b"], rel=h["rel"]))
    lines += ["", f"{T['place']}的人："]
    for p in rd["cast"]:
        said_all = rd["utterances"].get(p["name"], [])
        got = heard_set(st, p["name"], len(said_all))
        if not said_all:
            tag = "（一直没开口，听也花时间）"
        else:
            parts = [f"第{i + 1}句{len(x.split())}词" + ("✓" if i in got else "") for i, x in enumerate(said_all)]
            tag = "（" + "，".join(parts) + "）"
        lines.append(f"  · {p['name']}，{p['role']}，{p['action']}；{p['item_text']} {tag}")
        for i in sorted(got):
            lines.append(f"      第{i + 1}句「{said_all[i]}」")
    lines += [""] + (rule_card(rd) if full else short_card(rd)) + ["", clock(rd, st)]
    return "\n".join(lines)


def heard_set(st, name, n=None):
    """听过的句号集合。兼容旧存档（整数 = 前几句，旧版听完会继续往上加）；n 给了就裁到 0～n-1。"""
    h = st["heard"].get(name, [])
    got = set(range(h)) if isinstance(h, int) else {i for i in h if isinstance(i, int)}
    return {i for i in got if 0 <= i < n} if n is not None else got


def do_listen(rd, st, name, line=None):
    """听某人说一句。line = 第几句（从 1 数），不给就听他下一句没听过的。"""
    names = [p["name"] for p in rd["cast"]]
    if st["over"]:
        return clock(rd, st)
    if name not in names:
        return f"{rd['text']['place']}没有这个人。在场的：" + "、".join(names)
    lines = rd["utterances"].get(name, [])
    if line is not None and lines and not 1 <= line <= len(lines):
        return f"{name} 只有 {len(lines)} 句话，第 1～{len(lines)} 句。"
    st["pending"] = None
    if st["ticks"] >= time_limit(rd):    # 时间已经用完还要听
        if not st.get("time_warned"):
            # 第一次只拦下提醒：小机常想「再确认一句」，答案都推出来了却因此整局报废
            st["time_warned"] = True
            return ("（时间已经到了，这一下没有听，也不算数。现在只能交出去：give 名字。"
                    "再 listen 一次就真的来不及了，这局按超时结束。）")
        st["over"], st["ending"] = True, "timeout"    # 提醒过还要听：船开了
        return rd["text"]["endings"]["timeout"]
    st["ticks"] += 1
    if not lines:
        out = rd["text"]["silent"].format(name=name) + "\n（听一句就算掉一格，不管他有没有开口）"
    else:
        got = heard_set(st, name, len(lines))
        if line is not None:
            i = line - 1
        else:
            rest = [j for j in range(len(lines)) if j not in got]
            i = rest[0] if rest else 0
        again = "（又说了一遍，照样花时间）" if i in got else ""
        got.add(i)
        st["heard"][name] = sorted(got)
        out = f"{name} 第{i + 1}句{again}：「{lines[i]}」"
    out += "\n" + clock(rd, st)
    if st["ticks"] >= time_limit(rd):
        out += "\n（时间到了：现在只来得及交出去。再听一句就来不及了。）"
    return out


def do_give(rd, st, name, ans=None):
    T = rd["text"]
    names = [p["name"] for p in rd["cast"]]
    if st["over"]:
        return clock(rd, st)
    if name not in names:
        return f"{T['place']}没有这个人。在场的：" + "、".join(names)
    if st.get("pending") != name:
        st["pending"] = name
        return T["confirm"].format(name=name)
    st["over"], st["gave_to"] = True, name
    if ans is None:
        if not ANSWER_FILE.exists():
            st["ending"] = "blind"
            return T["endings"]["blind"].format(name=name)
        ans = json.loads(ANSWER_FILE.read_text(encoding="utf-8"))
    kind = "right" if name == ans["target"] else "decoy" if name in ans["decoys"] else "wrong"
    st["ending"] = kind
    fmt = dict(name=name, sender=rd["sender"], recipient=ans["target"], relation=ans["relation"])
    return T["endings"][kind].format(**fmt) + "\n" + reveal_text(rd, ans, name)


def reveal_text(rd, ans, gave_to=None):
    """结局揭晓：线索原意、该交给谁、这局有什么花样。交错、超时都给，好让玩家知道错在哪。"""
    T = rd["text"]
    out = T["reveal"].format(clue_name=T["clue_name"], relation=ans["relation"], item=ans["target_item"])
    if gave_to is None:
        out += f"\n该交给的人是 {ans['target']}。"
    liar = ans.get("liar")
    if liar:
        out += f"\n这局的骗子是 {liar}" + ("——你把东西交给了他。" if gave_to == liar else "。")
    elif ans.get("muddle"):
        out += f"\n这局的花样是「前后矛盾」：{ans['muddle']} 有一句话说错了。"
    elif rd.get("tricks"):
        out += "\n这局其实没有花样。"
    elif rd.get("liar_rule") == "maybe":
        out += "\n这局其实没有骗子。"
    return out


def main():
    sys.path.insert(0, str(HERE))
    import gen
    ap = argparse.ArgumentParser(description="听话找人：听不懂的话里，找出线索指的那个人。")
    ap.add_argument("--save", type=Path, default=HERE / "game.sqlite3")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("themes", help="列出主题")
    nw = sub.add_parser("new", help="开新的一局")
    nw.add_argument("--theme", default="ferry")
    nw.add_argument("--seed", type=int)
    nw.add_argument("--alphabet", choices=("hanzi", "symbol", "emoji"), default="hanzi")
    nw.add_argument("--people", type=int, default=4)
    nw.add_argument("--decoys", type=int, default=1)
    nw.add_argument("--level", choices=list(gen.LEVELS),
                    help="难度档；给了就整档照搬 gen.LEVELS（和网页、MCP 一样），--people/--decoys 不再生效")
    sub.add_parser("look", help="看场景")
    li = sub.add_parser("listen", help="听某人说一句")
    li.add_argument("name")
    li.add_argument("line", nargs="?", type=int, help="第几句（从 1 数），不给就听下一句没听过的")
    n = sub.add_parser("note", help="记笔记")
    n.add_argument("word")
    n.add_argument("guess")
    sub.add_parser("notes", help="翻笔记")
    sub.add_parser("log", help="看历史")
    gv = sub.add_parser("give", help="交出去")
    gv.add_argument("name")
    a = ap.parse_args()

    if a.cmd == "themes":
        for f in sorted((HERE / "themes").glob("*.json")):
            th = json.loads(f.read_text(encoding="utf-8"))
            print(f"{f.stem}\t{th['title']}\t属性轴：" + "×".join(x["label"] for x in th["axes"]))
        return

    if a.cmd == "new":
        kw = gen.level_params(a.level) if a.level else dict(people=a.people, decoys=a.decoys)
        pub, ans, c, _, _ = gen.generate(a.theme, a.seed, a.alphabet, **kw)
        if not pub:
            sys.exit("生成不出合格的局，换个参数试试。")
        ROUND_FILE.write_text(json.dumps(pub, ensure_ascii=False, indent=1), encoding="utf-8")
        ANSWER_FILE.write_text(json.dumps(ans, ensure_ascii=False, indent=1), encoding="utf-8")
        a.save.unlink(missing_ok=True)
        print(f"新的一局 ·《{pub['text']['title']}》\n")
        a.cmd = "look"

    rd = load_round()
    db = sqlite3.connect(a.save)
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS game (id INTEGER PRIMARY KEY, state TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS log (id INTEGER PRIMARY KEY, action TEXT, reply TEXT)")
            st = get_state(db, rd)
            if a.cmd == "look":
                reply = look_text(rd, st)
            elif a.cmd == "listen":
                was_over = st["over"]
                reply = do_listen(rd, st, a.name, a.line)
                if not was_over and st["ending"] == "timeout" and ANSWER_FILE.exists():
                    reply += "\n" + reveal_text(rd, json.loads(ANSWER_FILE.read_text(encoding="utf-8")))
            elif a.cmd == "note":
                old = st["notes"].get(a.word)
                st["notes"][a.word] = a.guess
                reply = f"记下了「{a.word}」：{a.guess}" + (f"（原来写的是：{old}）" if old else "")
            elif a.cmd == "notes":
                reply = "\n".join(f"{w}：{g}" for w, g in st["notes"].items()) or "笔记还是空白的。"
            elif a.cmd == "give":
                reply = do_give(rd, st, a.name)
            elif a.cmd == "log":
                rows = db.execute("SELECT action, reply FROM log ORDER BY id").fetchall()
                reply = "\n\n".join(f"> {x}\n{y}" for x, y in rows) or "还没有记录。"
            if a.cmd in ("listen", "note", "give"):
                db.execute("INSERT OR REPLACE INTO game VALUES (1, ?)", (json.dumps(st, ensure_ascii=False),))
                arg = getattr(a, "name", None) or f"{a.word} {a.guess}"
                db.execute("INSERT INTO log (action, reply) VALUES (?, ?)", (f"{a.cmd} {arg}", reply))
        print(reply)
    finally:
        db.close()


if __name__ == "__main__":
    main()
