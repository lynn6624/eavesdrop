#!/usr/bin/env python3
"""听话找人 · 一局的生成器（主题包驱动）

内核不变：留线索的人走了，线索是一句外语，指向在场的某个人；玩家只能听大家说话来破译。
主题包（themes/*.json）决定皮：场景文案、人名、身份、随身物的属性轴、关系词、结局。

每局随机：谁是谁、谁带什么、谁跟谁什么关系、词形、语序。
难度旋钮：--people 在场人数、--decoys 冒认者个数、--visible 随身物看得见的概率。

两道验收（solver.py，一个一个词都不认识的解题器）：
  A. 把随身物全藏起来（等于不解词、只靠对词形）→ 候选 ≥2
  B. 正常视野 → 候选 ==1，就是目标
外加：目标自己不说「我有某物」，免得线索上的词直接跟他的台词对上。

用法：
  python3 gen.py --theme ferry
  python3 gen.py --theme starport --people 5 --decoys 2
  python3 gen.py --theme ferry --stats --tries 300
"""
import argparse
import json
import random
from pathlib import Path

import solver

HERE = Path(__file__).resolve().parent
THEMES = HERE / "themes"

ONSET = ["帕", "涅", "阿", "切", "卢", "弥", "苏", "缇", "戈", "萨", "厄", "喀", "忒", "威", "洛", "昙"]
NUCLEUS = ["乌", "恩", "缇", "弥", "阿", "伊", "奥", "厄", "耶", "瓦", "汝", "内"]
SYMBOLS = ["◆", "▲", "◼", "✦", "✧", "❖", "⟡", "⬢", "⬟", "◈", "◉", "◎", "◇", "△", "▣", "❂",
           "⬡", "⬠", "✶", "✹", "⊕", "⊗", "⌘", "☍", "♁"]
EMOJIS = ["🌊", "🔔", "🪢", "⛵", "🥖", "🌡️", "🪣", "🐚", "🧭", "🪝", "🕳️", "🌫️", "🪤", "🧵", "🍶", "🪞",
          "🦀", "🪨", "🕯️", "🧂", "🦴", "🪶", "🍄", "🐌", "🫧"]


TEXT_KEYS = ("title", "item_text", "clue_name", "place", "intro", "card_intro", "clock",
             "silent", "confirm", "endings", "reveal", "hint_text")


def load_theme(tid):
    return json.loads((THEMES / f"{tid}.json").read_text(encoding="utf-8"))


def make_word(rng, alphabet, used, banned):
    for _ in range(1000):
        if alphabet == "symbol":
            w = rng.choice(SYMBOLS)
        elif alphabet == "emoji":
            w = rng.choice(EMOJIS)
        else:
            n = 1 if rng.random() < 0.5 else 2
            w = "".join(rng.choice(ONSET) + rng.choice(NUCLEUS) for _ in range(n))
        if w not in used and w not in banned:
            used.add(w)
            return w
    raise RuntimeError("词表用尽：换个字母表，或者主题里的词义太多")


def build_lexicon(rng, th, alphabet):
    concepts = ["SELF", "HAVE"] + ["r:" + r for r in th["relations"]]
    for i, ax in enumerate(th["axes"]):
        concepts += [f"{i}:{v}" for v in ax["values"]]
    used = set()
    return {c: make_word(rng, alphabet, used, set(th["names"])) for c in concepts}


def item_text(th, item):
    return th["item_text"].format(*item)


# ---------- 事实 ----------

