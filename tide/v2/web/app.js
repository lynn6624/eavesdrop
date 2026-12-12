"use strict";
const $ = id => document.getElementById(id);
const dialog = document.querySelector("dialog");
let state, busy = false, pair = [], speaker;
const cards = new Map();

// Only the public vocabulary is used. Neither shelf position nor a hidden key
// participates in assigning shapes. Sort once per board, including the verb.
const shapes = [
  ["圆环", "M12 1a11 11 0 1 0 0 22a11 11 0 1 0 0-22M12 7a5 5 0 1 0 0 10a5 5 0 1 0 0-10"],
  ["闪电", "M14 0 2 14h8L8 24 22 9h-9Z"],
  ["三角", "M12 1 24 22H0Z"],
  ["十字", "M9 1h6v8h8v6h-8v8H9v-8H1V9h8Z"],
  ["三横", "M2 2h20v4H2ZM2 10h20v4H2ZM2 18h20v4H2Z"],
  ["弯月", "M15 1A11 11 0 1 0 23 16 10 10 0 0 1 15 1Z"],
  ["沙漏", "M2 2h20L2 22h20Z"],
  ["心形", "M12 22 3 13C-4 5 6 -2 12 6 18 -2 28 5 21 13Z"],
  ["方格", "M1 1h10v10H1ZM13 1h10v10H13ZM1 13h10v10H1ZM13 13h10v10H13Z"],
  ["四芒", "M12 0Q14 10 24 12 14 14 12 24 10 14 0 12 10 10 12 0Z"],
  ["双峰", "M0 17 6 4 12 14 18 4 24 17 20 20 18 14 12 24 6 14 4 20Z"],
  ["拱门", "M1 22V11a11 11 0 0 1 22 0v11h-6V11a5 5 0 0 0-10 0v11Z"]
];
const emojis = ["🐼","🍋","🎻","🦋","🥕","🚲","🌵","🍄","👑","🎲","🐘","🍉"];
const modeNames = {symbol:"抽象符号", hanzi:"汉字", emoji:"Emoji"};
const modes = document.querySelectorAll("#modes button");
let mode = "symbol", lexicon, trialId;
let usage = [];

function form(word) {
  const i = lexicon.indexOf(word);
  const el = tag("span", "form " + mode);
  if (mode !== "symbol") {
    el.textContent = mode === "emoji" ? emojis[i] : word;
    return el;
  }
  const [name, d] = shapes[i];
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(svg.namespaceURI, "path");
  path.setAttribute("d", d);
  path.setAttribute("fill-rule", "evenodd");
  svg.append(path);
  el.setAttribute("role", "img");
  el.setAttribute("aria-label", name);
  el.append(svg);
  return el;
}

// Keep the unsent selection and display changes in this tab, not an action log.
function saveDisplay() {
  const last = usage.at(-1);
  if (state.status === "playing" && (last?.round !== state.round || last.mode !== mode)) {
    usage.push({round:state.round, tide:state.tide, mode});
  }
  const draft = state.status === "playing" ? {round:state.round, tide:state.tide, speaker, pair} : null;
  try {
    sessionStorage.setItem("tide-display", JSON.stringify({trialId, mode, usage, draft}));
  } catch { /* A storage-disabled browser keeps the in-memory record only. */ }
}

function restoreDisplay(id) {
  trialId = id;
  try {
    const saved = JSON.parse(sessionStorage.getItem("tide-display"));
    if (saved?.trialId === id && Array.isArray(saved.usage) &&
        saved.usage.every(x => Object.hasOwn(modeNames, x.mode))) {
      usage = saved.usage;
      if (Object.hasOwn(modeNames, saved.mode)) mode = saved.mode;
      const draft = saved.draft;
      if (draft?.round === state.round && draft.tide === state.tide &&
          Array.isArray(draft.pair) && draft.pair.length <= 2) {
        pair = draft.pair;
        speaker = draft.speaker;
      }
    }
  } catch { /* Private browsing can disable storage. */ }
}

function summary() {
  return [1,2].map(round => {
    const history = usage.filter(x => x.round === round);
    const changes = history.map(x => modeNames[x.mode] + "（" + x.tide + " 格）");
    return "第 " + round + " 局　" + (changes.join(" → ") || "无记录");
  }).join("\n");
}

function tag(name, cls, text = "") {
  const node = document.createElement(name);
  node.className = cls;
  node.textContent = text;
  return node;
}

function icon(item) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href", "/tide/goods.svg#" + item);
  svg.append(use);
  return svg;
}

