// Optional development test. Requires Playwright and Chromium, never served to the page.
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const {chromium} = require("playwright");

async function exercise(browser, width, height, skip) {
  // Fixed cases on a private test server. Production has no seed parameter.
  const host = spawn("python3", ["-u", "-c", `
import web
from blind import Game
web.Game = lambda number: Game(number, seed=19+number)
with web.server(0) as host:
    print("http://127.0.0.1:%s" % host.server_port)
    host.serve_forever()
`], {cwd:__dirname, stdio:["ignore","pipe","inherit"]});
  const mobile = width < 800;
  const page = await browser.newPage({viewport:{width,height}, isMobile:mobile, hasTouch:mobile});
  page.setDefaultTimeout(5000);
  const errors = [], posts = [];
  const mode = name => press('[data-mode="' + name + '"]');
  const symbols = () => page.locator(".card .symbol, #verb .symbol")
    .evaluateAll(nodes => nodes.map(el => el.getAttribute("aria-label")));
  const compare = async () => {
    if (width > 720) return;
    await press("#compare");
    await page.waitForFunction(() => {
      const groups = document.querySelectorAll(".songs");
      return groups[0].getBoundingClientRect().top >=
        document.querySelector(".supplies").getBoundingClientRect().bottom - 1 &&
        groups[1].getBoundingClientRect().bottom <= document.querySelector("#dock").getBoundingClientRect().top + 1;
    });
  };
  const tap = locator => mobile ? locator.tap() : locator.click();
  const press = selector => tap(page.locator(selector));
  const label = selector => page.locator(selector).textContent();
  const card = word => page.locator(".card").filter({hasText:word}).first();
  const send = async tick => {
    await press("#send");
    await page.waitForFunction(n => document.querySelector("#level").textContent.startsWith(n+" /"), tick);
  };
  const layout = async () => {
    const issues = await page.evaluate(() => {
      const bad = [];
      if (document.body.scrollWidth > innerWidth) bad.push("horizontal scroll");
      for (const el of document.querySelectorAll(".part, .card, .goods, #verb, .slot, #send, #swap, #modes button, #compare")) {
        if (!el.offsetWidth) continue;
        if (el.scrollWidth > el.clientWidth + 1) bad.push(el.textContent);
        if (el.matches("button") && Math.min(el.offsetHeight, el.offsetWidth) < 44)
          bad.push("small touch target: " + el.textContent);
      }
      return bad;
    });
    assert.deepEqual(issues, []);
  };
  try {
    const [line] = await once(host.stdout, "data", {signal:AbortSignal.timeout(5000)});
    const origin = line.toString().trim();
    page.on("pageerror", e => errors.push(String(e)));
    page.on("request", req => {
      if (req.method() === "POST") posts.push(req.postDataJSON());
      if (new URL(req.url()).origin !== origin) errors.push("external request");
    });
    await page.goto(origin);
    await page.waitForSelector(".card");
    await layout();
    assert(!/\d/.test(await label("#market")));
    assert.equal(await page.locator('[data-mode="symbol"]').getAttribute("aria-pressed"), "true");
    assert.equal(new Set(await symbols()).size, 7);
    if (skip) {
      await press("#skip");
    } else {
      await press(".card.coach");
      await press("#verb");
      await send(1);
      assert.equal(await page.locator(".known").count(), 0);
      await press("#swap");
      await send(2);
      assert.deepEqual(await page.locator(".known small").allTextContents(), ["贝壳","贝壳"]);
      await compare();
      await press("#verb");
      assert.equal(await page.locator(".stall:first-child .known").isDisabled(), true);
      assert.equal(await page.locator(".stall:last-child .known.coach").count(), 1);
      await press(".known.coach");
      await page.reload();
      await page.waitForSelector("#send.coach");
      await send(3);
      assert.deepEqual(posts[2], {round:0, tide:2, stall:"小舟", pair:["塔塔","米拉"]});
      assert.equal(await page.locator(".known").count(), 2);
      assert.match(await label("#speech"), /小舟递来贝壳/);
      await press("#verb");
      await press(".card.coach");
      await send(4);
      await press("#next");
    }
    await page.waitForSelector("#round:text-is('第 1 / 2 局')");
    assert.equal(await page.locator(".known").count(), 0);
    await layout();
    assert(!/\d/.test(await label("#market")));
    for (const selector of ["#help","#bag","#log"]) {
      await press(selector);
      await press("#close");
    }
    assert.equal(await label("#level"), "0 / 7");
    const initial = await symbols();
    assert.equal(new Set(initial).size, 12);
    await compare();
    const before = posts.length;
    await mode("hanzi");
    await compare();
    await layout();
    await press("#verb");
    await tap(card("阿伊切汝"));
    await mode("emoji");
    const draft = await label(".sentence");
    const emojis = await page.locator(".card .emoji, #verb .emoji").allTextContents();
    assert.equal(new Set(emojis).size, 12);
    await layout();
    await compare();
    await page.reload();
    await page.waitForSelector(".slot .emoji");
    assert.equal(await label(".sentence"), draft);
    assert.equal(await label("#level"), "0 / 7");
    assert.equal(posts.length, before);
    await send(1);
    assert.deepEqual(posts.at(-1), {round:1, tide:0, stall:"小明", pair:["喀缇","阿伊切汝"]});
    assert.equal(await page.locator("#speech use").getAttribute("href"), "/tide/goods.svg#铜铃");
    for (const variant of ["emoji","symbol","hanzi"]) {
      await mode(variant);
      if (variant === "symbol") assert.deepEqual(await symbols(), initial);
      const confirmed = page.locator(".known ." + variant);
      const forms = await confirmed.evaluateAll(nodes => nodes.map(n => n.outerHTML));
      assert.equal(forms.length, 2);
      assert.equal(forms[0], forms[1]);
      assert.deepEqual(await page.locator(".known small").allTextContents(), ["铜铃","铜铃"]);
      await press("#log");
      assert.equal(await page.locator(".entry ." + variant).count(), 2);
      assert.equal(await page.locator(".entry ." + variant).last().evaluate(n => n.outerHTML), forms[0]);
      await press("#close");
      assert.equal(await label("#level"), "1 / 7");
      await layout();
      await compare();
    }
    await page.reload();
    await page.waitForSelector(".known .hanzi");
    assert.equal(await label("#count"), "1");
    const moves = ["阿伊切汝","阿伊切汝","切奥","弥恩切弥","戈弥帕奥","戈恩洛汝"];
    for (const [i, word] of moves.entries()) {
      await press("#verb");
      await tap(card(word));
      await layout();
      await send(i+2);
    }
    assert.match(await label("#outcome"), /离岸/);
    assert.equal(await page.locator(".collected").count(), 4);
    await press("#next");
    await page.waitForSelector("#round:text-is('第 2 / 2 局')");
    assert.equal(await label("#count"), "0");
    assert.equal(await page.locator(".known, .collected").count(), 0);
    assert.equal(await label("#level"), "0 / 7");
    await press("#verb");
    await tap(card("威伊"));
    for (let i=1; i<=7; i++) {
      await send(i);
      assert.match(await label("#speech"), /复述原话/);
      assert.equal(await page.locator("#speech use").count(), 0);
    }
    assert.match(await label("#outcome"), /仍缺货/);
    assert.match(await label("#usage"), /第 1 局.*抽象符号.*汉字.*Emoji.*\n第 2 局.*汉字/);
    assert.equal(await page.locator("#send").isVisible(), false);
    assert.equal(await page.locator("#next").isVisible(), false);
    assert.deepEqual(errors, []);
    console.log(width, height, "OK");
  } finally {
    host.kill();
    await page.close();
  }
}

(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM});
  try {
    for (const [w,h,skip] of [[320,640,false],[390,844,false],[768,1024,true],[1280,800,false]])
      await exercise(browser, w, h, skip);
  } finally {
    await browser.close();
  }
})().catch(err => {console.error(err); process.exitCode=1;});