def build_facts(rng, th, n_people, n_decoys, p_visible, n_rel_decoys=0, p_dir=0.0, vis_decoy=1.0):
    k = len(th["axes"])
    names = rng.sample(th["names"], n_people + 1)
    sender, cast_names = names[0], names[1:]
    roles = rng.sample(th["roles"], n_people)
    order = rng.sample(cast_names, n_people)
    target = order[0]
    decoys = order[1:1 + n_decoys]
    rel_decoys = order[1 + n_decoys:1 + n_decoys + n_rel_decoys]
    others = order[1 + n_decoys + n_rel_decoys:]

    directed = th.get("directed", [])
    sym = [r for r in th["relations"] if r not in directed]
    if directed and rng.random() < p_dir:
        rel = rng.choice(directed)
    else:
        rel = rng.choice([r for r in th["shareable"] if r not in directed])
    t_item = tuple(rng.choice(ax["values"]) for ax in th["axes"])
    items = {target: t_item}
    taken = {t_item}
    for d in decoys:                 # 冒认者：同一种关系，随身物只差一条轴
        for _ in range(100):
            i = rng.randrange(k)
            it = list(t_item)
            it[i] = rng.choice([v for v in th["axes"][i]["values"] if v != t_item[i]])
            it = tuple(it)
            if it not in taken:
                break
        taken.add(it)
        items[d] = it
    for d in rel_decoys:             # 关系冒认者：东西一模一样，关系不对
        items[d] = t_item
    for p in others:
        while True:
            it = tuple(rng.choice(ax["values"]) for ax in th["axes"])
            if it not in taken:
                taken.add(it)
                items[p] = it
                break

    relations = {(target, sender): rel}      # (a, b): a 是 b 的 rel
    for d in decoys:
        relations[(d, sender)] = rel
    used = {frozenset(k) for k in relations}
    for p in others + rel_decoys:
        # 关系冒认者一定跟写信人有关系（只是不是那一种），这样听到就能排除，不必等听完所有人
        opts = [o for o in cast_names if o != p and frozenset((p, o)) not in used]
        tgt = sender if p in rel_decoys or not opts else rng.choice([sender] + opts)
        used.add(frozenset((p, tgt)))
        if p in rel_decoys and rel in directed:
            # 方向冒认者：同一个词、方向反了——是「写信人是他的 rel」，不是「他是写信人的 rel」
            relations[(sender, p)] = rel
            continue
        if tgt == sender:
            relations[(p, tgt)] = rng.choice([x for x in sym if x != rel])
            continue
        relations[(p, tgt)] = rng.choice(th["relations"])

    # 有方向的关系一出现，就给一条中文提示（不涉及写信人，免得直接泄底）
    hints = []
    if directed:
        dpairs = [(a, b, r) for (a, b), r in relations.items() if r in directed and sender not in (a, b)]
        if rel in directed and not dpairs:
            free = [(a, b) for a in cast_names for b in cast_names
                    if a != b and frozenset((a, b)) not in used]
            if free:
                a, b = rng.choice(free)
                r = rng.choice(directed)
                relations[(a, b)] = r
                used.add(frozenset((a, b)))
                dpairs = [(a, b, r)]
        if dpairs:
            a, b, r = rng.choice(dpairs)
            hints.append({"a": a, "b": b, "rel": r})

    # 冒认者默认看得见；vis_decoy<1（expert）时有的冒认者藏起来，只能靠他自己的「我有」去认
    visible = {target} | {p for p in decoys + rel_decoys if vis_decoy >= 1 or rng.random() < vis_decoy} \
        | {p for p in others if rng.random() < p_visible}
    cast = [{"name": n, "role": r, "action": a} for n, (r, a) in zip(cast_names, roles)]
    return {"sender": sender, "cast": cast, "target": target, "decoys": decoys + rel_decoys, "hints": hints,
            "items": items, "relations": relations, "visible": visible, "rel": rel}


# ---------- 台词 ----------

def say_own(g, lx, item):
    m = {"SELF": lx["SELF"], "HAVE": lx["HAVE"]}
    m.update({i: lx[f"{i}:{v}"] for i, v in enumerate(item)})
    return " ".join(m[s] for s in solver.expand_own(g))


def say_rel(g, lx, speaker, a, b, r):
    m = {"A": lx["SELF"] if a == speaker else a,
         "B": lx["SELF"] if b == speaker else b,
         "R": lx["r:" + r]}
    return " ".join(m[s] for s in g["rel"])


def say_clue(g, lx, rel, item):
    m = {"SELF": lx["SELF"], "R": lx["r:" + rel], "HAVE": lx["HAVE"]}
    m.update({i: lx[f"{i}:{v}"] for i, v in enumerate(item)})
    return " ".join(m[s] for s in solver.clue_slots(g))


