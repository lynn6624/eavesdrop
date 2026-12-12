"""《涨潮以前》实验台。运行 python3 bench.py --rounds 500 --seed 0。"""

import argparse
from collections import Counter
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
import random
import sys

from audit import verify
from policy import solve

# listen/gen.py 自己用顶层 import solver；仅在本实验脚本中加路径。
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "listen"))
import gen as listen_gen  # noqa: E402

GOODS = [
    "灯油 灯芯 火柴 提灯 铜铃 玻璃罩 烛台 蜡烛",
    "缆绳 木桨 帆布 浮球 木栓 船钩 竹篙 水桶",
]


def deal(seed):
    rng = random.Random(seed)
    cast = rng.sample(listen_gen.load_theme("ferry")["names"], 2)
    used = set()

    def word():
        return listen_gen.make_word(rng, "hanzi", used, set(cast))

    pub = {"verb": word(), "stalls": [], "limit": 7}
    tables = []
    for name, stock in zip(cast, GOODS):
        items = rng.sample(stock.split(), rng.randint(6, 8))
        song = [word() for _ in items]
        step = rng.choice([-1, 1])
        pub["stalls"].append(dict(name=name, items=items, step=step,
                                   song=song, want=rng.sample(items, 2)))
        index = rng.randrange(len(items))
        table = {}
        for w in song:
            table[w] = items[index]
            index = (index + step) % len(items)
        tables.append(table)
    return pub, (rng.randrange(2), tuple(tables))


def generate(seed):
    pub, answer = deal(seed)
    tree = solve(pub, pub["limit"])
    if tree is None:
        raise ValueError(f"seed {seed}: 没有保胜策略")
    depths = verify(pub, answer, tree)
    return pub, answer, tree, depths


def sweep(pub):
    """只看语序是否对、清单是否齐。不重复试已成功发音的词。"""
    reverse = False
    for i, stall in enumerate(pub["stalls"]):
        wanted = set(stall["want"])
        for word in stall["song"]:
            pair = (pub["verb"], word)
            result = yield (i, *(pair[::-1] if reverse else pair))
            if result is None:
                reverse = True
                result = yield (i, *pair[::-1])
            wanted.discard(result)
            if not wanted:
                break


def follow(tree):
    while tree:
        result = yield tree["say"]
        tree = tree["then"][result]


def respond(pub, answer, action):
    """已选定的合法两词句，返回可见实物或 None（复述）。"""
    pos, tables = answer
    i, a, b = action
    if (a, b)[pos] != pub["verb"]:
        return None
    return tables[i][(b, a)[pos]]


def play(pub, answer, player, trace=False):
    wanted = {x for s in pub["stalls"] for x in s["want"]}
    action = next(player)
    for tick in range(1, pub["limit"] + 1):
        i, a, b = action
        result = respond(pub, answer, action)
        if trace:
            label = "复述" if result is None else "递来" if result in wanted else "误拿"
            print(tick, pub["stalls"][i]["name"], a, b, label, result or "")
        wanted.discard(result)
        if not wanted:
            return tick
        if tick < pub["limit"]:
            action = player.send(result)
    return None


def shape(s):
    a, b = map(s["items"].index, s["want"])
    n = len(s["items"])
    return n, min((a-b) % n, (b-a) % n)


@lru_cache(None)
def coverage(n, distance):
    """每个试词子集能覆盖几个起点？相隔半圈时仍按起点计重。"""
    pairs = [(1 << j) | (1 << ((j + distance) % n)) for j in range(n)]
    return [sum(mask & pair == pair for pair in pairs) for mask in range(1 << n)]


@lru_cache(None)
def best_sweep(first, second, budget):
    """额外赠送正确语序。逐摊扫，允许依据第一摊完成时间优化第二摊。"""
    c1, c2 = coverage(*first), coverage(*second)
    best = [0] * (budget + 1)
    for mask, count in enumerate(c2):
        k = mask.bit_count()
        if k <= budget:
            best[k] = max(best[k], count)
    for k in range(1, budget + 1):
        best[k] = max(best[k], best[k-1])

    @lru_cache(None)
    def wins(mask):
        left = budget - mask.bit_count()
        if left < 3 or c1[mask] == first[0]:
            return 0
        scores = []
        for j in range(first[0]):
            new = mask | (1 << j)
            if new != mask:
                scores.append((c1[new] - c1[mask]) * best[left-1] + wins(new))
        return max(scores)

    return Fraction(wins(0), first[0] * second[0])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--rounds", type=int, default=500)
    parser.add_argument("--trace", action="store_true", help="显示第一局")
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds 必须为正")
    smart, blind, depths = Counter(), Counter(), Counter()
    bounds = Counter()
    for seed in range(args.seed, args.seed + args.rounds):
        pub, answer, tree, times = generate(seed)
        show = args.trace and seed == args.seed
        if show:
            print(pub)
            print("硬试")
        blind[play(pub, answer, sweep(pub), show)] += 1
        if show:
            print("动脑")
        smart[play(pub, answer, follow(tree), show)] += 1
        depths.update(times)
        a, b = map(shape, pub["stalls"])
        for budget in (6, 7, 8):
            bounds[budget] += max(best_sweep(a, b, budget), best_sweep(b, a, budget))
    print("验收", args.rounds, "局，全部可能世界", sum(depths.values()), sorted(depths.items()))
    for name, counts in (("硬试", blind), ("动脑", smart)):
        print(name, args.rounds - counts[None], "/", args.rounds, dict(counts))
    normal = (bounds[6] + bounds[7]) / (2 * args.rounds)
    print(f"未知语序最优逐摊硬试 7 句：平均 {float(normal):.2%}")
    for budget, total in bounds.items():
        print(f"已知语序最优逐摊硬试 {budget} 句：平均 {float(total / args.rounds):.2%}")


if __name__ == "__main__":
    main()
