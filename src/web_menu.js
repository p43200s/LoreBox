"use strict";

const Menu = (() => {
const root = document.getElementById("scr-menu");
const $ = (sel) => root.querySelector(sel);

// 主選單：開始新局、讀取紀錄、繼續遊戲、開啟工坊、環境設定（共用視窗 web_settings.js）、離開。
// 遊戲與工坊是同一頁的其他畫面。

const { api, el } = LB;
let current = null;     // /api/current
let scenarios = [];     // /api/scenarios


function showPanel(name) {
  for (const p of root.querySelectorAll(".pane")) p.hidden = p.dataset.name !== name;
  for (const b of root.querySelectorAll("#menu [data-panel]")) b.classList.toggle("active", b.dataset.panel === name);
  if (name === "home") fillHome().catch(() => {});
  if (name === "new") fillNew();
  if (name === "saves") fillSaves();
}

function renderEngine(e) {
  const n = $("#engine");
  n.className = "engine " + e.state;
  n.textContent = e.message || e.state;
}

async function refreshCurrent() {
  current = await api("/api/current");
  renderEngine(current.engine);
  const has = current.turns > 0;
  $("#btn-continue").hidden = !has;
  if (has) {
    $("#continue-info").textContent =
      `${current.scenario}・${current.player}・${current.ending ? "已結局：" + current.ending : current.time}`;
  }
  $("#new-warn").hidden = !has;
  $("#load-problem").hidden = !current.load_problem;
  $("#load-problem").textContent = current.load_problem || "";
}

// === 開始新局 ===

async function fillNew() {
  scenarios = await api("/api/scenarios");
  const sel = $("#new-scenario");
  sel.replaceChildren(...scenarios.map((s) => {
    const o = el("option", null, s.error ? `${s.name}（有錯誤）` : s.name);
    o.value = s.id;
    o.selected = current && s.id === current.scenario_id;
    return o;
  }));
  sel.onchange = fillPlayable;
  fillPlayable();
}

function fillPlayable() {
  const s = scenarios.find((x) => x.id === $("#new-scenario").value);
  $("#new-scen-desc").hidden = !(s && s.description);
  $("#new-scen-desc").textContent = (s && s.description) || "";
  $("#new-protagonist").replaceChildren(...(s && !s.error ? s.playable : []).map((p) => {
    const o = el("option", null, p.name);
    o.value = p.id;
    return o;
  }));
  $("#new-protagonist").onchange = fillPreview;
  fillPreview();
  const legacy = (s && !s.error && s.legacy) || null;   // 接續的章節：可以帶入上一章的傳承
  $("#new-legacy-row").hidden = !legacy;
  $("#new-legacy").replaceChildren(...[["", legacy && legacy.length ? "不帶入（重新開始）" : "（還沒有可帶入的傳承：先玩完上一章）"],
    ...(legacy || []).map((x) => [x.file, `${x.scenario_name}・${x.protagonist}・${x.ending || "結局"}（${x.time}）`])]
    .map(([v, t], i) => { const o = el("option", null, t); o.value = v; o.selected = i === 1; return o; }));
  $("#new-legacy").onchange = () => {
    $("#new-legacy-tools").hidden = !$("#new-legacy").value;
    $("#legacy-export-result").textContent = "";
  };
  $("#new-legacy").onchange();
  $("#new-error").hidden = !(s && s.error);
  $("#new-error").textContent = (s && s.error) || "";
  $("#btn-new").disabled = !s || !!s.error;
}

// 主角預覽：簡介、給說書人的描述、起始地點、開場白（主角專屬的優先，否則劇本的）
function fillPreview() {
  const s = scenarios.find((x) => x.id === $("#new-scenario").value);
  const p = s && !s.error && s.playable.find((x) => x.id === $("#new-protagonist").value);
  const box = $("#new-preview");
  box.hidden = !p;
  if (!p) return;
  const who = [p.gender, p.age != null ? `${p.age} 歲` : ""].filter(Boolean).join("・");
  box.replaceChildren(el("div", "title", p.name + (who ? `（${who}）` : "")));
  if (p.brief) box.append(el("div", null, p.brief));
  for (const d of p.desc) {
    const row = el("div", "small");
    row.append(el("b", null, d.name + "："), d.text);
    box.append(row);
  }
  box.append(el("div", "small", `起始地點：${p.location}`));
  const opening = p.opening || s.opening || "";
  if (opening) {
    const det = el("details");
    det.append(el("summary", "small", p.opening ? "專屬開場白" : "開場白"), el("div", "pre small", opening));
    box.append(det);
  }
}

async function exportLegacy() {
  const out = $("#legacy-export-result");
  try {
    const r = await api("/api/export_legacy", { file: $("#new-legacy").value });
    out.textContent = `　已匯出：${r.path}`;
  } catch (e) {
    out.textContent = "　" + e.message;
  }
}

// 有進度時先確認：自動存檔只有一份，新局（或讀進來的存檔）玩了一回合就會取代它
function confirmReplace(what) {
  if (!current || current.turns <= 0 || current.ending) return true;
  return confirm(`${what}？

目前「${current.scenario}・${current.player}」的進度在自動存檔裡；`
    + "之後再玩一回合，自動存檔就會換成新的這一局。想保留目前的進度，請先在遊戲中另存一份。");
}

async function startNew() {
  if (!confirmReplace("開始新局")) return;
  $("#btn-new").disabled = true;
  try {
    await api("/api/new", { scenario: $("#new-scenario").value, protagonist: $("#new-protagonist").value,
      player_name: $("#new-player-name").value.trim(),
      legacy: $("#new-legacy-row").hidden ? "" : $("#new-legacy").value });
    LB.show("game", { reload: true });
  } catch (e) {
    alert(e.message);
  } finally {
    $("#btn-new").disabled = false;
  }
}

// === 讀取紀錄 ===

async function fillSaves() {
  const list = await api("/api/saves");
  const box = $("#save-list");
  if (!list.length) {
    box.replaceChildren(el("p", "small", "（還沒有存檔）"));
    return;
  }
  box.replaceChildren(...list.map((s) => {
    const row = el("div", "save");
    const info = el("div", "info");
    const title = s.name === "autosave" ? "自動存檔" : s.name;
    info.append(el("div", "title", title));
    const detail = s.broken ? "（存檔損毀或格式不明）"
      : `${s.scenario_name}・${s.player}・${s.turns} 回合${s.ending ? "・已結局：" + s.ending : ""}`;
    info.append(el("div", "small", `${detail}　${s.time}`));
    const load = el("button", "primary", "讀取");
    load.onclick = async () => {
      if (s.name !== "autosave" && !confirmReplace(`讀取「${title}」`)) return;
      try {
        await api("/api/load", { scenario: s.scenario, name: s.name });
        LB.show("game", { reload: true });
      } catch (e) { alert(e.message); }
    };
    const del = el("button", "del", "刪除");
    del.onclick = async () => {
      if (!confirm(`刪除存檔「${title}」？`)) return;
      try {
        await api("/api/delete_save", { scenario: s.scenario, name: s.name });
        fillSaves();
      } catch (e) { alert(e.message); }
    };
    row.append(info, load, del);
    return row;
  }));
}

// === 首次執行引導（主選單首頁） ===

async function fillHome() {
  const { env, setup } = await Settings.load();
  const b = setup.bin;
  const modelOk = setup.catalog.some((m) => m.active && m.installed);
  const done = [!!b.llama, modelOk, !!env.params_done];
  const guide = $("#guide");
  guide.hidden = done.every(Boolean);
  if (guide.hidden) return;
  const rec = setup.hardware.recommend;
  const recP = Settings.recommendedPreset(env, setup);
  const backend = setup.backends.find((x) => x.id === rec.backend)?.label || rec.backend;
  const recModel = setup.catalog.find((m) => m.file === recP?.models[0]);
  $("#guide-hw").textContent = `${Settings.hwText(setup.hardware)}。`;
  const steps = [
    ["engine", "下載推論引擎", b.llama ? `已安裝 ${b.llama}` : `建議選「${backend}」`],
    ["models", "下載模型", modelOk ? `使用中：${setup.model}` : `建議「${recModel ? recModel.name : "依顯存選擇"}」（${recP ? recP.label : ""} 檔次）`],
    ["params", "參數設定", env.params_done ? "已完成" : `建議套用「${recP ? recP.label : "?"}」檔次的推薦值，避免電腦跑不動`],
  ];
  $("#guide-steps").replaceChildren(...steps.map(([tab, title, desc], i) => {
    const li = el("li", done[i] ? "done" : "");
    li.append(el("span", "mark", done[i] ? "✓" : String(i + 1)));
    const body = el("div", "body");
    body.append(el("div", "title", title), el("div", "small", desc));
    const go = el("button", done[i] ? null : "primary", done[i] ? "查看" : "前往");
    go.type = "button";
    go.dataset.step = tab;
    go.onclick = () => Settings.open(tab);
    li.append(body, go);
    return li;
  }));
  $("#btn-guide-skip").hidden = env.params_done;
}

async function skipGuide() {
  await api("/api/config", { values: { "setup.params_done": true } }).catch((e) => alert(e.message));
  fillHome();
}

// === 其他 ===

async function quit() {
  if (!confirm(`存檔並離開 ${LB.APP.name}？`)) return;
  await api("/api/shutdown", {}).catch(() => {});
  document.body.innerHTML = "<p style='padding:40px'>已存檔並結束，可以關閉這個視窗。</p>";
  window.close();
}

function bind() {
  for (const b of root.querySelectorAll("#menu [data-panel]")) b.onclick = () => showPanel(b.dataset.panel);
  $("#btn-continue").onclick = () => LB.show("game");
  $("#btn-workshop").onclick = () => LB.show("workshop");
  $("#btn-new").onclick = startNew;
  $("#btn-legacy-export").onclick = exportLegacy;
  $("#btn-quit").onclick = quit;
  $("#btn-env").onclick = () => Settings.open();
  $("#btn-guide-skip").onclick = skipGuide;
  // 關掉環境設定後更新首頁的引導（可能剛裝好引擎、下載了模型）
  LB.on("settings-closed", () => { if (LB.current() === "menu" && !$('[data-name="home"]').hidden) fillHome().catch(() => {}); });
}

// 每次回到主選單：進度可能變了（玩了幾回合、開了新局）
function onShow() {
  refreshCurrent().catch((e) => renderEngine({ state: "error", message: "無法連線：" + e.message }));
  showPanel("home");
}

function canLeave() {
  return true;
}

bind();
LB.onBeat((r) => renderEngine(r.engine), () => renderEngine({ state: "error", message: "已離線" }));

return { show: onShow, canLeave };
})();