def rel_is_true(f, a, b, r):
    """「a 是 b 的 r」（或不分方向的「a 和 b 是 r」）在这局里是不是真的"""
    if r in f.get("directed", []):
        return f["relations"].get((a, b)) == r
    return r in (f["relations"].get((a, b)), f["relations"].get((b, a)))


def rel_zh(a, b, r, f):
    return f"{a} 是 {b} 的 {r}" if r in f.get("directed", []) else f"{a} 和 {b} 是 {r}"


def build_utterances(rng, f, g, lx, chatter=0.0):
    """chatter>0：同一件事可能有第二个人再说一遍，还会多几句跟谁都无关的闲话。
    话多了，就不是每句都非听不可——限时才有取舍。"""
    names = [p["name"] for p in f["cast"]]
    out = {n: [] for n in names}

    def add(sp, fo, zh):
        if (fo, zh) not in out[sp]:
            out[sp].append((fo, zh))

    liar = f.get("liar")
    honest = [n for n in names if n != liar]      # 真话只让老实人说

    for (a, b), r in f["relations"].items():
        # 当事人自己说，或者别人替他说（写信人已经走了，只能别人说）
        if a in honest and rng.random() < 0.6:
            sp = a
        elif b in honest and rng.random() < 0.4:
            sp = b
        else:
            sp = rng.choice([n for n in honest if n not in (a, b)] or [n for n in honest if n != a])
        add(sp, say_rel(g, lx, sp, a, b, r), rel_zh(a, b, r, f))
        if rng.random() < chatter:
            sp2 = rng.choice([n for n in honest if n != sp])
            add(sp2, say_rel(g, lx, sp2, a, b, r), rel_zh(a, b, r, f))
    if chatter and not f.get("lean"):
        # 只取无序的一对（x 排在 y 前）：不然 (甲,乙) 和 (乙,甲) 可能一起被抽中，一对人有了两种关系
        pairs = [(x, y) for i, x in enumerate(names) for y in names[i + 1:]
                 if (x, y) not in f["relations"] and (y, x) not in f["relations"]]
        for a, b in rng.sample(pairs, min(len(pairs), 2)):
            r = rng.choice(f["rel_pool"])
            f["relations"][(a, b)] = r
            sp = a if a in honest and rng.random() < 0.5 else rng.choice([n for n in honest if n != a])
            add(sp, say_rel(g, lx, sp, a, b, r), rel_zh(a, b, r, f))
    echo = f.get("echo")
    # 常规档收信人不说「我有」；说错话的人、复读的人下面单独安排，这里不再给他们加
    reporters = [p for p in honest
                 if (f.get("allow_self") or p != f["target"])
                 and p not in (f.get("muddle"), echo) and rng.random() < 0.7]
    quiet = f.get("quiet", 0)
    if quiet:
        # 收信人看得见、又一定没有「我有」长句，开局又标着每句几个词：这种人太少，不听也猜得中。
        # 让至少 quiet 个「看得见、没长句」的人（收信人算一个），收信人藏在里面。
        loud = set(reporters) | {x for x in (liar, f.get("muddle"), echo) if x}
        def plain():
            return [p for p in names if p in f["visible"] and p not in loud]
        while len(plain()) < quiet:
            pick = [p for p in reporters if p in f["visible"]]
            if pick:                  # 先让看得见的人少说一句「我有」
                drop = rng.choice(pick)
                reporters.remove(drop)
                loud.discard(drop)
                continue
            hidden = [p for p in names if p not in f["visible"] and p not in loud]
            if not hidden:
                break
            f["visible"].add(rng.choice(hidden))   # 再不够，就让一个本来不说「我有」的人亮出东西
    for p in reporters:
        add(p, say_own(g, lx, f["items"][p]), "我 有 " + " ".join(f["items"][p]))
    mud = f.get("muddle")
    if mud:
        # 前后矛盾：他先说对一句「我有……」，又说错一句（只差一条轴），两句打架
        real = f["items"][mud]
        add(mud, say_own(g, lx, real), "我 有 " + " ".join(real))
        i = rng.randrange(len(real))
        wrong = list(real)
        wrong[i] = rng.choice([v for v in f["axis_values"][i] if v != real[i]])
        add(mud, say_own(g, lx, tuple(wrong)), "（说错的）我 有 " + " ".join(wrong))
    if liar:
        # 骗子句句是假话：冒充收信人——谎称自己跟写信人是那种关系、带着信封上那样东西
        t_item, l_item = f["items"][f["target"]], f["items"][liar]
        if f.get("disguise") == "any":
            # 冒充谁都行：多半学某个冒认者或旁人的东西，也可能随口编一样；只要不是他自己真带的
            pool = [it for n, it in f["items"].items() if n != liar and it != l_item]
            fake = rng.choice(pool) if pool and rng.random() < 0.7 else None
            while fake is None or fake == l_item:
                fake = tuple(rng.choice(vals) for vals in f["axis_values"])
        else:
            fake = t_item if t_item != l_item else tuple(
                rng.choice([v for v in vals if v != x]) for x, vals in zip(l_item, f["axis_values"]))
        add(liar, say_own(g, lx, fake), "（假话）我 有 " + " ".join(fake))
        if f.get("mask"):
            # Vary the source, direction and number of false claims. Every
            # extra statement must still be false after chatter was added.
            pool = [(a, b, r) for a in names + [f["sender"]] for b in names + [f["sender"]]
                    for r in [f["rel"], *f["rel_pool"]] if a != b and not rel_is_true(f, a, b, r)]
            for a, b, r in rng.sample(pool, rng.choice([0, 1, 1, 2, 2, 2, 3, 4])):
                add(liar, say_rel(g, lx, liar, a, b, r), "（假话）" + rel_zh(a, b, r, f))
        elif not rel_is_true(f, liar, f["sender"], f["rel"]):      # 骗子嘴里不能漏出真话
            add(liar, say_rel(g, lx, liar, liar, f["sender"], f["rel"]),
                "（假话）" + rel_zh(liar, f["sender"], f["rel"], f))
    if echo:
        # 复读：把「我有……」原样说两遍（骗子就把同一句谎话说两遍）。
        # 不然「有人说了两句我有」只会出现在前后矛盾局，看句长就能认出花样。
        if echo == liar:
            fo, zh = next((fo, zh) for fo, zh in out[liar] if zh.startswith("（假话）我 有"))
        else:
            fo, zh = say_own(g, lx, f["items"][echo]), "我 有 " + " ".join(f["items"][echo])
            out[echo].append((fo, zh))
        out[echo].append((fo, zh + "（又说了一遍）"))
    for n in out:
        rng.shuffle(out[n])
    return out


