"""Playwright acceptance checks and screenshots. Requires the Playwright Python package."""
import argparse
import json
import re
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright

import engine
import server


class QuietHandler(server.Handler):
    def log_message(self, *_):
        pass


def request(base, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    with urlopen(Request(base + path, data=data), timeout=5) as response:
        return response.read().decode()


def mcp(base, tool, *, expect_error=False, **args):
    rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
           "params": {"name": tool, "arguments": args}}
    result = json.loads(request(base, "/mcp", rpc))["result"]
    assert result["isError"] is expect_error, result
    return result["content"][0]["text"]


def open_game(base, theme, trick):
    server.FORCE_TRICK = trick
    opening = mcp(base, "new_game", theme=theme, level="hard")
    gid = re.search(r"game_id: (\w+)", opening)[1]
    rid = re.search(r"观战：/replay/(r_[0-9a-f]{32})", opening)[1]
    with closing(server.db()) as c:
        rd, answer, _ = server.load(c, gid)
    return gid, rid, rd, answer


def play_game(base, gid, rd, answer, mode):
    def act(tool, **args):
        return mcp(base, tool, game_id=gid, **args)

    # Listen to a notable line and another speaker before writing any notes.
    person = answer.get("liar") or answer.get("muddle") or next(
        name for name, lines in rd["utterances"].items() if lines)
    notable = next((i for i, gloss in enumerate(answer["gloss"][person])
                    if gloss["zh"].startswith(("（说错的）", "（假话）我 有"))), 0)
    act("listen", name=person, line=notable + 1)
    names = {rd["sender"], *(p["name"] for p in rd["cast"])}
    other, index = next((name, i) for name, lines in rd["utterances"].items() if name != person
                        for i, line in enumerate(lines) if names.intersection(line.split()))
    act("listen", name=other, line=index + 1)
    lexicon = answer["lexicon"]
    clue = rd["clue"].split()
    if mode == "right":
        word = next(word for word in clue if lexicon[word].startswith("r:"))
        meaning = lexicon[word][2:]
        first_guess = next(rel for rel in rd["inventory"]["relations"] if rel != meaning)
        notes = [(word, first_guess), (word, meaning)]
    elif mode == "wrong":
        heard = rd["utterances"][person][notable].split()
        word = next(word for word in heard if lexicon.get(word, "")[:1].isdigit())
        axis, meaning = lexicon[word].split(":", 1)
        guess = next(value for value in rd["inventory"]["axes"][int(axis)]["values"] if value != meaning)
        notes = [(word, guess)]
    else:
        word = next(word for word in clue if lexicon[word][:1].isdigit())
        heard = rd["utterances"][other][index].split()
        relation = next(word for word in heard if lexicon.get(word, "").startswith("r:"))
        notes = [(word, lexicon[word].split(":", 1)[1]), (relation, lexicon[relation][2:])]
    for word, guess in notes:
        act("note", word=word, guess=guess)
    act("look")
    act("notes")
    target = answer["target"]
    wrong = answer["decoys"][0]
    if mode == "changed-mind":
        act("give", name=wrong)
    pick = wrong if mode == "wrong" else target
    act("give", name=pick)
    act("give", name=pick)
    with closing(server.db()) as conn:
        actions = conn.execute("SELECT action FROM log WHERE game=? ORDER BY rowid", (gid,)).fetchall()
    logged = [json.loads(action.removeprefix("note ")) for (action,) in actions if action.startswith("note ")]
    assert [(entry["word"], entry["guess"]) for entry in logged] == notes
    return (person, other), notes


def check_layout(page):
    assert page.evaluate("document.documentElement.scrollWidth") == 390
    assert page.locator(".words .token").evaluate_all("""tokens => tokens.every(token => {
        const range = document.createRange();
        range.selectNodeContents(token);
        const chunks = [...range.getClientRects()].filter(rect => rect.width > 0);
        const parent = token.closest(".words").getBoundingClientRect();
        const box = token.getBoundingClientRect();
        return new Set(chunks.map(rect => rect.top)).size === 1
            && box.left >= parent.left - 1 && box.right <= parent.right + 1;
    })""")


