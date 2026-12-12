// Run with CHROMIUM=/usr/bin/chromium node tide/test_online.cjs
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const {chromium} = require("playwright");
const path = require("node:path");

async function exercise(browser, base, width, height) {
  const page = await browser.newPage({viewport:{width,height}, isMobile:width<800, hasTouch:width<800});
  const errors = [];
  page.on("pageerror", e => errors.push(String(e)));
  page.setDefaultTimeout(6000);
  const press = selector => width < 800 ? page.tap(selector) : page.click(selector);
  const checkLayout = async () => {
    assert(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
  };
  await page.goto(base + "/join");
  await page.fill("#name", "test");
  await page.fill("#invite", "test");
  await press("#go");
  await page.waitForSelector("#tide");
  const url = await page.textContent("#tide");
  await page.goto(url);
  assert.equal(page.url(), base + "/tide");
  await checkLayout();
  await press("#practice");
  await page.waitForSelector(".card.coach");
  const demo = page.url();
  await press(".card.coach");
  await press("#verb");
  await press("#send");
  await page.waitForSelector("#level:text-is('1 / 4')");
  await page.reload();
  await page.waitForSelector("#swap.coach");
  await press("#skip");
  await page.waitForSelector("#round:text-is('渡口')");
  const save = page.url();
  assert.notEqual(save, demo);
  await checkLayout();
  const replay = await page.getAttribute("#watch", "href");
  assert.match(replay, /^\/replay\/r_[a-f0-9]{32}$/);
  const spectator = await browser.newPage({viewport:{width,height}});
  spectator.setDefaultTimeout(6500);
  spectator.on("pageerror", e => errors.push(String(e)));
  await spectator.goto(base + replay);
  await spectator.waitForSelector("#timeline");
  assert(await spectator.isHidden("#compose"));
  assert(await spectator.isDisabled(".card"));
  await press("#verb");
  await press(".card");
  await press('[data-mode="emoji"]');
  await page.reload();
  await page.waitForSelector(".slot .emoji");
  await press("#send");
  await page.waitForSelector('#level:text-matches("^1 /")');
  await spectator.waitForSelector('#level:text-matches("^1 /")');
  await spectator.locator("#frame").press("Home");
  assert.match(await spectator.textContent("#level"), /^0 /);
  await spectator.click("#latest");
  assert.match(await spectator.textContent("#level"), /^1 /);
  await press('[data-mode="hanzi"]');
  await checkLayout();
  await press('[data-mode="symbol"]');
  const limit = Number((await page.textContent("#level")).split("/")[1]);
  for (let i=2; i<=limit; i++) {
    if (await page.isDisabled("#send")) {
      await press("#verb");
      await press(".card");
    }
    await press("#send");
    await page.waitForFunction(t => document.querySelector("#level").textContent.startsWith(t+" /"), i);
  }
  await page.waitForSelector("#outcome");
  await press("#next");
  await page.waitForSelector('#level:text-matches("^0 /")');
  assert.notEqual(page.url(), save);
  await press('#links a:first-child');
  await press("#start");
  await page.waitForSelector('#level:text-matches("^0 /")');
  assert.notEqual(page.url(), save);
  await page.goto(save);
  await page.waitForSelector("#outcome");
  assert(await page.isHidden("#send"));
  await spectator.goto(save);
  await spectator.waitForSelector("#login");
  assert(await spectator.isHidden("#market"));
  await spectator.fill("#credential", new URL(url).searchParams.get("token"));
  await spectator.click("#login button");
  await spectator.waitForSelector("#outcome");
  assert.deepEqual(errors, []);
  await spectator.close();
  await page.close();
  console.log(width, height, "OK");
}

(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM});
  const host = spawn("python3", ["-u", "-c", `
import server, tempfile
from pathlib import Path
with tempfile.TemporaryDirectory() as d:
    server.DB_PATH = Path(d) / "test.sqlite3"
    server.INVITE = "test"
    server.db().close()
    with server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler) as h:
        print(f"http://127.0.0.1:{h.server_port}")
        try:
            h.serve_forever()
        except KeyboardInterrupt:
            pass
`], {cwd:path.join(__dirname,"../listen"), stdio:["ignore","pipe","inherit"]});
  try {
    const [line] = await once(host.stdout, "data", {signal:AbortSignal.timeout(5000)});
    for (const [w,h] of [[320,640],[390,844],[768,1024],[1280,800]])
      await exercise(browser, line.toString().trim(), w, h);
  } finally {
    host.kill("SIGINT");
    await browser.close();
  }
})().catch(err => { console.error(err); process.exitCode = 1; });
