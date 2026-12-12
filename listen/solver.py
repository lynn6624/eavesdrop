#!/usr/bin/env python3
"""听话找人 · 解题器（校验用，跟主题无关）

模拟一个「一个词都不认识」的玩家。它只拿 round.json 里公开的东西：
  · 在场的人：名字、看得见的随身物（有的人看不见）
  · 每个人说过的外语原文
  · 线索（信封／密令…）的外语原文、留线索的人的名字
  · 词义清单：每条属性轴有哪些值、有哪些关系词（不知道哪个词对哪个）
  · 规则卡上写明的三种句子（但不知道语序）

三种句子（k = 属性轴条数，随身物 = 每条轴取一个值）：
  own   「我 有 〈随身物〉」               2+k 个词
  rel   「A 和 B 是〈关系〉」               3 个词，A/B 是人名或「我」；关系不分方向
  clue  「我的〈关系〉、有〈随身物〉的那位」  3+k 个词，跟 own 同一套语序

每人只带一样东西；台词都是真话。
解法：枚举所有语序；每种语序下按位置把词归类，用看得见的随身物钉死属性词，
同一个词只有一个意思、不同的词不是同一个意思；最后收集所有自洽世界里
线索可能指向的人。绝不读 answer.json。
"""
import itertools

OWN_SLOTS = ("SELF", "HAVE", "ITEM")
REL_SLOTS = ("A", "R", "B")
POSS_SLOTS = ("SELF", "R")


def all_grammars(k):
    for own in itertools.permutations(OWN_SLOTS):
        for item in itertools.permutations(range(k)):
            for rel in itertools.permutations(REL_SLOTS):
                for poss in itertools.permutations(POSS_SLOTS):
                    yield {"own": list(own), "item": list(item), "rel": list(rel), "poss": list(poss)}


def expand_own(g, with_self=True):
    """own 句槽位序列；属性槽写成整数（第几条轴）"""
    out = []
    for s in g["own"]:
        if s == "SELF" and not with_self:
            continue
        if s == "ITEM":
            out += list(g["item"])
        else:
            out.append(s)
    return out


def clue_slots(g):
    return list(g["poss"]) + expand_own(g, with_self=False)


class Inconsistent(Exception):
    pass


class Lex:
    def __init__(self):
        self.cat = {}    # word -> "SELF"/"HAVE"/"REL"/轴号
        self.mean = {}   # word -> concept（钉死的）
        self.rev = {}

    def set_cat(self, w, c):
        if self.cat.get(w, c) != c:
            raise Inconsistent
        self.cat[w] = c
        if c in ("SELF", "HAVE"):
            self.fix(w, c)

    def fix(self, w, concept):
        if self.mean.get(w, concept) != concept or self.rev.get(concept, w) != w:
            raise Inconsistent
        self.mean[w] = concept
        self.rev[concept] = w


def heard_indices(h, n):
    """heard 里的值：整数 = 前几句；集合／列表 = 听过的句号（从 0 数）"""
    if isinstance(h, int):
        return set(range(min(h, n)))
    return {i for i in h if 0 <= i < n}


