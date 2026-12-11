"""Playwright acceptance for the private player URL and shared MCP history."""
import argparse
import json
import re
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright

import server
from verify_replay import QuietHandler, mcp, request


def play_request(url, body):
    data = json.dumps(body).encode()
    return urlopen(Request(url, data=data, headers={"Content-Type": "application/json"}), timeout=5)


def assert_status(code, call, *args):
    try:
        with call(*args):
            pass
    except HTTPError as exc:
        assert exc.code == code, exc
        return exc
    else:
        raise AssertionError(f"预期 HTTP {code}")


def check_generation_limit(base):
    entered = threading.Event()
    release = threading.Event()
    generate = server.gen.generate

    def stalled_generate(*args, **kwargs):
        entered.set()
        assert release.wait(5), "未释放出题测试请求"
        return generate(*args, **kwargs)

    def create_game():
        with play_request(base + "/play", {"theme": "ferry"}) as response:
            assert response.status == 201
            return json.load(response)["url"]

    with patch.object(server.gen, "generate", side_effect=stalled_generate) as mocked:
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(create_game)
            try:
                assert entered.wait(5), "开局请求没有进入生成器"
                with assert_status(503, play_request, base + "/play", {"theme": "ferry"}) as busy:
                    assert int(busy.headers["Retry-After"]) > 0
                assert "正在为另一局出题" in mcp(base, "new_game", theme="ferry", expect_error=True)
                assert json.loads(request(base, "/health"))["ok"]
            finally:
                release.set()
            assert first.result(timeout=5).startswith("/play/")
        assert mocked.call_count == 1

    # A failed generation must also give the slot back to the next request.
    with patch.object(server.gen, "generate", return_value=(None, None, None, None, None)):
        with assert_status(400, play_request, base + "/play", {"theme": "ferry"}) as failed:
            assert "再试一次" in json.load(failed)["error"]
    assert create_game().startswith("/play/")


def check_live_visibility(base, path, watch_path, gid, heard):
    player = json.loads(request(base, path + "/data"))
    spectator = json.loads(request(base, watch_path + "/data"))
    look = mcp(base, "look", game_id=gid, full=True)
    with closing(server.db()) as c:
        rd, _, _ = server.load(c, gid)
    statements = rd["utterances"]
    heard_texts = {statements[name][i - 1] for name, i in heard}
    assert not player["over"] and not spectator["over"]
    payloads = [json.dumps(view, ensure_ascii=False) for view in (player, spectator)]
    for payload in payloads:
        for secret in ('"answer"', '"gloss"', '"seed"', '"game_id"', gid):
            assert secret not in payload
    assert "player" not in spectator
    assert "listen 名字 句号" in look
    assert any("点灰格子听那一句" in line for line in player["player"]["rules"])
    assert all("listen 名字 句号" not in line for line in player["player"]["rules"])

    for name, lines in statements.items():
        visible = []
        private_meta = []
        public_meta = []
        tags = []
        for i, line in enumerate(lines, 1):
            opened = (name, i) in heard
            count = len(line.split())
            visible.append(line if opened else None)
            private_meta.append({"n_words": count})
            public_meta.append({"n_words": count} if opened else None)
            tags.append(f"第{i}句{count}词" + ("✓" if opened else ""))
            if opened:
                assert f"第{i}句「{line}」" in look
            elif line not in heard_texts:
                assert f"「{line}」" not in look
                assert all(json.dumps(line, ensure_ascii=False) not in payload for payload in payloads)
        header = next(row for row in look.splitlines() if row.startswith(f"  · {name}，"))
        if tags:
            assert "（" + "，".join(tags) + "）" in header
        assert player["round"]["utterances"][name] == spectator["round"]["utterances"][name] == visible
        assert player["utterance_meta"][name] == private_meta
        assert spectator["utterance_meta"][name] == public_meta
    return player["utterance_meta"]


def read_actions(gid):
    with closing(server.db()) as c:
        return [action.split(" ", 1) for (action,) in c.execute(
            "SELECT action FROM log WHERE game=? ORDER BY rowid", (gid,))]