def build_round(rng, th, alphabet, n_people, n_decoys, p_visible, n_rel_decoys=0, chatter=0.0, p_dir=0.0,
                liar_rule=None, p_liar=0.0, tricks=None, p_trick=0.0, kind="auto",
                vis_decoy=1.0, expose=True, disguise="target", quiet=0, plus=()):
    """expose=False（expert）：骗子、说错话的人、复读的人不再强制看得见，谎话不能靠眼睛当场拆穿。
    三种人用同一条规则，免得「看不看得见」泄露这局是哪种花样。
    disguise="any"：骗子冒充的东西不一定是收信人的（不白送密令的翻译）。"""
    k = len(th["axes"])
    f = build_facts(rng, th, n_people, n_decoys, p_visible, n_rel_decoys, p_dir, vis_decoy)
    f["disguise"] = disguise
    g = rng.choice(list(solver.all_grammars(k)))
    lx = build_lexicon(rng, th, alphabet)
    f["rel_pool"] = [r for r in th["relations"] if r not in th.get("directed", [])]
    f["directed"] = th.get("directed", [])
    f["axis_values"] = [ax["values"] for ax in th["axes"]]
    # kind：这局放哪种花样。"auto" = 按概率现抽；generate() 会先抽好再传进来，
    # 这样筛选以后各种花样的比例还是 p_trick 定的那样（不然好过验收的那种会越筛越多）
    if kind == "auto":
        kind = None
        if tricks:
            if rng.random() < p_trick:
                kind = rng.choice(tricks)
        elif liar_rule == "one" or (liar_rule and rng.random() < p_liar):
            kind = "liar"
    if kind == "muddle":
        # 说错话的人：不是收信人、不是冒认者；看得见他带的东西，才能判断哪句是错的
        pool = [p["name"] for p in f["cast"] if p["name"] != f["target"] and p["name"] not in f["decoys"]] \
            or [p["name"] for p in f["cast"] if p["name"] != f["target"]]
        f["muddle"] = rng.choice(pool)
        if expose:
            f["visible"].add(f["muddle"])
    if kind == "liar":
        # 骗子：不是收信人，也不是冒认者（免得一个人身上叠两层花样）；
        # 看得见他带的东西，这样才有机会当场拆穿
        pool = [p["name"] for p in f["cast"] if p["name"] != f["target"] and p["name"] not in f["decoys"]] \
            or [p["name"] for p in f["cast"] if p["name"] != f["target"]]
        f["liar"] = rng.choice(pool)
        if expose:
            f["visible"].add(f["liar"])
    if tricks and "muddle" in tricks and kind != "muddle":
        # 前后矛盾有可能出现的局，非前后矛盾时也安排一个人复读「我有」，人选规则跟说错话的人一样
        pool = [p["name"] for p in f["cast"] if p["name"] != f["target"] and p["name"] not in f["decoys"]] \
            or [p["name"] for p in f["cast"] if p["name"] != f["target"]]
        f["echo"] = rng.choice(pool)
        if expose:
            f["visible"].add(f["echo"])
    if quiet:
        f["quiet"] = quiet
    if plus:
        from plus.design import prepare, encode
        if "lean" in plus:
            f["lean"] = True
            chatter *= 0.6
        clue_item = prepare(rng, f, lx, plus)
    utt = build_utterances(rng, f, g, lx, chatter)
    t_item = f["items"][f["target"]]
    clue = say_clue(g, lx, f["rel"], clue_item if plus else t_item)

    cast_pub = []
    for p in f["cast"]:
        vis = p["name"] in f["visible"]
        it = f["items"][p["name"]]
        cast_pub.append({**p, "item": list(it) if vis else None,
                         "item_text": item_text(th, it) if vis else th["hidden_text"]})
    seed = rng.randrange(1 << 30)
    pub = {
        "seed": seed, "theme": th["id"], "alphabet": alphabet,
        "sender": f["sender"], "cast": cast_pub, "clue": clue,
        "inventory": {"axes": [{"label": a["label"], "values": a["values"]} for a in th["axes"]],
                      "relations": th["relations"], "directed": th.get("directed", [])},
        "hints": f["hints"],
        "liar_rule": None if tricks else liar_rule,
        "tricks": tricks or None,
        "utterances": {n: [fo for fo, _ in ls] for n, ls in utt.items()},
        "text": {k: th[k] for k in TEXT_KEYS},
    }
    ans = {
        "seed": seed, "theme": th["id"],
        "target": f["target"], "decoys": f["decoys"], "relation": f["rel"], "liar": f.get("liar"),
        "muddle": f.get("muddle"), "echo": f.get("echo"),
        "target_item": item_text(th, t_item),
        "items": {n: item_text(th, it) for n, it in f["items"].items()},
        "relations": [rel_zh(a, b, r, f) for (a, b), r in f["relations"].items()],
        "grammar": g,
        "lexicon": {w: c for c, w in lx.items()},
        "gloss": {n: [{"foreign": fo, "zh": zh} for fo, zh in ls] for n, ls in utt.items()},
    }
    if plus:
        pub["plus"] = list(plus)
        if "relay" in f:
            pub["relay"] = f["relay"]
        pub["clue"] = encode(clue, f, lx, clue_item, ans)
    return pub, ans