def solve(pub, hide_items=False, limit=None, ignore_rels=False, heard=None, ignore_dir=False,
          liars="from_pub", tricks="from_pub", lie_check=True):
    """返回 (可能的目标集合, 自洽语序数)。

    hide_items=True：假装随身物全看不见（检查「不解词能不能过」）
    ignore_rels=True：不看关系，只要属性对得上就算（检查「关系是不是必要的」）
    heard={名字: 句数 或 句号集合}：只用听到的那几句（检查「只听一部分能不能推出来」）
    ignore_dir=True：把有方向的关系也当成不分方向（检查「方向是不是必要的」）
    liars：None = 大家都说真话；"maybe" = 可能有一个人句句是假话、也可能没有；"one" = 一定有一个。
           默认读 pub["liar_rule"]（规则卡上写的那条）。
           骗子的话只信「结构」（哪个位置是什么词类），内容不当真——但必须是假的（不能跟可信的台词、他自己身上的东西对上）。
    lie_check=False：不验证「不可信的句子必须是假的」，整句丢掉（旧算法，偏保守）。
           生成器用它来定 hard 的时间预算，免得解题器变聪明以后时间被压得更紧。
    tricks：可能出现的花样列表（最多出现一种），比如 ["liar", "muddle"]；默认读 pub["tricks"]。
           liar   = 有一个人句句是假话
           muddle = 有一个人两次说自己带什么、说得不一样：其中恰好一句是错的
           给了 tricks 就以它为准（同时也包含「什么花样都没有」）；没给就退回旧的 liars 规则。
    """
    if liars == "from_pub":
        liars = pub.get("liar_rule")
    if tricks == "from_pub":
        tricks = pub.get("tricks")
    # 骗子候选按整局算：还没听到的人也可能是骗子（只听一部分时不能漏掉他）
    speakers = [n for n, ls in pub["utterances"].items() if ls]
    pub_full = pub
    if heard is not None:
        picked = {n: heard_indices(heard.get(n, 0), len(ls)) for n, ls in pub["utterances"].items()}
        open_world = any(len(picked[n]) < len(ls) for n, ls in pub["utterances"].items())
        pub = dict(pub, utterances={n: [ls[i] for i in sorted(picked[n])]
                                    for n, ls in pub["utterances"].items()})
    else:
        open_world = False
    axes = pub["inventory"]["axes"]
    k = len(axes)
    names = {p["name"] for p in pub["cast"]} | {pub["sender"]}
    cast = [p["name"] for p in pub["cast"]]
    visible = {} if hide_items else {
        p["name"]: tuple(p["item"]) for p in pub["cast"] if p.get("item")}
    values = [[(i, v) for v in ax["values"]] for i, ax in enumerate(axes)]
    clue = pub["clue"].split()

    full = pub_full["utterances"]
    if tricks:
        # 每个假设 = 一组「不可信的台词」(说话人, 原文)；空集 = 没有花样
        hyps = [frozenset()]
        if "liar" in tricks:
            hyps += [frozenset((n, l) for l in full[n]) for n in speakers]
        if "muddle" in tricks:
            # 前后矛盾只会表现成「同一个人两次说自己带什么、说得不一样」：
            # 只有说了两句以上「我有……」的人才可疑，错的是其中一句。
            # （look 里标着每句几个词，玩家看得出谁说了两句长句。）
            #
            # 「恰好一句是错的」怎么落实：假设里只拿掉其中一句，其余照常当真话用。
            # 留下的那句「我有……」是真的，而每人只带一样东西，所以被拿掉的那句
            # （跟它词不一样）必然是假的——不用另外检查。两句词一样就不算矛盾，不进假设。
            #
            # 只听了一部分时也不偷看：判断「谁可疑」只用玩家在 look 里看得到的东西——
            # 每人有几句、每句几个词（不看没听到那句的内容）。两句里没听到的那句被拿掉，
            # 等于「听到的这句是真的」；听到的那句被拿掉，等于「听到的这句可能是错的」。
            # 两种都留着，所以不会用玩家还没拿到的信息去排除候选。
            #
            # 复读（同一句「我有」原样说两遍）不是前后矛盾：两句都听到了、一模一样，就不进假设。
            # 只听到一句时还不知道另一句一不一样，照样可疑。
            own_len = 2 + len(pub_full["inventory"]["axes"])
            for n in speakers:
                owns = [l for l in full[n] if len(l.split()) == own_len]
                if len(owns) == 2:            # 生成器只会造恰好两句；多了少了都不是这种花样
                    got = [l for l in pub["utterances"].get(n, []) if len(l.split()) == own_len]
                    if len(got) == 2 and got[0] == got[1]:
                        continue
                    hyps += [frozenset([(n, l)]) for l in owns]
    else:
        opts = {None: [None], "maybe": [None] + speakers, "one": speakers}[liars]
        hyps = [frozenset() if n is None else frozenset((n, l) for l in full[n]) for n in opts]
    liar_opts = list(dict.fromkeys(hyps))

    answers, ok = set(), 0
    grammars = all_grammars(k)
    if pub.get("plus"):
        from plus.search import grammars as filtered
        spare = sum(len(l.split()) == 3 for ls in full.values() for l in ls) - sum(
            len(l.split()) == 3 for ls in pub["utterances"].values() for l in ls)
        pub = dict(pub, spare=spare)
        basic = clue[:2] + clue[3:] if "hop" in pub["plus"] else clue
        grammars = filtered(k, pub, names, basic)
    for g in grammars:
        g_ok = False
        for liar in liar_opts:
            try:
                res = _solve(g, k, pub, names, cast, visible, values, clue, ignore_rels, open_world,
                             ignore_dir, liar, lie_check)
            except Inconsistent:
                continue
            if res:
                g_ok = True
                answers |= res
        ok += g_ok
        if limit and len(answers) >= limit:
            break
    return answers, ok