def check_logs(base, gid, web_actions):
    assert len(web_actions) >= 6
    opening = mcp(base, "new_game", theme="starport", level="easy", alphabet="symbol")
    other = re.search(r"game_id: (\w+)", opening)[1]
    with closing(server.db()) as c:
        rd, _, _ = server.load(c, other)
    who = next(name for name, lines in rd["utterances"].items() if lines)
    for kind, raw in web_actions:
        args = json.loads(raw)
        assert args.pop("game_id") == gid
        assert "action" not in args and "confirm" not in args
        if "name" in args:
            args["name"] = who
        if "line" in args:
            args["line"] = 1
        mcp(base, kind, game_id=other, **args)
    mcp_actions = read_actions(other)
    assert [(kind, json.loads(args).keys()) for kind, args in web_actions] == [
        (kind, json.loads(args).keys()) for kind, args in mcp_actions]


def check_play(browser, device, base, output):
    page = browser.new_page(**device, reduced_motion="reduce")
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(base + "/play")
    expect(page.get_by_role("heading", name="听话找人")).to_be_visible()
    page.get_by_label("主题").select_option("starport")
    page.get_by_label("难度").select_option("normal")
    page.get_by_label("词形").select_option("symbol")
    page.get_by_role("button", name="开始游戏").click()
    page.wait_for_url(re.compile(r"/play/[0-9a-f]{32}$"))
    path = page.url.removeprefix(base)
    gid = path.split("/")[-1]
    expect(page.locator("#mode")).to_have_text("游玩中")
    expect(page.get_by_text("这是你的对局钥匙", exact=False)).to_be_visible()
    expect(page.locator("#rules")).to_have_attribute("open", "")
    expect(page.locator("#rules-text")).to_contain_text("句子只有三种意思")
    page.get_by_text("规则卡", exact=True).click()
    expect(page.locator("#rules-text")).to_be_hidden()
    watch_path = page.get_by_role("link", name="观战链接").get_attribute("href")
    rid = watch_path.split("/")[-1]
    assert rid.startswith("r_") and gid not in watch_path

    with urlopen(base + path + "/data") as response:
        initial_payload = response.read().decode()
        assert response.headers["Referrer-Policy"] == "no-referrer"
    assert gid not in initial_payload and gid not in page.locator("body").inner_text()
    initial = json.loads(initial_payload)
    assert not {"answer", "gloss", "seed", "game_id"}.intersection(initial)
    assert all(line is None for lines in initial["round"]["utterances"].values() for line in lines)
    word_counts = check_live_visibility(base, path, watch_path, gid, set())
    assert word_counts == initial["utterance_meta"]
    clue = initial["round"]["clue"].split()
    assert all(word in server.gen.SYMBOLS for word in clue)
    limit = initial["time_limit"]
    assert limit == sum(map(len, initial["round"]["utterances"].values())) - 1
    for suffix in ("", "/data"):
        assert_status(404, urlopen, base + "/play/" + rid + suffix)
    assert_status(404, play_request, base + "/play/" + rid + "/action", {"action": "note", "word": "◆", "guess": "我"})
    assert not read_actions(gid)

    for name, lines in word_counts.items():
        for i, metadata in enumerate(lines, 1):
            expect(page.locator("#unheard-lines").get_by_role(
                "button", name=f"{name} · 第 {i} 句 · {metadata['n_words']} 词", exact=True)).to_be_visible()
    unread = page.locator(".unheard-line").first
    first_name = unread.get_attribute("data-name")
    first_number = int(unread.get_attribute("data-line"))
    unread.click()
    expect(page.locator("#history .message")).to_have_count(1)
    expect(page.locator("#clock-count")).to_have_text(f"剩 {limit - 1} 句")
    assert check_live_visibility(base, path, watch_path, gid, {(first_name, first_number)}) == word_counts
    person = page.locator(".person").filter(has=page.get_by_role("heading", name=first_name, exact=True))
    listen = person.locator('[data-action="listen"]')
    listen.click()
    expect(page.locator("#history .message")).to_have_count(2)
    expect(page.locator("#rules-text")).to_be_hidden()

    # Use both the vocabulary and a heard word to open the same note editor.
    page.locator("#meanings").get_by_role("button", name="我", exact=True).click()
    expect(page.get_by_role("dialog")).to_be_visible()
    page.get_by_role("button", name="关闭").click()
    token = page.locator("#history .token:not(.person-name)").first
    word = token.get_attribute("data-word")
    for guess in ("邻居", "室友"):
        token.click()
        page.get_by_label("你的猜测").fill(guess)
        page.get_by_role("button", name="保存", exact=True).click()
        expect(page.get_by_role("dialog")).to_be_hidden()
        assert page.locator(".token").evaluate_all(
            "(nodes, word) => nodes.filter(node => node.dataset.word === word).every(node => node.classList.contains('noted'))",
            word)
    if output:
        page.screenshot(path=output / "human-play.png", full_page=True, scale="css", animations="disabled")
    token.click()
    expect(page.get_by_label("你的猜测")).to_have_value("室友")
    page.get_by_role("button", name="清空").click()
    expect(page.get_by_role("dialog")).to_be_hidden()
    expect(page.locator(".token.noted")).to_have_count(0)

    for i in range(3, limit + 1):
        listen.click()
        expect(page.locator("#clock-count")).to_have_text(f"剩 {limit - i} 句")
    expect(listen).to_be_disabled()
    for button in page.locator('[data-action="listen"]').all():
        expect(button).to_be_disabled()
    assert page.evaluate("document.documentElement.scrollWidth") == 390
    assert listen.bounding_box()["height"] >= 44

    give = person.locator('[data-action="give"]')
    expect(give).to_be_enabled()
    assert_status(409, play_request, base + path + "/action", {"action": "give", "name": first_name, "confirm": True})
    give.click()
    expect(give).to_have_text("确定交给")
    assert_status(409, play_request, base + path + "/action", {"action": "give", "name": first_name, "confirm": False})
    expect(page.locator("#mode")).to_have_text("游玩中")
    give.click()
    expect(page.locator("#mode")).to_have_text("回放")
    expect(page.locator("#god")).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#translation")).to_be_visible()
    expect(page.locator("#scene")).to_be_visible()
    expect(page.locator(".player-actions")).to_have_count(0)
    expect(page.locator("#position")).to_be_enabled()
    public_end = json.loads(request(base, watch_path + "/data"))
    assert public_end["over"] and public_end["answer"]
    assert public_end["utterance_meta"] == word_counts
    assert all(line for lines in public_end["round"]["utterances"].values() for line in lines)

    actions = read_actions(gid)
    assert json.loads(actions[0][1])["line"] == first_number
    assert [json.loads(raw).get("guess") for kind, raw in actions if kind == "note"] == ["邻居", "室友", None]
    assert [kind for kind, _ in actions][-2:] == ["give", "give"]
    check_logs(base, gid, actions)

    page.goto(base + watch_path)
    expect(page.locator("#mode")).to_have_text("回放")
    expect(page.locator("#scene")).to_be_hidden()
    page.clock.install()
    page.locator("#play").click()
    page.clock.run_for(4 * 1200)
    expect(page.locator("#history .note-marker").first).to_be_visible()
    page.clock.run_for(1200)
    expect(page.locator(".note-marker")).to_have_count(0)
    page.clock.run_for((len(actions) - 5) * 1200 + 2000)
    expect(page.locator("#scene")).to_be_visible()
    assert not errors, errors
    page.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium-executable")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp, sync_playwright() as playwright:
        server.DB_PATH = Path(temp) / "games.sqlite3"
        server.db().close()
        with server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler) as httpd:
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{httpd.server_port}"
                check_generation_limit(base)
                browser = (playwright.chromium.launch(executable_path=args.chromium_executable)
                           if args.chromium_executable else playwright.webkit.launch())
                device = {key: value for key, value in playwright.devices["iPhone 13"].items()
                          if key != "default_browser_type"}
                check_play(browser, device, base, args.output)
                print("通过开局并发限制、三类数据可见范围、游玩、日志和回放验收。")
                browser.close()
            finally:
                httpd.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
