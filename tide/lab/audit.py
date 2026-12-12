"""独立验收。只读题面、实际词典和策略树，不导入生成器、模拟器或求解器。"""

from itertools import product


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def dictionaries(stall):
    # 从物品反查词，按箭头转动整张词条。
    names = stall["song"]
    items = stall["items"]
    if stall["step"] == -1:
        items = items[::-1]
    for _ in items:
        yield dict(zip(names, items))
        items = items[1:] + items[:1]


def verify(pub, answer, tree):
    stalls = pub["stalls"]
    require(len(stalls) == 2, "摊位数")
    words = [pub["verb"]]
    objects = []
    for s in stalls:
        n = len(s["items"])
        require(6 <= n <= 8 and len(s["song"]) == n, "歌长")
        require(s["step"] in (-1, 1), "方向")
        require(len(s["want"]) == len(set(s["want"])) == 2
                and set(s["want"]) <= set(s["items"]), "清单")
        words.extend(s["song"])
        objects.extend(s["items"])
    for values in (words, objects):
        require(all(isinstance(v, str) and v for v in values)
                and len(set(values)) == len(values), "空项或重复")

    seen_answer = False
    depths = []
    edges = {}
    for pos, left, right in product((0, 1), *map(dictionaries, stalls)):
        lex = (left, right)
        seen_answer |= answer == (pos, lex)
        node = tree
        bag = set()
        targets = set(stalls[0]["want"] + stalls[1]["want"])
        for tick in range(1, pub["limit"] + 1):
            require(node and "say" in node, "提前停止")
            i, *pair = node["say"]
            require(i in (0, 1) and len(pair) == 2 and pub["verb"] in pair, "句型")
            require(any(w in lex[i] for w in pair), "非本摊词")
            result = None
            if pair[pos] == pub["verb"]:
                result = lex[i][pair[1 - pos]]
                bag.add(result)
            edges.setdefault(id(node), (node, set()))[1].add(result)
            require(result in node["then"], "缺少反应分支")
            node = node["then"][result]
            if targets <= bag:
                require(node == {}, "完成后仍开口")
                depths.append(tick)
                break
        else:
            raise ValueError("涨潮时仍缺物品")
    require(seen_answer, "谜底与公开规则冲突")
    for node, observed in edges.values():
        require(set(node["then"]) == observed, "虚构反应")
    return depths