LEVELS = {
    # 在场人数、属性冒认者、关系冒认者、限时方式
    "easy":   dict(people=4, decoys=1, rel_decoys=0, timing="loose", quiet=3),
    "normal": dict(people=5, decoys=1, rel_decoys=1, timing="minus_one", p_dir=0.4, quiet=3),
    "hard":   dict(people=5, decoys=2, rel_decoys=1, timing="tight", chatter=0.6, p_dir=0.5,
                  tricks=["liar", "muddle"], p_trick=0.6, quiet=3),
    # 给强小机：多一个人、有人藏着随身物、关系一定有方向、时间只多给三句、花样更常见也更难当场拆穿
    "expert": dict(people=6, decoys=2, rel_decoys=1, timing="slack", slack=3, chatter=0.6, p_dir=1.0,
                   tricks=["liar", "muddle"], p_trick=0.8, visible=0.4, vis_decoy=0.5,
                   expose=False, disguise="any", card="terse", quiet=3),
}



def directed_without_hint(pub, ans):
    """台词里用了有方向的关系，却没有中文提示：玩家没法摸方向，这局不要。"""
    if pub.get("hints"):
        return False
    directed = set(pub["inventory"].get("directed", []))
    return any(r.split()[-1] in directed for r in ans["relations"])


def check(pub, ans, need_rels=False):
    full, n_g = solver.solve(pub, limit=2)
    shallow, _ = solver.solve(pub, hide_items=True, limit=2)
    k = len(pub["inventory"]["axes"])
    said_own = any(len(l.split()) == 2 + k for l in pub["utterances"].get(ans["target"], []))
    self_allowed = "veil" in pub.get("plus", ())
    ok = (len(shallow) >= 2 and full == {ans["target"]} and (self_allowed or not said_own)
          and not directed_without_hint(pub, ans))
    c = {"full": sorted(full), "shallow": sorted(shallow), "grammars": n_g,
         "pass_a": len(shallow) >= 2, "pass_b": full == {ans["target"]},
         "no_shortcut": not said_own}
    if self_allowed:
        del c["no_shortcut"]
        c["target_self_report"] = said_own
    if need_rels and ok:
        norel, _ = solver.solve(pub, ignore_rels=True, limit=2)
        c["norel"] = sorted(norel)
        c["pass_c"] = len(norel) >= 2
        ok = c["pass_c"]
    if ok and (ans.get("liar") or ans.get("muddle")):
        naive, _ = solver.solve(pub, liars=None, tricks=[], limit=2)
        c["naive"] = sorted(naive)
        c["pass_e"] = naive != {ans["target"]}   # 不怀疑骗子就会出错：骗子非抓不可
        ok = c["pass_e"]
    if ok and (ans["relation"] in pub["inventory"]["directed"] or "hop" in pub.get("plus", ())):
        nodir, _ = solver.solve(pub, ignore_dir=True, limit=2)
        c["nodir"] = sorted(nodir)
        c["pass_d"] = len(nodir) >= 2      # 方向非看不可
        ok = c["pass_d"]
    c["ok"] = ok
    return c


