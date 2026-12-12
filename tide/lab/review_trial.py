"""主持人本地查看一位玩家的两局记录。无须读取谜底。"""

import json
from pathlib import Path
import sys


def report(rows):
    for row in rows:
        if row["event"] == "start":
            stalls = row["public"]["stalls"]
            turns = {1: [], 2: []}
            yield f"第 {row['round']} 局"
        elif row["event"] == "say":
            turns[row["stall"]].append(row)
        elif row["event"] == "end" and row["feedback"]:
            yield "玩家反馈　" + row["feedback"]
        if row["event"] == "say" and row["status"] != "playing":
            yield "过关" if row["status"] == "won" else "潮满"
            for i in sorted(turns, key=lambda k: turns[k][0]["tick"] if turns[k] else 99):
                want = set(stalls[i-1]["want"])
                moves = turns[i]
                if not moves:
                    yield f"摊 {i}　未开口"
                    continue
                received = False
                hits = later = 0
                times = []
                for move in moves:
                    item = move["item"]
                    if received:
                        later += 1
                        hits += int(item in want)
                        times.append(str(move["elapsed_ms"]))
                    if item:
                        received = True
                        want.discard(item)
                ticks = "、".join(str(m["tick"]) for m in moves)
                detail = f"首件后新增目标 {hits}/{later} 句" if later else "无首件后操作"
                yield (f"摊 {i}　第 {ticks} 句　{detail}　"
                       f"对应耗时(ms) {', '.join(times) or '—'}　还缺 {len(want)} 件")
        elif row["event"] == "exit" and row["status"] == "playing":
            yield "中途退出，本局未完成"


if __name__ == "__main__":
    for name in sys.argv[1:]:
        print(name)
        with Path(name).open(encoding="utf-8") as file:
            print(*report(map(json.loads, file)), sep="\n")
