"""只接收公开题面，返回按可见反应分叉的策略树。"""

from itertools import product


def hypotheses(pub):
    stalls = pub["stalls"]
    for first, a, b in product((True, False), *(range(len(s["items"])) for s in stalls)):
        tables = []
        for s, start in zip(stalls, (a, b)):
            ring = s["items"]
            tables.append({w: ring[(start + i * s["step"]) % len(ring)]
                           for i, w in enumerate(s["song"])})
        yield first, tables


def solve(pub, budget):
    def search(worlds, missing, left):
        if not any(missing):
            return {}
        unknown_order = len({order for order, _ in worlds}) > 1
        # 一次有效请求就能定下一整摊的对应。未问过的摊位，
        # 任一首词都可能拿错；换一个词只会置换分支。
        need = int(unknown_order)
        action = None
        first, tables = worlds[0]
        for i, wanted in enumerate(missing):
            if not wanted:
                continue
            song = pub["stalls"][i]["song"]
            known = all(h[1][i][song[0]] == tables[i][song[0]] for h in worlds)
            need += len(wanted) + int(not known)
            if action is None:
                word = next(w for w in song if not known or tables[i][w] in wanted)
                action = i, word
        if left < need:
            return None

        i, word = action
        sentence = (pub["verb"], word) if first else (word, pub["verb"])
        groups = {}
        for order, lex in worlds:
            reply = lex[i][word] if first == order else None
            groups.setdefault(reply, []).append((order, lex))
        branches = {}
        for reply, group in groups.items():
            remaining = missing.copy()
            remaining[i] = remaining[i] - {reply}
            child = search(group, remaining, left - 1)
            if child is None:
                return None
            branches[reply] = child
        return {"say": (i, *sentence), "then": branches}

    return search(list(hypotheses(pub)), [set(s["want"]) for s in pub["stalls"]], budget)