function shelf(stall) {
  const rack = tag("div", "rack");
  const title = tag("h2", "owner", stall.name);
  title.append(tag("small", "", "顺时针 · 首尾相接"));
  rack.append(title);
  const track = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  track.setAttribute("class", "track");
  track.setAttribute("viewBox", "0 0 300 250");
  track.setAttribute("aria-hidden", "true");
  track.setAttribute("preserveAspectRatio", "none");
  track.innerHTML = '<ellipse cx="150" cy="125" rx="118" ry="96" fill="none" stroke="currentColor" stroke-width="1.6" stroke-dasharray="3 3"/>';
  rack.append(track);
  const arc = 2 * Math.PI / stall.items.length;
  stall.items.forEach((item, i) => {
    const a = arc * i;
    const b = a + arc / 2;
    const goods = tag("div", "goods");
    goods.style.left = 50 + 118 / 3 * Math.sin(a) + "%";
    goods.style.top = 50 - 96 / 2.5 * Math.cos(a) + "%";
    goods.append(icon(item), item);
    rack.append(goods);
    const arrow = document.createElementNS(track.namespaceURI, "path");
    arrow.setAttribute("d", "M-6 -5 L5 0 -6 5Z");
    arrow.setAttribute("fill", "currentColor");
    const angle = Math.atan2(96 * Math.sin(b), 118 * Math.cos(b)) * 180 / Math.PI;
    arrow.setAttribute("transform", "translate(" + (150 + 118 * Math.sin(b)) + " " +
      (125 - 96 * Math.cos(b)) + ") rotate(" + angle + ")");
    track.append(arrow);
  });
  return rack;
}

function choice(stall, word) {
  if (busy) return;
  const idx = pair.findIndex(w => w !== state.verb);
  if (word === state.verb) {
    if (pair.includes(word)) pair.splice(pair.indexOf(word), 1);
    else pair.push(word);
  } else if (idx !== -1 && speaker === stall && pair[idx] === word) {
    pair.splice(idx, 1);
    speaker = null;
  } else {
    if (idx === -1) pair.push(word);
    else pair[idx] = word;
    speaker = stall;
  }
  compose();
  if (state.round === 0 && document.querySelector(".card.coach") && $("compare").offsetWidth)
    requestAnimationFrame(compare);
}

function market() {
  const known = new Map();
  for (const move of state.history) {
    if (move.item) known.set(move.pair.find(w => w !== state.verb), move.item);
  }
  cards.clear();
  $("market").replaceChildren();
  for (const stall of state.stalls) {
    const section = tag("article", "stall");
    const songs = tag("div", "songs");
    section.append(shelf(stall), tag("div", "section", stall.name + " · 歌段"), songs);
    for (const part of stall.parts) {
      const group = tag("div", "part");
      for (const word of part) {
        if (group.childElementCount) group.append(tag("span", "", "→"));
        const card = tag("button", "card");
        card.append(form(word));
        if (known.has(word)) {
          card.classList.add("known");
          card.append(tag("small", "", known.get(word)));
        }
        card.onclick = () => choice(stall.name, word);
        cards.set(card, {word, stall: stall.name, section});
        group.append(card);
      }
      songs.append(group);
    }
    $("market").append(section);
  }
}

function itemChip(item, checked) {
  const chip = tag("span", "check" + (checked ? " collected" : ""), item);
  chip.prepend(icon(item));
  return chip;
}

function feedback(h) {
  const line = tag("span", "reply");
  line.append(h.stall + (h.item ? "递来" : "复述原话，手没动"));
  if (h.item) line.append(icon(h.item), h.item);
  return line;
}

function lesson() {
  const {tide, verb} = state;
  const stall = tide < 2 ? "阿禾" : "小舟";
  const noun = tide === 3 ? "乐其" : "米拉";
  const goal = tide === 0 ? [noun, verb] : [verb, noun];
  const match = goal.every((w, i) => pair[i] === w) && stall === speaker;
  const step = !pair.length ? goal[0] : pair.length < 2 ? goal[1] : null;
  $("lesson").textContent = [
    "同段的词沿货架挨着唱", "复述了，换个顺序",
    "换摊试同一个词", "两摊同义！试试同段下一个词"
  ][tide];
  const tip = $("tip");
  tip.replaceChildren();
  if (step === verb) tip.append("点「给我」。");
  else if (step) tip.append("点" + stall + "的 ", form(step), "。");
  else tip.append(match ? "点「开口」。" : "点 ⇄ 换序。");
  return {step, match, stall};
}