def min_lines(pub, target, lie_check=False):
    """最少听几句就能推出唯一答案（玩家可以挑任意一句听）。

    精确最小要枚举所有子集，太慢；这里从「全听」出发，一句一句试着拿掉，
    拿掉以后还能唯一解就真拿掉。得到的是一个「极小」方案：保证存在、可能不是最小。
    限时按它定，只会偏宽，不会出现「限时内根本推不出来」的局。
    """
    lines = [(n, i) for n, ls in pub["utterances"].items() for i in range(len(ls))]
    keep = set(lines)

    def ok(subset):
        heard = {}
        for n, i in subset:
            heard.setdefault(n, set()).add(i)
        # 时间预算按旧的保守算法（不利用「骗子的话必是假的」）定：多给玩家一点余量
        got, _ = solver.solve(pub, limit=2, heard=heard, lie_check=lie_check)
        return got == {target}

    rng = random.Random(pub["seed"])
    order = lines[:]
    rng.shuffle(order)
    for ln in order:
        if ok(keep - {ln}):
            keep.discard(ln)
    plan = {}
    for n, i in sorted(keep):
        plan.setdefault(n, []).append(i + 1)      # 给人看的句号从 1 数
    return len(keep), plan


def drop_one_ratio(pub, target):
    """放弃任意一句（玩家可以挑着听）以后，还能唯一解的选法占多少。"""
    lines = [(n, i) for n, ls in pub["utterances"].items() for i in range(len(ls))]
    good = 0
    for drop in lines:
        heard = {}
        for n, i in lines:
            if (n, i) != drop:
                heard.setdefault(n, set()).add(i)
        got, _ = solver.solve(pub, limit=2, heard=heard)
        good += got == {target}
    return good / len(lines) if lines else 0