def check_word_wrapping(page):
    # Verify both six short words and an equally long row of four-character words
    # using the page's real renderer at the same phone width.
    make_row = "text => document.getElementById('clue').replaceChildren(words(text, new Map(), 'layout-test'))"
    row_count = "tokens => new Set(tokens.map(t => t.getBoundingClientRect().top)).size"
    for text, wraps in [
        ("喀奧 涅緹 帕耶 昙烏 切伊 威奧", False),
        ("喀奧涅緹 帕耶帕耶 昙烏切伊 威奧喀奧 薩伊涅緹 蘇忒帕伊", True),
    ]:
        page.evaluate(make_row, text)
        tokens = page.locator("#clue .token")
        expect(tokens).to_have_count(6)
        assert (tokens.evaluate_all(row_count) > 1) is wraps
        check_layout(page)
    page.evaluate("render()")


def capture_replay(page, path):
    page.screenshot(path=path, full_page=True, animations="disabled", scale="css",
                    style=".controls {position: static} body {padding-bottom: 0}")


def check_replay(browser, device, base, rid, mode, speakers, notes, output):
    dark = mode == "wrong"
    page = browser.new_page(**device, color_scheme="dark" if dark else "light",
                            reduced_motion="reduce")
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(f"{base}/replay/{rid}")
    expect(page.locator("#mode")).to_have_text("回放")
    expect(page.locator("#history .speech")).to_have_count(0)
    expect(page.locator("#translation")).to_be_hidden()
    expect(page.locator("#scene")).to_be_hidden()
    if mode == "right":
        expect(page.locator("#clue .token")).to_have_count(6)
        check_word_wrapping(page)
    check_layout(page)

    page.locator("#next").click()
    expect(page.locator("#history .speech.active")).to_have_count(1)
    expect(page.locator("#history .just-heard")).to_have_text("刚听到")
    expect(page.locator(".note-marker")).to_have_count(0)
    page.locator("#previous").click()
    expect(page.locator("#history .speech")).to_have_count(0)
    # Moving the actual range control must seek both forwards and backwards.
    page.locator("#position").press("End")
    ending = page.locator("#scene")
    expect(ending).to_contain_text("答错" if dark else "答对")
    page.locator("#position").press("Home")
    expect(ending).to_be_hidden()

    # Play uninterrupted from the start, then check the extra suspense time.
    page.clock.install()
    page.locator("#play").click()
    page.clock.run_for((2 + len(notes)) * 1200)
    history = page.locator("#history")
    expect(history.locator(".avatar")).to_have_text([name[0] for name in speakers])
    avatar_colors = history.locator(".avatar").evaluate_all("(nodes) => nodes.map(node => getComputedStyle(node).backgroundColor)")
    assert len(set(avatar_colors)) == 2
    expect(history.locator(".just-heard")).to_have_count(1)
    person_token = history.locator(".person-name").first
    expect(person_token).to_be_visible()
    expect(person_token).to_have_css("background-color", "rgba(0, 0, 0, 0)")
    expect(person_token).to_have_css("text-decoration-line", "underline")
    expect(page.locator(".note")).to_have_count(0)
    noted_word = notes[0][0]
    words_noted = {word for word, _ in notes}
    guesses = [guess for word, guess in notes if word == noted_word]
    container = history if mode == "wrong" else page
    marker = container.get_by_role("button", name=f"{noted_word} 的笔记", exact=True).first
    expect(marker).to_have_attribute("aria-expanded", "false")
    marker.click()
    note_text = f"先猜 {guesses[0]} → 后改 {guesses[1]}" if len(guesses) == 2 else f"猜 {guesses[0]}"
    expect(page.locator(".note")).to_have_text(note_text)
    expect(page.locator("#meanings .token")).to_have_count(len(words_noted))
    page.clock.run_for(1200)
    expect(ending).to_contain_text("它走向了")
    page.clock.run_for(2900)
    expect(ending).to_contain_text("它走向了")
    page.clock.run_for(350)
    if mode == "changed-mind":
        expect(ending).to_contain_text("改主意了！")
        capture_replay(page, output / "03-改主意-浅色.png")
        page.clock.run_for(3200)
    expect(ending).to_contain_text("答错" if dark else "答对")
    expect(page.locator("#play")).to_contain_text("重播")

    word = page.locator("#clue .token").first
    picked = word.get_attribute("data-word")
    token_colors = page.locator(".token").evaluate_all(
        "(tokens, word) => tokens.filter(t => t.dataset.word === word).map(t => getComputedStyle(t).backgroundColor)",
        picked)
    assert len(set(token_colors)) == 1
    word.click()
    expect(word).to_have_attribute("aria-pressed", "true")
    assert page.locator(".token").evaluate_all(
        "(tokens, word) => tokens.every(t => (t.dataset.word === word) === (t.getAttribute('aria-pressed') === 'true'))",
        picked)
    page.locator("#god").click()
    expect(page.locator("#translation")).to_contain_text("正确的人")
    if dark:
        expect(page.locator("#history .speech.lie").first).to_be_visible()
    if mode == "changed-mind":
        expect(page.locator("#history .speech.muddle")).to_have_count(1)
    check_layout(page)
    if mode != "changed-mind":
        capture_replay(page, output / ("02-答错-深色.png" if dark else "01-答对-浅色.png"))
    page.locator("#god").click()
    expect(page.locator("#translation")).to_be_hidden()
    expect(page.locator(".gloss")).to_have_count(0)
    assert not errors, errors
    result = json.loads(request(base, f"/replay/{rid}/data"))
    assert [step["kind"] for step in result["steps"]] == (
        ["listen", "listen"] + ["note"] * len(notes) + ["give"] * (3 if mode == "changed-mind" else 2))
    assert [(step["word"], step["guess"]) for step in result["steps"] if step["kind"] == "note"] == notes
    page.close()