function compose() {
  const active = !watching && state.status === "playing";
  const demo = state.round === 0 && active;
  const guide = demo ? lesson() : {};
  const ready = pair.length === 2;
  for (const [card, {word, stall, section}] of cards) {
    section.classList.toggle("active", speaker === stall && active);
    const selected = speaker === stall && pair.includes(word);
    card.setAttribute("aria-pressed", selected);
    card.classList.toggle("selected", selected);
    const allowed = stall === guide.stall && guide.step === word;
    card.classList.toggle("coach", demo && allowed);
    card.disabled = busy || !active || (demo && !allowed);
  }
  $("verb").disabled = busy || (demo && guide.step !== state.verb);
  $("verb").classList.toggle("coach", demo && guide.step === state.verb);
  $("verb").classList.toggle("selected", pair.includes(state.verb));
  $("verb").setAttribute("aria-pressed", pair.includes(state.verb));
  ["first", "second"].forEach((id, i) => {
    $(id).replaceChildren(pair[i] ? form(pair[i]) : (i ? "后说" : "先说"));
    $(id).disabled = !pair[i] || busy || demo;
    $(id).onclick = () => choice(speaker, pair[i]);
  });
  $("swap").disabled = busy || !ready || (demo && guide.match);
  $("swap").classList.toggle("coach", demo && ready && !guide.match);
  $("send").disabled = busy || !ready || (demo && !guide.match);
  $("send").classList.toggle("coach", demo && guide.match);
  $("send").setAttribute("aria-label", speaker ? "对" + speaker + "开口" : "开口");
  $("skip").disabled = $("next").disabled = busy;
  for (const button of modes) {
    button.disabled = busy;
    button.setAttribute("aria-pressed", button.dataset.mode === mode);
  }
  if (!busy && !watching) saveDisplay();
  const last = state.history.at(-1);
  const speech = $("speech");
  speech.replaceChildren();
  if (watching) {
    speech.append(last ? feedback(last) : "等待第一次开口");
  } else if (demo) {
    if (last) speech.append(feedback(last), "。");
    if (state.tide === 2 && !pair.length) speech.append("换到小舟。");
    if (state.tide === 3 && !pair.length) speech.append("两摊同义。");
    speech.append(...$("tip").cloneNode(true).childNodes);
  } else if (active && last && !last.item && speaker === last.stall &&
             last.pair.every((w, i) => w === pair[i])) {
    speech.append(feedback(last), "　·　点 ⇄ 换序");
  } else if (active && speaker) {
    speech.append("对" + speaker + "说" + (ready ? "　·　点 ⇄ 换序" : "　·　再点「给我」"));
  } else if (active && pair.length) {
    speech.append("再点一张货名词卡");
  } else {
    speech.append(last ? feedback(last) : "点货名和「给我」，按点击顺序组句");
  }
}

// On narrow screens both groups face each other. Center them between the
// sticky checklist and composer, even when one word has gained a caption.
function compare() {
  const [first, second] = document.querySelectorAll(".songs");
  const top = first.getBoundingClientRect().top;
  const bottom = second.getBoundingClientRect().bottom;
  const bar = document.querySelector(".supplies");
  const offset = getComputedStyle(bar).position === "sticky" ? bar.offsetHeight : 0;
  const room = $("dock").getBoundingClientRect().top - offset;
  const coach = document.querySelector(".card.coach");
  const center = coach && bottom - top > room ?
    coach.getBoundingClientRect().top + coach.offsetHeight / 2 : (top + bottom) / 2;
  window.scrollBy(0, center - offset - room / 2);
}

function render() {
  const demo = state.round === 0;
  const active = !watching && state.status === "playing";
  document.querySelector("main").hidden = $("dock").hidden = false;
  $("landing").hidden = true;
  $("compare").disabled = $("bag").disabled = $("log").disabled = false;
  lexicon = [...new Set([state.verb, ...state.stalls.flatMap(s => s.parts.flat())])].sort();
  $("round").textContent = watching ? "只读观战" : demo ? "教学" : online ? "渡口" : "第 " + state.round + " / 2 局";
  $("level").textContent = state.tide + " / " + state.limit;
  $("meter").replaceChildren(...Array.from({length:state.limit}, (_, i) =>
    tag("i", i >= state.tide ? "" : state.limit - state.tide <= 1 ? "high" : "water")));
  $("count").textContent = state.bag.length;
  $("want").replaceChildren(...state.want.map(x => itemChip(x, state.bag.includes(x))));
  $("guide").hidden = !demo || !active;
  $("compose").hidden = !active;
  $("end").hidden = state.status === "playing";
  $("verb").replaceChildren(form(state.verb), tag("small", "", "给我"));
  market();
  compose();
  if (state.status !== "playing") {
    $("usage").textContent = state.round === 2 ? summary() : "";
    $("outcome").textContent = demo ? "教学完成" :
      state.status === "won" ? "渡船赶在涨潮前离岸。" : "潮水漫过栈桥，仍缺货。";
    $("survey").textContent = demo ? "正式局会换一套新词，语序也会重新抽取。" :
      state.round === 2 ? "两局里哪些选择有意思，哪些费力或重复？可以直接告诉主持人。" : "";
    $("next").hidden = watching || state.round === 2;
    $("next").textContent = online ? (demo ? "开始正式局 →" : "再开一局 →") : demo ? "开始第一局 →" : "开始第二局 →";
  }
  if (online && !watching) {
    $("links").hidden = false;
    $("watch").href = state.replay;
  }
}