def _solve(g, k, pub, names, cast, visible, values, clue, ignore_rels=False, open_world=False,
           ignore_dir=False, liar=frozenset(), lie_check=True):
    lex = Lex()
    claim = {}       # person -> tuple(words per axis)
    rels = {}        # frozenset{a, b} -> (rel word, A, B)；A、B 按这种语序读出来的位置
    flags = pub.get("plus", ())
    second = None
    if "hop" in flags:
        second = clue[2]
        clue = clue[:2] + clue[3:]
        lex.set_cat(second, "REL")
    own_slots = expand_own(g)
    # Separate attribute vocabulary only. SELF and HAVE never overlap.
    def attribute(w):
        return ("item:" + w) if "poly" in flags else w

    lies_own = []    # (speaker, words)：不可信的「我有」——规则说它是假的，最后要验证它确实不对
    lies_rel = []    # (R 词, A, B)：不可信的关系句——同上

    for speaker, lines in pub["utterances"].items():
        for line in lines:
            ws = line.split()
            if len(ws) == 2 + k:
                if any(w in names for w in ws):
                    raise Inconsistent
                slot = dict(zip(own_slots, ws))
                lex.set_cat(slot["SELF"], "SELF")
                lex.set_cat(slot["HAVE"], "HAVE")
                words = tuple(attribute(slot[i]) for i in range(k))
                for i, w in enumerate(words):
                    lex.set_cat(w, i)
                if (speaker, line) in liar:
                    lies_own.append((speaker, words))   # 不信内容，但它得是假的
                    continue
                if claim.get(speaker, words) != words:
                    raise Inconsistent
                claim[speaker] = words
                if speaker in visible:
                    for i, w in enumerate(words):
                        lex.fix(w, (i, visible[speaker][i]))
            elif len(ws) == 3:
                slot = dict(zip(g["rel"], ws))
                who = {}
                for key in ("A", "B"):
                    w = slot[key]
                    if w in names:
                        who[key] = w
                    else:
                        lex.set_cat(w, "SELF")
                        who[key] = speaker
                if slot["R"] in names or who["A"] == who["B"]:
                    raise Inconsistent
                lex.set_cat(slot["R"], "REL")
                if (speaker, line) in liar:
                    lies_rel.append((slot["R"], who["A"], who["B"]))   # 不信内容，但它得是假的
                    continue
                pair = frozenset((who["A"], who["B"]))     # 一对人只有一种关系
                fact = (slot["R"], who["A"], who["B"])
                if pair in rels and rels[pair][0] != slot["R"]:
                    raise Inconsistent
                if pair in rels and rels[pair] != fact:
                    # 同一个词、两种方向都说过：只有不分方向的词才可能
                    rels[pair] = (slot["R"], None, None)
                else:
                    rels.setdefault(pair, fact)
            else:
                raise Inconsistent

    directed = set(pub["inventory"].get("directed", [])) if not ignore_dir else set()
    # 提示（中文写明的一条关系）：钉死那个关系词，有方向的还能钉死语序里 A、B 谁前谁后
    for h in pub.get("hints", []):
        pair = frozenset((h["a"], h["b"]))
        if pair not in rels:
            continue
        w, A, B = rels[pair]
        lex.fix(w, "r:" + h["rel"])
        if h["rel"] in directed and (A, B) != (h["a"], h["b"]):
            raise Inconsistent
    for w, A, B in rels.values():
        if A is None and lex.mean.get(w, "")[2:] in directed:
            raise Inconsistent
    # 骗子（前后矛盾里被拿掉的那句也一样）说的必须是假话：跟可信的台词说成同一件事就不行。
    # 关系词意思还没定时，不知道有没有方向——那就只在「同一个词、同一个方向」时判它说了真话（保守）。
    for w, A, B in (lies_rel if lie_check else []):
        f = rels.get(frozenset((A, B)))
        if f and f[0] == w:
            same_dir = f[1] is None or (f[1], f[2]) == (A, B)
            meaning = lex.mean.get(w)
            # 反过来说的：只有词义已经确定、而且是不分方向的关系，才算说了真话
            if same_dir or (meaning is not None and meaning[2:] not in directed):
                raise Inconsistent

    if len(clue) != 3 + k or any(w in names for w in clue):
        raise Inconsistent
    cs = dict(zip(clue_slots(g), clue))
    if "negative" in flags and cs["HAVE"].startswith("≠"):
        raise Inconsistent
    lex.set_cat(cs["SELF"], "SELF")
    lex.set_cat(cs["HAVE"], "HAVE")
    lex.set_cat(cs["R"], "REL")
    negated = None
    for i in range(k):
        if cs[i].startswith("≠"):
            negated = i
            cs[i] = cs[i][1:]
        cs[i] = attribute(cs[i])
        lex.set_cat(cs[i], i)
    if "poly" in flags:
        for w in (cs["SELF"], cs["HAVE"]):
            if attribute(w) in lex.cat:
                raise Inconsistent

    # 线索里的关系词可能是哪个意思：钉死了就一个，没钉死就是剩下的任何一个
    rc = cs["R"]
    if rc in lex.mean:
        r_opts = [lex.mean[rc][2:]]
    else:
        r_opts = [r for r in pub["inventory"]["relations"] if "r:" + r not in lex.rev]
    sender = pub["sender"]

    def matches(p, r):
        if ignore_rels:
            return True
        f = rels.get(frozenset((p, sender)))
        if f is None:
            return open_world        # 还有没听到的话：没听到不代表没有
        w, A, B = f
        if w != rc:
            return False
        if r in directed:            # 「我的〈r〉」= 这个人是写信人的 r
            return (A, B) == (p, sender)
        return True

    rel_match = sorted({p for r in r_opts for p in cast if matches(p, r)})
    if second and not ignore_rels:
        from plus.search import reachable
        rel_match = reachable(cast, sender, (rc, second), rels, lex,
                              pub["inventory"]["relations"], directed, pub["spare"], pub.get("relay"))
    if not rel_match:
        raise Inconsistent

    if flags:
        from plus.search import eligible
        return eligible(lex, values, cs, negated, visible, claim,
                        lies_own if lie_check else [], rel_match)

    # 每条轴上还没钉死的词：枚举单射赋值
    per_axis = []
    for i in range(k):
        free = sorted(w for w, c in lex.cat.items() if c == i and w not in lex.mean)
        left = [v for v in values[i] if v not in lex.rev]
        if len(free) > len(left):
            raise Inconsistent
        per_axis.append([dict(zip(free, perm)) for perm in itertools.permutations(left, len(free))])

    found = set()
    for combo in itertools.product(*per_axis):
        m = dict(lex.mean)
        for d in combo:
            m.update(d)
        target = tuple(m[cs[i]][1] for i in range(k))
        # 不可信的「我有」不能恰好说中他自己真带的东西（看得见的才查得了）
        if any(sp in visible and tuple(m[w][1] for w in words) == visible[sp]
               for sp, words in lies_own if lie_check):
            continue
        for p in rel_match:
            if p in claim:
                if tuple(m[w][1] for w in claim[p]) == target:
                    found.add(p)
            elif p in visible:
                if visible[p] == target:
                    found.add(p)
            else:
                found.add(p)        # 看不见也没说过：排除不了
        if len(found) == len(rel_match):
            break
    return found