def check_live(browser, device, base, output):
    gid, rid, rd, _ = open_game(base, "nightmarket", "none")
    path = f"/replay/{rid}"
    page = browser.new_page(**device, color_scheme="light", reduced_motion="reduce")
    polls = []
    page.on("request", lambda request: polls.append(time.monotonic()) if request.url.endswith("/data") else None)
    page.goto(base + path)
    expect(page.locator("#mode")).to_have_text("直播中")
    expect(page.locator("#god")).to_be_disabled()
    expect(page.locator("#position")).to_be_disabled()
    expect(page.locator("#history .speech")).to_have_count(0)
    limit = engine.time_limit(rd)
    for tool, args in [
        ("listen", {"name": rd["cast"][0]["name"]}),
        ("give", {"name": rd["cast"][0]["name"]}),
        ("note", {"word": "测试", "guess": "测试"}),
    ]:
        assert "观战 ID" in mcp(base, tool, game_id=rid, expect_error=True, **args)
    opening = json.loads(request(base, path + "/data"))
    assert not opening["steps"]
    assert opening["utterance_meta"] == {name: [None] * len(lines) for name, lines in rd["utterances"].items()}
    expect(page.locator("#clock-count")).to_have_text(f"剩 {limit} 句")
    first, latest = [name for name, lines in rd["utterances"].items() if lines][:2]
    messages = page.locator("#history .speech")
    active = page.locator("#history .speech.active")
    for count, speaker in enumerate((first, latest), 1):
        mcp(base, "listen", game_id=gid, name=speaker)
        expect(messages).to_have_count(count, timeout=6500)
        expect(page.locator("#clock-count")).to_have_text(f"剩 {limit - count} 句")
        expect(active).to_have_count(1)
        expect(messages.last).to_have_class("speech active")
        expect(messages.last).to_have_css("outline-color", "rgb(243, 225, 175)")
        expect(messages.last).to_have_css("outline-style", "solid")
        expect(messages.last).to_have_css("outline-width", "2px")
        expect(page.locator("#history .just-heard")).to_have_count(1)
    expect(messages.first).to_have_css("outline-style", "none")
    word = page.locator("#clue .token").first
    word.click()
    expect(page.locator("#history .just-heard")).to_be_visible()
    mcp(base, "note", game_id=gid, word=rd["clue"].split()[0], guess="我")
    expect(page.locator("#clue .note-marker")).to_have_count(1, timeout=6500)
    expect(page.locator("#history .just-heard")).to_be_visible()
    assert len(polls) >= 2 and 2.5 <= polls[1] - polls[0] <= 4.5, polls
    wire = request(base, path + "/data")
    assert gid not in wire
    snapshot = json.loads(wire)
    assert snapshot["replay_id"] == rid
    assert not snapshot["over"] and "answer" not in snapshot
    assert "gloss" not in json.dumps(snapshot)
    for name, lines in rd["utterances"].items():
        visible = [line if name in (first, latest) and i == 0 else None for i, line in enumerate(lines)]
        assert snapshot["round"]["utterances"][name] == visible
        assert snapshot["utterance_meta"][name] == [
            None if line is None else {"n_words": len(line.split())} for line in visible]
    expect(page.locator(".person").filter(has=page.get_by_role("heading", name=latest, exact=True))
           .locator(".heard-count")).to_have_text(f"已听 1 / {len(rd['utterances'][latest])} 句")
    word.click()
    expect(messages.last).to_have_css("outline-width", "2px")
    capture_replay(page, output / "04-直播-浅色.png")
    for _ in range(limit - 1):
        reply = mcp(base, "listen", game_id=gid, name=latest)
    assert "这一下没有听" in reply                 # 第一次超额只提醒
    reply = mcp(base, "listen", game_id=gid, name=latest)
    assert "该交给的人是" in reply
    expect(page.locator("#mode")).to_have_text("回放", timeout=6000)
    expect(page.locator("#god")).to_be_enabled()
    expect(page.locator("#scene")).to_contain_text("散市了", timeout=20000)
    expect(page.locator("#clock-count")).to_have_text("剩 0 句")
    expect(page.locator("#position")).to_be_enabled()
    result = json.loads(request(base, path + "/data"))
    assert result["over"]
    assert result["utterance_meta"] == {name: [{"n_words": len(line.split())} for line in lines]
                                        for name, lines in rd["utterances"].items()}
    page.close()
    for invalid in (gid, "r_" + "0" * 32):
        for suffix in ("", "/data"):
            try:
                request(base, f"/replay/{invalid}" + suffix)
            except HTTPError as error:
                assert error.code == 404
                assert error.read().decode() == "找不到这局游戏。"
            else:
                raise AssertionError("预期回放路由返回 404")
    assert json.loads(request(base, "/health"))["ok"] is True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--chromium-executable")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp, sync_playwright() as playwright:
        server.DB_PATH = Path(temp) / "games.sqlite3"
        server.db().close()
        with server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler) as httpd:
            base = f"http://127.0.0.1:{httpd.server_port}"
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                if args.chromium_executable:
                    browser = playwright.chromium.launch(executable_path=args.chromium_executable)
                else:
                    browser = playwright.webkit.launch()
                device = dict(playwright.devices["iPhone 13"])
                del device["default_browser_type"]
                for theme, trick, mode in [
                    ("starport", "none", "right"),
                    ("ferry", "liar", "wrong"),
                    ("nightmarket", "muddle", "changed-mind"),
                ]:
                    gid, rid, rd, answer = open_game(base, theme, trick)
                    speakers, notes = play_game(base, gid, rd, answer, mode)
                    check_replay(browser, device, base, rid, mode, speakers, notes, args.output)
                    print(f"通过 {mode} · {rid}", flush=True)
                check_live(browser, device, base, args.output)
                print("通过观战权限隔离、直播轮询、超时和自动切换", flush=True)
                browser.close()
            finally:
                httpd.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