async function request(path, action = {}) {
  if (busy) return;
  busy = true;
  if (state) compose();
  let warning = "";
  try {
    const options = path === "state" ? {} : {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({round:state.round, tide:state.tide, ...action})
    };
    const res = online ? await playRequest(path, options) : await fetch("/api/" + path, options);
    if (online && [401, 404].includes(res.status)) return showLogin(res.status);
    if (!res.ok && res.status !== 409) throw Error();
    const updated = await res.json();
    if (res.status === 409) warning = "局面已更新，请重新选词。";
    const reset = updated.round !== state?.round;
    state = updated;
    const echo = state.history.at(-1);
    pair = echo && !echo.item ? [...echo.pair] : [];
    speaker = pair.length ? echo.stall : null;
    if (path === "state") restoreDisplay(online ? state.game_id : res.headers.get("X-Trial"));
    render();
    if (reset && (path !== "state" || state.tide === 0)) window.scrollTo(0, 0);
    if (state.round === 0 && [2, 3].includes(state.tide) && $("compare").offsetWidth)
      requestAnimationFrame(compare);
    if (state.status !== "playing") {
      requestAnimationFrame(() => $("end").scrollIntoView({block:"center"}));
    }
  } catch {
    warning = "未能确认操作，请刷新查看。";
    if (!state) showError(warning);
  } finally {
    busy = false;
    if (state) compose();
    if (warning) $("speech").textContent = warning;
  }
}

function show(title, contents) {
  $("dialogTitle").textContent = title;
  $("details").replaceChildren(...contents);
  dialog.showModal();
}
$("help").onclick = () => show("玩法说明", [
  "两摊任选，拿齐清单就能离岸。点一个货名和「给我」，再开口。点已选的词可以撤下。",
  "词形随时可换，不涨潮。符号和表情只表示读音，图案与货物无关。",
  "每摊顺时针唱一圈，每件货一次。歌段顺序打乱，段内顺序不变，开头未知。",
  "两摊同物同名，一词只指一物。实际收到货后，两边词卡会同时记下词义。",
  "全岛语序相同。说反只复述，说对一定递货。拿错或多拿不罚。",
  "每次开口涨一格，包括复述和重复。最后一格先收货再结算。没有倒计时。",
  "每局词义从符合题面的对应中等概率抽取。语序独立抽取，两种机会相同。"
].map(t => tag("p", "", t)));
$("bag").onclick = () => {
  const contents = tag("div", "contents");
  contents.append(...state.bag.map(x => itemChip(x, false)));
  show("背包", [state.bag.length ? contents : "袋里还没有东西。"]);
};
$("log").onclick = () => show("开口记录", state.history.length ? state.history.map(move => {
  const p = tag("p", "entry");
  p.append(form(move.pair[0]), form(move.pair[1]), "→", feedback(move));
  return p;
}) : ["还没开口。"]);
$("compare").onclick = compare;
for (const button of modes) {
  button.onclick = () => {
    if (!state || busy || mode === button.dataset.mode) return;
    mode = button.dataset.mode;
    render();
  };
}
$("close").onclick = () => dialog.close();
$("verb").onclick = () => choice(null, state.verb);
$("swap").onclick = () => { pair.reverse(); compose(); };
$("send").onclick = () => request("say", {stall:speaker, pair});
$("next").onclick = $("skip").onclick = () => online ? startBoard(false) : request("next");
new ResizeObserver(() => {
  document.body.style.setProperty("--dock", ($("dock").offsetHeight + 12) + "px");
}).observe($("dock"));
if (online) openPage();
else request("state");
