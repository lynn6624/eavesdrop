"""v2 offline trial. One process per participant. No key or hints on stdout."""

import argparse
import json
from pathlib import Path

if __package__:
    from .generate import generate
    from .model import vocabulary, words
else:  # Standalone offline scripts
    from generate import generate
    from model import vocabulary, words

RULES = """《涨潮以前》　船工托你收齐清单上的四样货，两摊任选，顺序不限。
每摊的货架沿箭头绕成一圈。摊主沿箭头逐件唱货名，唱一圈，每件一次。
你听到的是打乱次序的几段，段内连续；单独一词也是一段。所有词都在，
各段怎么接、从哪里开唱都未知。每摊的歌只唱本摊所有的货。
全岛一物一名，同一个词永远指同一种货；同一种货在两摊也同名。
编号只方便输入，跟位置无关。每次向一摊说「给我」和该摊一个货名，
语序自选，全岛正确语序相同。说反只复述，说对一定递来你说的货。
不缺货，错拿多拿无罚。清单上每样拿到一次就够，哪摊拿都算。
开口一次涨一格，复述和重复也算。最后一格先收货再结算。齐了自动交货。
每局从符合题面的词义表中等概率抽一张，两种语序独立等可能。
可随时记笔记、查看、退出，没有倒计时。"""
HELP = ("输入 摊号 词号 词号，0 是「给我」，例如 1 0 3 或 1 3 0（须选该摊的词）。"
        " look 查看，rules 规则，quit 退出。")
SURVEY = "两局里哪些选择让你觉得有意思，哪些让你觉得费力或重复？feedback 加一句话，或 done 跳过。"


class Game:
    def __init__(self, number, seed=None):
        self.pub, self.key, _ = generate(seed)
        self.number = number
        self.names = [self.pub["verb"]] + words(self.pub)
        self.history = []
        self.bag = []
        self.status = "playing"

    def progress(self):
        return dict(round=self.number, history=self.history, bag=self.bag, status=self.status)

    @classmethod
    def restore(cls, pub, progress):
        """Rehydrate an existing board without generating one or reading its key."""
        game = cls.__new__(cls)
        game.pub = pub
        game.names = [pub["verb"]] + words(pub)
        game.number = progress["round"]
        game.history = progress["history"]
        game.bag = progress["bag"]
        game.status = progress["status"]
        return game

    def say(self, line):
        fields = line.split()
        if self.status != "playing" or len(fields) != 3 or fields[0] not in ("1", "2"):
            raise ValueError("指令格式或时机有误。")
        s = int(fields[0])
        allowed = vocabulary(self.pub["stalls"][s-1])
        ids = {str(i): i for i, name in enumerate(self.names) if name in allowed or i == 0}
        pair = [ids.get(w) for w in fields[1:]]
        if None in pair or pair.count(0) != 1:
            raise ValueError("请选择该摊一个货名和「给我」。")
        pos, row = self.key
        item = row[pair[1-pos]-1] if pair[pos] == 0 else None
        if item is not None:
            self.bag.append(item)
        self.history.append(dict(stall=s, pair=pair, item=item))
        if set(self.pub["want"]) <= set(self.bag):
            self.status = "won"
        elif len(self.history) >= self.pub["limit"]:
            self.status = "lost"

    def view(self):
        return dict(**self.pub, **self.progress(), words=self.names, tide=len(self.history))


def render(state):
    names = state["words"]
    lines = [f"第 {state['round']}/2 局　潮位 {state['tide']}/{state['limit']}　"
             f"给我 0·{names[0]}　袋里 {'、'.join(state['bag']) or '空'}",
             "清单　" + "　".join(("✓" if x in state["bag"] else "□") + x
                                 for x in state["want"])]
    for i, stall in enumerate(state["stalls"], 1):
        lines.append(f"【{i}】{stall['name']}　" + " → ".join(stall["items"]) + " →（首尾相接）")
        parts = [" ".join(f"{names.index(w)}·{w}" for w in p) for p in stall["parts"]]
        lines.append("歌段　" + "　".join(f"〔{part}〕" for part in parts))
    for move in state["history"]:
        a, b = move["pair"]
        response = "递来" + move["item"] if move["item"] else "复述原话，手没动"
        lines.append(f"摊 {move['stall']}　{a}·{names[a]} {b}·{names[b]}　→ {response}")
    if state["status"] != "playing":
        lines.append("渡船赶在涨潮前离岸。" if state["status"] == "won" else "潮水漫过栈桥，仍缺货。")
    return "\n".join(lines)


def run(machine=False, log=None):
    info = RULES + "\n" + HELP
    if machine:
        info += ("\nitems 沿列表向右，首尾相接。parts 每个子列表是一段。words 从 0 编号，"
                 "stalls 从 1 编号。item 为 null 表示复述。每次输入一行纯文本命令。")
    if log:
        info += "\n主持人本地记录公开题面、动作和自愿反馈。请勿提供个人信息。"

    def save(event):
        if log:
            print(json.dumps(event, ensure_ascii=False), file=log, flush=True)

    for number in (1, 2):
        game = Game(number)
        save(dict(round=number, public=game.pub))
        message = info
        while True:
            active = game.status == "playing"
            prompt = "请开口。" if active else "next 开始第二局，quit 退出。" if number == 1 else SURVEY
            view = game.view()
            if machine:
                print(json.dumps(dict(view, message=message, prompt=prompt),
                                 ensure_ascii=False), flush=True)
            else:
                print(message, render(view), prompt, sep="\n", flush=True)
            try:
                line = input().strip()
            except (EOFError, KeyboardInterrupt):
                return
            message = ""
            if line == "quit":
                return
            if line in ("rules", "look"):
                message = info if line == "rules" else HELP
            elif active:
                try:
                    game.say(line)
                except ValueError as exc:
                    message = f"{exc}未开口。{HELP}"
                else:
                    save(dict(round=number, tick=len(game.history), status=game.status,
                              **game.history[-1]))
            elif number == 1 and line == "next":
                break
            elif number == 2 and (line == "done" or line.startswith("feedback ")):
                save(dict(feedback=line.partition(" ")[2]))
                return
            else:
                message = "本局已结束。"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--log", type=Path)
    args = parser.parse_args()
    if args.log:
        with args.log.open("x", encoding="utf-8") as stream:
            run(args.json, stream)
    else:
        run(args.json)
