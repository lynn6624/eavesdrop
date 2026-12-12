"""开局元数据猜收信人：不听任何一句，只看开局就看得到的东西，能猜中几成？

开局可见的每人特征：随身物看不看得见、有几句长句（「我有…」那种长度）、几句短句、是不是中文提示里的人。
做法：把局按编号分 5 折，用其余 4 折统计「这种特征的人当收信人的频率」（加一平滑），
在留出的那折里挑频率最高的人猜，并列就平均。随机基线是 1/在场人数。
这个猜法很弱（不会别的统计手段），所以它猜得中多少只是捷径的下限。

  python3 -m listen.audit.metaguess --level expert --n 300
"""
import argparse
import sys
import time
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gen  # noqa: E402

THEMES = ("ferry", "starport", "nightmarket")
ALPHA = ("hanzi", "symbol", "emoji")


def features(pub):
    k = len(pub["inventory"]["axes"])
    hint_people = {x for h in pub.get("hints", []) for x in (h["a"], h["b"])}
    out = {}
    for c in pub["cast"]:
        n = c["name"]
        lines = pub["utterances"].get(n, [])
        n_long = sum(len(l.split()) == 2 + k for l in lines)
        out[n] = (bool(c.get("item")), min(n_long, 2), min(len(lines) - n_long, 3), n in hint_people)
    return out


def one(job):
    level, i, base, extra = job
    t = time.perf_counter()
    pub, ans, *_ = gen.generate(THEMES[i % 3], base + i * 10007, ALPHA[(i // 3) % 3], tries=3000,
                                **(gen.level_params(level) | extra))
    return features(pub), ans["target"], time.perf_counter() - t, pub["time_limit"]


def score(rows, folds=5):
    hit = 0.0
    for f in range(folds):
        train = [r for i, r in enumerate(rows) if i % folds != f]
        tgt, seen = Counter(), Counter()
        for feats, t in train:
            for n, key in feats.items():
                seen[key] += 1
                tgt[key] += n == t
        for i, (feats, t) in enumerate(rows):
            if i % folds != f:
                continue
            p = {n: (tgt[key] + 1) / (seen[key] + 6) for n, key in feats.items()}
            best = max(p.values())
            top = [n for n, v in p.items() if v == best]
            hit += (t in top) / len(top)
    return hit / len(rows)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--level", default="expert")
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--base", type=int, default=880000)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--quiet", type=int, help="覆盖这一档的 quiet（至少几个人没有长句）")
    a = ap.parse_args(argv)
    with Pool(a.workers) as p:
        extra = {} if a.quiet is None else {"quiet": a.quiet}
        got = p.map(one, [(a.level, i, a.base, extra) for i in range(a.n)], chunksize=1)
    rows = [(f, t) for f, t, _, _ in got]
    secs = sorted(x[2] for x in got)
    budget = sum(x[3] for x in got) / len(got)
    people = len(rows[0][0])
    nolong = sum(sum(1 for key in f.values() if key[1] == 0) for f, _ in rows) / len(rows)
    tnolong = sum(f[t][1] == 0 for f, t in rows)
    print(f"{a.level}: {a.n} 局，随机 {100 / people:.1f}%，元数据猜中 {100 * score(rows):.1f}%；"
          f"收信人没长句 {tnolong}/{a.n}，没长句的人平均 {nolong:.2f} 个；"
          f"出题秒 中位 {secs[len(secs) // 2]:.2f} p90 {secs[int(len(secs) * .9)]:.2f}，平均可听 {budget:.2f} 句")


if __name__ == "__main__":
    main()
