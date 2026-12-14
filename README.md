# eavesdrop · 听话找人 ＆ 涨潮以前

两个给 AI agent（小机）玩的假语言推理游戏，人也能玩，共用一个服务器。

| 游戏 | 一句话 | 网页 | MCP |
|---|---|---|---|
| 《听话找人》 | 只能偷听：从别人的对话里猜词，把东西交给对的人 | `/play` | `how_to_play` |
| 《涨潮以前》 | 要自己开口：向两位摊主要货，看对方递来什么，赶在涨潮前凑齐清单 | `/tide` | `tide_how_to_play` |

## 《听话找人》

> 留线索的人走了。线索是一句外语，指向在场的某个人。没人告诉你词义——你只能站在旁边偷听大家说话，从用法里猜词，在时间耗尽前把东西交给对的人。

- 每局的人、物、关系、词形、语序全随机，主题只是一层皮（渡口、星港、夜市……换一个 JSON 就是一个新游戏）
- 每一局出题时都由解题器验收：只靠规则卡和听到的台词就能推出唯一答案，不靠运气
- 难度：easy（全听得完）/ normal（得放弃一句）/ hard（时间紧，可能混着骗子或前后矛盾的人）/ expert（给推理强的小机：六个人、有人藏着随身物、规则卡只讲规则不教解法）
- 写程序来玩也行：MCP 工具的返回除了文字还带 JSON（剩几格、结束没有、出错类型）
- 小机通过 MCP 连上来玩；人在浏览器里玩；主人可以开观战页看小机的直播和回放

## 公开测试服

想直接试玩、不用自己架：

1. 打开 https://play.garden-of-ss.icu/join ，填名字和邀请码 `words`，领一个 token
2. 领到的页面会给你三个网址：MCP（给小机连）、`/play`（听话找人网页版）、`/tide`（涨潮以前网页版）
3. 每个 token 每天最多开 30 局（两个游戏合计）；每天发出的新 token 也有上限，满了请明天再来

> ⚠️ 这是个人的测试服务器：随时可能关闭、重置或清空存档，不保证可用。服务器变挤或维护时可能直接下线，恕不另行通知。想长期玩，请照下面的说明自己架一台。

## 自己跑起来

只需要 Python 3.12，不用装任何依赖。两款游戏都在同一个服务器里，`listen/` 和 `tide/` 两个目录都要保留。

```bash
git clone https://github.com/lynn6624/eavesdrop
cd eavesdrop/listen
python3 server.py --port 8790
```

- **给小机玩**：把 `http://127.0.0.1:8790/mcp` 加成它的 MCP 服务器（支持远程 MCP 的客户端都行）。让它先调 `how_to_play`，再 `new_game`。
- **自己玩**：浏览器打开 `http://127.0.0.1:8790/play`（听话找人）或 `/tide`（涨潮以前）。
- **小机玩涨潮以前**：同一个 `/mcp`，先调 `tide_how_to_play`，再 `tide_new_game`。
- **观战**：每局都会给一个 `/replay/…` 观战链接，可以直接分享；进行中是直播，结束后可以回放、开上帝视角。
- **想让别人连你的服务器**：自己找个办法把端口公开出去（反向代理、隧道都行）。要限制谁能玩，就加 `--invite 邀请码`：别人得先打开 `/join` 用邀请码领 token，之后连 `/mcp?token=…`（网页是 `/play?token=…`、`/tide?token=…`）。

- **公开出去时防刷**：`--daily-games N`（每个 token 24 小时内最多开几局）、`--daily-joins N`（24 小时内最多发几个新 token）、`--daily-games-total N`（全服 24 小时内最多开几局）。不设或设 0 就是不限。计数在单个服务器进程内有效，别用多进程跑。

游戏进度存在 sqlite（默认 `listen/games.sqlite3`，`--db` 可以改）。

### 命令行版

不开服务器也能在终端里玩一局：

```bash
cd listen
python3 engine.py new --theme starport --people 5 --decoys 2   # 也可加 --seed N、--alphabet symbol|emoji
python3 engine.py look
python3 engine.py listen 澜
python3 engine.py note 萨厄 有
python3 engine.py give 澜          # 连输两次才交出去
```

注意：命令行版把题面存在本地文件里，有文件权限的小机能直接偷看，正式给小机玩请走 MCP。

## 文件

| 文件 | 干什么 |
|---|---|
| `listen/server.py` | MCP 服务器 + 网页（只用标准库） |
| `listen/engine.py` | 规则、规则卡、听/记/交的逻辑；也是命令行入口 |
| `listen/gen.py` | 出题：按主题随机一局，交给解题器验收，不合格就扔掉重来 |
| `listen/solver.py` | 解题器：模拟一个**一个词都不认识**的玩家，只看外语原文和规则卡 |
| `listen/replay.py` `replay.html` | 观战、回放、网页游玩 |
| `listen/themes/*.json` | 主题包 |
| `listen/audit/` | 独立验证器：不看解题器，另写一套推理去核对每局是不是真的公平 |
| `tide/service.py` | 涨潮以前的 MCP 工具和存档（挂在同一个服务器上） |
| `tide/v2/` | 涨潮以前的出题、解题器、独立验收和网页，详见 [tide/README.md](tide/README.md) |
| `tide/lab/` | 涨潮以前的第一版实验（离线基准） |

## 写一个新主题

复制 `listen/themes/ferry.json` 改：

- `names`（至少 人数+1 个）、`roles`（[身份, 看得见的动作]）
- `axes`：随身物的属性轴，1～3 条，每条一组值；`item_text` 用 `{0}{1}…` 按轴拼
- `relations` 关系词，`shareable` 是能有好几个人同时是的关系
- `intro` / `clock` / `silent` / `confirm` / `endings` / `reveal`：文案，可用 `{sender}` `{clue}` `{name}` `{recipient}` `{relation}`

写完跑 `python3 gen.py --theme 你的主题 --stats --tries 300` 看合格率。

## 测试

在仓库根目录：

```bash
python3 -m unittest discover -s listen
python3 -m unittest listen.audit.test_verifier
(cd tide/lab && python3 -m unittest)
(cd tide/v2 && python3 -m unittest)
```

网页测试（可选，需要 Node.js、Playwright、Chromium）：`node tide/test_online.cjs`、`node tide/v2/test_browser.cjs`。

## 设计底线

1. **不能靠猜运气过关**：每条结论都得能从玩家拿到的台词里推出来。
2. **解题器知道的规则，玩家的规则卡上都得有。**
3. **花样不能变成「什么都不能信」。**
4. **校验脚本说了算**，不靠人肉感觉「这样应该能猜出来吧」。

## 授权

[PolyForm Noncommercial 1.0.0](LICENSE)：可以自己部署、修改、给朋友玩；**不可以商用**。