def set_timing(pub, ans, timing, slack=2):
    total = sum(len(v) for v in pub["utterances"].values())
    if timing == "loose":
        pub["time_limit"] = total + 2
        return True
    if timing == "exact":
        pub["time_limit"] = total
        return True
    if timing == "minus_one":
        # 差一句听完：玩家必须放弃一个人的一句话，取舍是真的
        m, plan = min_lines(pub, ans["target"])
        if m > total - 1:          # 必须全听完才唯一，这一句砍不得
            return False
        # 玩家可以放弃任意一句：至少一半的放弃选法还得能解，免得取舍变成抽签
        good = drop_one_ratio(pub, ans["target"])
        if good < 0.5:
            return False
        pub["time_limit"] = total - 1
        ans["min_plan"] = plan
        ans["drop_one_ok"] = round(good, 2)
        return True
    if timing == "slack":
        # expert：用跟验收同样的（会利用「骗子必假」的）解题器算极小方案，再多给 slack 句。
        # 宽松版在 expert 里常常要全听才排除得掉「谁都可能是骗子」，那样几乎出不了题
        m, plan = min_lines(pub, ans["target"], lie_check=True)
        lim = m + slack
    else:
        m, plan = min_lines(pub, ans["target"])
    if timing != "slack":
        lim = m + max(2, (total - m) // 2)   # 比最优多一点余量，但听不完所有人
    if lim >= total:                     # 紧不起来：得全听，没有取舍
        return False
    pub["time_limit"] = lim
    ans["min_plan"] = plan
    return True


def generate(theme, seed=None, alphabet="hanzi", people=4, decoys=1, visible=0.6, tries=3000,
             rel_decoys=0, timing="loose", chatter=0.0, p_dir=0.0, liar_rule=None, p_liar=0.0,
             tricks=None, p_trick=0.0, force=None, vis_decoy=1.0, expose=True, disguise="target", card="full", slack=2, quiet=0, plus=()):
    """force：测试用，强制这局用哪种花样（"liar"/"muddle"/"none"）；规则卡照常按 tricks 写，不泄露。"""
    th = load_theme(theme) if isinstance(theme, str) else theme
    if people + 1 > len(th["names"]) or people > len(th["roles"]):
        raise ValueError("人数超过主题里的名字／身份数")
    if decoys + rel_decoys >= people:
        raise ValueError("冒认者得比在场人数少")
    base = seed if seed is not None else random.randrange(1 << 30)
    pick = random.Random(base)
    if tricks:
        want = pick.choice(tricks) if pick.random() < p_trick else None
    elif liar_rule == "one" or (liar_rule and pick.random() < p_liar):
        want = "liar"
    else:
        want = None
    if force:
        want = None if force == "none" else force
    for i in range(tries):
        pub, ans = build_round(random.Random(base + i), th, alphabet, people, decoys, visible, rel_decoys, chatter, p_dir,
                               liar_rule, p_liar, tricks, p_trick, kind=want,
                               vis_decoy=vis_decoy, expose=expose, disguise=disguise, quiet=quiet, plus=plus)
        if card != "full":
            pub["card"] = card         # 规则卡写法（terse = 只讲规则、不教解法）；在验收前写上，验证器读到的就是玩家看到的卡
        c = check(pub, ans, need_rels=rel_decoys > 0)
        if c["ok"] and set_timing(pub, ans, timing, slack):
            return pub, ans, c, i + 1, base + i
    return None, None, None, tries, None


def level_params(level):
    """一个难度档的全部出题旋钮。命令行、MCP、网页都从这里拿，免得哪边漏传新旋钮。"""
    if level not in LEVELS:
        raise ValueError("难度只有 " + " / ".join(LEVELS))
    return dict(LEVELS[level])


def cli_params(a):
    """命令行参数 → generate 的旋钮。给了 --level 就整档照搬 LEVELS，单个旋钮参数不再生效。"""
    if a.level:
        return level_params(a.level)
    tricks = [t.strip() for t in a.tricks.split(",") if t.strip()] if a.tricks else None
    return dict(people=a.people, decoys=a.decoys, rel_decoys=a.rel_decoys, timing=a.timing, visible=a.visible,
                chatter=a.chatter, p_dir=a.p_dir, liar_rule=a.liar_rule, p_liar=a.p_liar,
                tricks=tricks, p_trick=a.p_trick)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--theme", default="ferry", help="themes/ 里的主题名")
    ap.add_argument("--level", choices=list(LEVELS), help="难度档；给了就整档照搬 LEVELS，下面的单个旋钮不再生效")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--alphabet", choices=("hanzi", "symbol", "emoji"), default="hanzi")
    ap.add_argument("--people", type=int, default=4)
    ap.add_argument("--decoys", type=int, default=1)
    ap.add_argument("--rel-decoys", type=int, default=0)
    ap.add_argument("--timing", choices=("loose", "exact", "minus_one", "tight", "slack"), default="loose")
    ap.add_argument("--visible", type=float, default=0.6)
    ap.add_argument("--chatter", type=float, default=0.0, help="闲话量 0～1：话越多越能挑着听")
    ap.add_argument("--p-dir", type=float, default=0.0, help="目标关系是有方向关系（姐姐/师傅…）的概率")
    ap.add_argument("--liar-rule", choices=("maybe", "one"), help="规则卡：可能有骗子 / 一定有骗子")
    ap.add_argument("--p-liar", type=float, default=0.0, help="maybe 规则下真的放一个骗子的概率")
    ap.add_argument("--tricks", help="可能出现的花样，逗号分隔：liar,muddle（给了就覆盖 --liar-rule）")
    ap.add_argument("--p-trick", type=float, default=0.0, help="真的出一种花样的概率")
    ap.add_argument("--tries", type=int, default=3000)
    ap.add_argument("--out", default=str(HERE / "round.json"))
    ap.add_argument("--answer", default=str(HERE / "answer.json"))
    ap.add_argument("--stats", action="store_true", help="只统计合格率，不写文件")
    a = ap.parse_args(argv)
    kw = cli_params(a)
    th = load_theme(a.theme)

    if a.stats:
        # 每个草稿都走 generate(tries=1)：和正式出题同一条路（选花样、规则卡写法、限时），只是不重试
        base = a.seed if a.seed is not None else random.randrange(1 << 30)
        ok = 0
        kinds = {"无花样": 0, "骗子": 0, "前后矛盾": 0}
        for i in range(a.tries):
            pub, ans, _, _, _ = generate(th, base + i, a.alphabet, tries=1, **kw)
            if pub:
                ok += 1
                kinds["骗子" if ans.get("liar") else "前后矛盾" if ans.get("muddle") else "无花样"] += 1
        extra = "（" + "、".join(f"{k} {v}" for k, v in kinds.items()) + "）" if (kw.get("tricks") or kw.get("liar_rule")) else ""
        print(f"[{th['title']}] {a.tries} 局：合格 {ok}{extra}")
        return

    pub, ans, c, n, seed = generate(th, a.seed, a.alphabet, tries=a.tries, **kw)
    if not pub:
        print(f"{a.tries} 次都不合格 —— 约束太紧或者线索不足，得改参数。")
        return
    Path(a.out).write_text(json.dumps(pub, ensure_ascii=False, indent=1), encoding="utf-8")
    Path(a.answer).write_text(json.dumps(ans, ensure_ascii=False, indent=1), encoding="utf-8")
    total = sum(len(v) for v in pub["utterances"].values())
    print(f"[{th['title']}] 合格（第 {n} 次，seed {seed}）")
    print(f"  藏起随身物后候选 {len(c['shallow'])}+ 个：{c['shallow']}")
    if "norel" in c:
        print(f"  无视关系后候选 {len(c['norel'])}+ 个：{c['norel']}")
    print(f"  正常视野候选 {len(c['full'])} 个：{c['full']}（自洽语序 {c['grammars']} 种）")
    print(f"  台词共 {total} 句，限时 {pub['time_limit']} 句" + (f"，一种够用的听法（{sum(map(len, ans['min_plan'].values()))} 句）：{ans['min_plan']}" if "min_plan" in ans else ""))
    print(f"  谜底写在 {a.answer}，别给玩家看")


if __name__ == "__main__":
    main()
