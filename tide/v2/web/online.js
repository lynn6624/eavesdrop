"use strict";
// The offline two-board trial continues to use its original API.
const route = location.pathname.replace(/\/$/, "");
const watching = route.startsWith("/replay/");
const online = watching || route === "/tide" || route.startsWith("/tide/");
let token, broadcast;

function showError(message) {
  document.querySelector("main").hidden = $("dock").hidden = true;
  $("landing").hidden = false;
  $("notice").textContent = message;
}

function showLogin(status) {
  showError(status === 401 ? "这座渡口需要邀请码。" : "找不到这局游戏，请核对私用网址和 token。");
  $("login").hidden = false;
}

function useToken(value) {
  token = value;
  try { sessionStorage.setItem("tide-token", value); } catch { /* Allow a manual retry. */ }
}

function headers() {
  return token ? {Authorization: "Bearer " + token} : {};
}

function playRequest(path, options) {
  return fetch(route + (path === "state" ? "/data" : "/say"),
    {...options, headers:{...options.headers, ...headers()}});
}

async function startBoard(practice) {
  if (busy || watching) return;
  busy = true;
  const message = state ? $("speech") : $("notice");
  message.textContent = "正在准备新局…";
  try {
    const res = await fetch("/tide", {method:"POST",
      headers:{"Content-Type":"application/json", ...headers()}, body:JSON.stringify({practice})});
    if (res.status === 401) return showLogin(res.status);
    const data = await res.json();
    if (!res.ok) {
      message.textContent = data.error;
      return;
    }
    location.assign(data.url);
  } catch {
    message.textContent = "连接失败，请重试。";
  } finally {
    busy = false;
  }
}

function frameAt(n) {
  const history = broadcast.history.slice(0, n);
  state = {...broadcast, tide:n, history, bag:history.map(h => h.item).filter(Boolean),
    status:n === broadcast.tide ? broadcast.status : "playing"};
  $("frame").value = n;
  render();
}

async function follow() {
  try {
    const res = await fetch(route + "/data");
    if (!res.ok) throw Error();
    const board = await res.json();
    const latest = !broadcast || state.tide === broadcast.tide;
    broadcast = board;
    $("timeline").hidden = false;
    $("frame").max = board.tide;
    if (latest && state?.tide !== board.tide) frameAt(board.tide);
    if (board.status !== "playing") return;
  } catch {
    if (!state) showError("暂时无法读取观战数据，正在重试。");
  }
  setTimeout(follow, 3000);
}

function openPage() {
  if (watching) {
    $("frame").oninput = () => frameAt(Number($("frame").value));
    $("latest").onclick = () => frameAt(broadcast.tide);
    return follow();
  }
  const supplied = new URLSearchParams(location.search).get("token");
  if (supplied) {
    history.replaceState(null, "", route);
    useToken(supplied);
  } else {
    try { token = sessionStorage.getItem("tide-token"); } catch { /* Optional. */ }
  }
  $("login").onsubmit = event => {
    event.preventDefault();
    useToken($("credential").value.trim());
    $("credential").value = "";
    $("login").hidden = true;
    if (route === "/tide") $("notice").textContent = "请选择新局或教学。";
    else request("state");
  };
  if (route === "/tide") {
    $("landing").hidden = false;
    $("start").onclick = () => startBoard(false);
    $("practice").onclick = () => startBoard(true);
  } else {
    $("startButtons").hidden = true;
    request("state");
  }
}
