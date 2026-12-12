"""《涨潮以前》入门盲测。两局共用一个进程，真人与 Agent 使用相同的行命令。"""

import argparse
import json
from pathlib import Path
import secrets
import time

from bench import generate, respond


RULES = """涨潮以前 · 入门
船工等你凑齐四样货。两摊各要两样，不限顺序，齐了自动交货。
每摊有 6～8 种货。货物和词都不重复，一个货名只指一样东西。
摊主沿货架箭头把本摊货名唱一圈，不跳不倒走，两端相接。
歌一律从 1 往后听。第一词能指货架任意一件，两摊起点独立。
每句用「给我」和本摊一个货名。全岛语序相同，先后未知。
语序反了，摊主只复述。说对就递来所说的货，哪怕清单上没有。
货不会用完，重复索取结果不变，多拿无罚。每次开口涨一格，
包括复述和重复。第七句先收货再结算。看两摊、回顾、记笔记免费。
连玩两局，每局重新抽语序、词和起点。你可以随时退出。"""

HELP = ("输入 摊号 词 词，词可用原文或编号，0 是「给我」。"
        "两种顺序如 1 0 3 或 1 3 0。\n"
        "look 重看两摊和记录，rules 规则，quit 退出。")
SURVEY = ("回想两局，在每一摊你分别做了哪些决定？哪些时候有新发现，"
          "哪些时候只是在照做？请用一句话描述体验，无需给出推理过程。")


class Round:
    def __init__(self, number):
        self.pub, self._answer, _, _ = generate(secrets.randbits(128))
        self.number = number
        self.history = []
        self.bag = []
        self.status = "playing"

    def say(self, line):
        parts = line.split()
        if len(parts) != 3 or parts[0] not in ("1", "2"):
            raise ValueError("请按「摊号 词 词」输入，摊号为 1 或 2。")
        if self.status != "playing":
            raise ValueError("本局已结束。")
        i = int(parts[0]) - 1
        verb = self.pub["verb"]
        song = self.pub["stalls"][i]["song"]
        menu = {str(k): w for k, w in enumerate([verb] + song)}
        a, b = (menu.get(w, w) for w in parts[1:])
        if not ((a == verb and b in song) or (b == verb and a in song)):
            raise ValueError("请选择「给我」和本摊一个货名。没有开口。")

        item = respond(self.pub, self._answer, (i, a, b))
        if item is not None:
            self.bag.append(item)
        event = dict(stall=i + 1, words=[a, b], item=item)
        self.history.append(event)
        if all(x in self.bag for s in self.pub["stalls"] for x in s["want"]):
            self.status = "won"
        elif len(self.history) == self.pub["limit"]:
            self.status = "lost"
        return event

    def view(self):
        return dict(round=self.number, status=self.status, tide=len(self.history),
                    bag=self.bag, history=self.history, **self.pub)


def board(view):
    lines = [f"第 {view['round']}/2 局　潮位 {view['tide']}/{view['limit']}"
             f"　给我  0·{view['verb']}　袋里 {'、'.join(view['bag']) or '空'}"]
    for i, s in enumerate(view["stalls"], 1):
        arrow = " → " if s["step"] == 1 else " ← "
        wants = "  ".join(("✓" if x in view["bag"] else "□") + x for x in s["want"])
        lines += [f"【{i}】{s['name']}　{wants}", "货架  " + arrow.join(s["items"]),
                  "歌谣  " + "  ".join(f"{n}·{w}" for n, w in enumerate(s["song"], 1))]
    for tick, event in enumerate(view["history"], 1):
        who = view["stalls"][event["stall"] - 1]["name"]
        reaction = "递来" + event["item"] if event["item"] else "照着复述，手没动"
        lines.append(f"  {tick}　{' '.join(event['words'])}　→ {who}{reaction}")
    if view["status"] == "won":
        lines.append("船工接过四样货，渡船赶在涨潮前离岸。")
    elif view["status"] == "lost":
        lines.append("海水漫过栈桥，船还缺货。")
    return "\n".join(lines)


def prompt(game):
    if game.status == "playing":
        return "请输入 摊号 词 词。"
    if game.number == 1:
        return "输入 next 开始第二局，或 quit 退出。"
    return SURVEY + " 输入 feedback 加回答，或 done 跳过。"


def run(machine, log):
    def record(kind, **data):
        if log:
            print(json.dumps(dict(event=kind, **data), ensure_ascii=False), file=log, flush=True)

    def start(number):
        game = Round(number)
        record("start", round=number, public=game.pub)
        return game

    game = start(1)
    message = RULES + "\n" + HELP
    if machine:
        message += ("\nstalls 从 1 编号，song 从 1 往后听。step 为 1 沿 items 向右，"
                    "-1 向左。history 里 item 为 null 表示复述。每行输入纯文本命令。")
    if log:
        message += "\n本次在本机记录公开题面、操作、用时和自愿反馈。请勿填写个人信息。"
    since = None
    while True:
        view = game.view()
        if machine:
            print(json.dumps(dict(view, message=message, prompt=prompt(game)),
                             ensure_ascii=False), flush=True)
        else:
            print("\n", board(view), message, prompt(game), sep="\n", flush=True)
        if since is None:
            since = time.monotonic()
        try:
            line = input().strip()
        except (EOFError, KeyboardInterrupt):
            line = "quit"
        message = ""
        if line == "quit":
            record("exit", round=game.number, status=game.status)
            return
        if line in ("rules", "look"):
            message = RULES + "\n" + HELP if line == "rules" else HELP
            continue
        if game.status != "playing":
            if game.number == 1 and line == "next":
                game = start(2)
                since = None
                message = HELP
            elif game.number == 2 and (line == "done" or line.startswith("feedback ")):
                record("end", feedback=line.partition(" ")[2])
                return
            else:
                message = "本局已结束。"
            continue
        try:
            event = game.say(line)
        except ValueError as exc:
            message = str(exc) + "\n" + HELP
            continue
        record("say", round=game.number, tick=len(game.history), status=game.status,
               elapsed_ms=round((time.monotonic() - since) * 1000), **event)
        since = None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="标准输出每行一个公开状态")
    parser.add_argument("--log", type=Path, help="新建本机 JSONL 文件记录本次盲测")
    args = parser.parse_args()
    if args.log is None:
        run(args.json, None)
    else:
        try:
            stream = args.log.open("x", encoding="utf-8")
        except OSError as exc:
            parser.error(str(exc))
        with stream:
            run(args.json, stream)


if __name__ == "__main__":
    main()
