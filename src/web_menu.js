"use strict";

// 主選單（#mainnav，三個畫面共用）：主選單畫面與工坊首頁固定在左邊（docked）；
// 遊戲與工坊編輯時收起來（overlay），按左上角的「☰」展開成蓋在畫面上的選單，點外面或按 Esc 收回。
// 第一項在遊戲畫面是「返回遊戲」（收起選單），其他地方是「繼續遊戲」；「儲存紀錄」只有遊戲中能按。
const Nav = (() => {
  const nav = document.getElementById("mainnav");
  const q = (sel) => nav.querySelector(sel);
  let docked = true;

  function dock(on) {
    docked = on;
    document.body.dataset.nav = on ? "docked" : "overlay";
    close();
  }
  const isOpen = () => nav.classList.contains("open");
  function open() {
    if (docked) return;
    nav.classList.add("open");
    for (const b of document.querySelectorAll(".nav-btn")) b.classList.add("on");
  }
  function close() {
    nav.classList.remove("open");
    for (const b of document.querySelectorAll(".nav-btn")) b.classList.remove("on");
  }

  // 標出目前所在的項目（new、saves、workshop；null＝都不標）
  function active(name) {
    for (const b of nav.querySelectorAll(".item")) {
      b.classList.toggle("active", !!name && (b.dataset.panel === name || (name === "workshop" && b.id === "btn-workshop")));
    }
  }

  function sync(screen) {
    const inGame = screen === "game";
    q("#btn-continue .label").textContent = inGame ? "返回遊戲" : "繼續遊戲";
    q("#btn-savegame").disabled = !inGame;
    q("#btn-saveworld").disabled = !inGame;
    if (inGame) { q("#btn-continue").hidden = false; q("#continue-info").textContent = ""; q("#load-problem").hidden = true; }
    else Menu.refreshCurrent().catch(() => {});
    if (screen === "game") active(null);
    if (screen === "workshop") active("workshop");
    dock(screen === "menu" || (screen === "workshop" && Workshop.atHome()));
  }

  // 前往主選單畫面的某一頁（開始新局、讀取紀錄）
  function panel(name) {
    close();
    if (LB.current() === "menu") Menu.showPanel(name);
    else LB.show("menu", { panel: name });
  }

  function bind() {
    for (const b of document.querySelectorAll(".nav-btn")) {
      b.onclick = (e) => { e.stopPropagation(); isOpen() ? close() : open(); };
    }
    document.addEventListener("pointerdown", (e) => {
      if (isOpen() && !nav.contains(e.target) && !e.target.closest(".nav-btn")) close();
    });
    // 選單開著時 Esc 只收選單（不要同時取消生成、關掉遊戲的彈出選單）
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && isOpen()) { e.stopImmediatePropagation(); e.preventDefault(); close(); }
    }, true);
    q("#btn-continue").onclick = () => {
      close();
      if (LB.current() !== "game") LB.show("game");
    };
    for (const b of nav.querySelectorAll("[data-panel]")) b.onclick = () => panel(b.dataset.panel);
    q("#btn-savegame").onclick = () => { close(); if (LB.current() === "game") Game.openSaves(); };
    q("#btn-saveworld").onclick = () => { close(); if (LB.current() === "game") Game.openSaveWorld(); };
    q("#btn-workshop").onclick = () => { close(); LB.show("workshop", { home: true }); };
    q("#btn-env").onclick = () => { close(); Settings.open(LB.current() === "game" ? "game" : undefined); };
    q("#btn-quit").onclick = () => { close(); Menu.quit(); };
    LB.on("screen", sync);
  }

  bind();
  return { dock, close, active, el: q };
})();

const Menu = (() => {
const root = document.getElementById("scr-menu");
const $ = (sel) => root.querySelector(sel);

// 主選單：開始新局、讀取紀錄、繼續遊戲、開啟工坊、環境設定（共用視窗 web_settings.js）、離開。
// 遊戲與工坊是同一頁的其他畫面。

const { api, el } = LB;
let current = null;     // /api/current
let scenarios = [];     // /api/scenarios
const pick = { world: "", scenario: "", hero: "" };   // 開新局三步各自選了什麼


function showPanel(name) {
  for (const p of root.querySelectorAll(".pane")) p.hidden = p.dataset.name !== name;
  Nav.active(name);
  if (name === "home") fillHome().catch(() => {});
  if (name === "new") fillNew();
  if (name === "saves") fillSaves();
  if (name === "gallery") fillGallery().catch((e) => { $("#gallery-body").textContent = e.message; });
}

// === 圖鑑（0.12.0）：每個世界一個分頁，結局、人物、秘密各一區 ===
const KIND_NAME = { good: "好結局", bad: "壞結局", normal: "一般結局", neutral: "一般結局", true: "真結局" };
let galleryWorld = "";
async function fillGallery() {
  const list = await api("/api/gallery");
  const tabs = $("#gallery-tabs");
  if (!list.some((w) => w.world === galleryWorld)) galleryWorld = list[0]?.world || "";
  tabs.replaceChildren(...list.map((w) => {
    const b = el("button", w.world === galleryWorld ? "on" : "", w.name);
    b.type = "button";
    b.dataset.world = w.world;
    b.onclick = () => { galleryWorld = w.world; fillGallery(); };
    return b;
  }));
  const w = list.find((x) => x.world === galleryWorld);
  const body = $("#gallery-body");
  if (!w) { body.replaceChildren(el("p", "small", "（沒有世界）")); return; }
  const sec = (title, items, row) => {
    const done = items.filter((x) => x.done).length;
    const s = el("section", "card gallery-sec");
    s.append(el("h3", null, `${title}　${done}／${items.length}`));
    const ul = el("ul", "gallery-list");
    for (const x of items) ul.append(row(x));
    if (!items.length) ul.append(el("li", "small", "（這個世界沒有）"));
    s.append(ul);
    return s;
  };
  body.replaceChildren(
    sec("結局", w.endings, (e) => {
      const li = el("li", e.done ? "done" : "locked", e.done ? `★ ${e.name}` : "？？？");
      li.append(el("span", "small", `　${e.scenario}・${KIND_NAME[e.kind] || e.kind || "結局"}${e.done ? `・${e.player}（${e.at}）` : ""}`));
      return li;
    }),
    sec("人物", w.characters, (c) => {
      const li = el("li", c.done ? "done" : "locked", c.done ? c.name : "？？？");
      if (c.done && c.brief) li.append(el("span", "small", `　${c.brief}`));
      return li;
    }),
    sec("秘密", w.secrets, (s) => el("li", s.done ? "done" : "locked", s.done ? `🔓 ${s.name}` : "🔒 ？？？")));
}

let engineState = "";   // 模型狀態（AI 人設要模型就緒）

function renderEngine(e) {
  engineState = e.state;
  const n = Nav.el("#nav-engine");
  n.className = "engine " + e.state;
  n.textContent = e.message || e.state;
}

async function refreshCurrent() {
  current = await api("/api/current");
  renderEngine(current.engine);
  const has = current.turns > 0;
  const inGame = LB.current() === "game";
  Nav.el("#btn-continue").hidden = !has && !inGame;
  Nav.el("#continue-info").textContent = has && !inGame
    ? `${current.scenario}・${current.player}・${current.ending ? "已結局：" + current.ending : current.time}` : "";
  $("#new-warn").hidden = !has;
  Nav.el("#load-problem").hidden = !current.load_problem || inGame;
  Nav.el("#load-problem").textContent = current.load_problem || "";
}

// === 開始新局 ===

// 三步：① 世界（卡片）② 劇本（卡片）③ 主角（清單＋預覽＋名字＋傳承）。
// 只有一個世界或劇本也照樣顯示那一步（讓玩家知道可以有其他選擇）；已經走過的步驟可以點回去改。

const worldList = () => {
  const seen = new Map();
  for (const s of scenarios) {
    if (!seen.has(s.world)) seen.set(s.world, { id: s.world, name: s.world_name, text: s.world_text, scens: [] });
    seen.get(s.world).scens.push(s);
  }
  return [...seen.values()];
};
const scenOf = () => scenarios.find((x) => x.id === pick.scenario);

async function fillNew() {
  scenarios = await api("/api/scenarios");
  // 預設選目前這一局的世界與劇本（卡片上標出來），從選世界開始
  const cur = current && scenarios.find((s) => s.id === current.scenario_id);
  pick.world = cur ? cur.world : "";
  pick.scenario = cur ? cur.id : "";
  pick.hero = "";
  if (!scenarios.length) {
    $("#new-worlds").replaceChildren(el("p", "small", "（找不到任何劇本：請先到自訂工坊建立世界與劇本）"));
    return goStep("world");
  }
  goStep("world");
}

function goStep(step) {
  for (const d of root.querySelectorAll(".pane[data-name=new] .step")) d.hidden = d.dataset.step !== step;
  const order = ["world", "scenario", "hero"];
  const at = order.indexOf(step);
  const w = worldList().find((x) => x.id === pick.world);
  const s = scenOf();
  const label = { world: w ? w.name : "", scenario: at > 0 && s ? s.title : "", hero: "" };
  for (const b of root.querySelectorAll("#new-steps button")) {
    const i = order.indexOf(b.dataset.step);
    b.classList.toggle("now", i === at);
    b.classList.toggle("done", i < at);
    b.disabled = i >= at;
    b.querySelector("small").textContent = i < at ? label[b.dataset.step] : "";
  }
  if (step === "world") fillWorlds();
  if (step === "scenario") fillScens();
  if (step === "hero") fillPlayable();
}

function pickCard(title, body, chosen, onPick) {
  const b = el("button", "pick" + (chosen ? " chosen" : ""));
  b.type = "button";
  b.append(el("div", "title", title));
  if (body) b.append(body);
  b.onclick = onPick;
  return b;
}

function fillWorlds() {
  $("#new-worlds").replaceChildren(...worldList().map((w) => {
    const body = el("div");
    if (w.text) body.append(el("div", "small clamp", w.text));
    body.append(el("div", "small meta", `${w.scens.length} 個劇本`));
    const c = pickCard(w.name, body, w.id === pick.world, () => {
      if (pick.world !== w.id) pick.scenario = "";
      pick.world = w.id;
      goStep("scenario");
    });
    c.dataset.id = w.id;
    return c;
  }));
}

function fillScens() {
  // 接續別的劇本的章節排在後面（第一章在前）
  const list = scenarios.filter((s) => s.world === pick.world)
    .sort((a, b) => (a.continues ? 1 : 0) - (b.continues ? 1 : 0));
  $("#new-scens").replaceChildren(...list.map((s) => {
    const body = el("div");
    if (s.error) body.append(el("div", "error clamp", "有錯誤：" + s.error));
    else if (s.description) body.append(el("div", "small clamp", s.description));
    if (s.continues) {
      const n = (s.legacy || []).length;
      body.append(el("div", "small meta tag-legacy",
        `接續「${s.continues.join("、")}」・${n ? `有 ${n} 份傳承可帶入` : "還沒有可帶入的傳承"}`));
    }
    if (!s.error) body.append(el("div", "small meta", s.playable.map((p) => p.name).join("、")));
    const c = pickCard(s.title, body, s.id === pick.scenario, () => {
      if (pick.scenario !== s.id) pick.hero = "";
      pick.scenario = s.id;
      goStep("hero");
    });
    c.dataset.id = s.id;
    if (s.error) c.classList.add("bad");
    return c;
  }));
}

function fillPlayable() {
  const s = scenOf();
  const heroes = (s && !s.error && s.playable) || [];
  if (pick.hero !== CUSTOM && !heroes.some((p) => p.id === pick.hero)) pick.hero = heroes.length ? heroes[0].id : "";
  const list = heroes.map((p) => {
    const b = el("button", "hero" + (p.id === pick.hero ? " chosen" : ""));
    b.type = "button";
    b.dataset.id = p.id;
    const who = [p.gender, p.age != null ? `${p.age} 歲` : ""].filter(Boolean).join("・");
    b.append(el("div", "title", p.name), el("div", "small", who || " "));
    b.onclick = () => { pick.hero = p.id; fillPlayable(); };
    return b;
  });
  // 自創主角：空白人物卡（名字、簡介、描述），數值用世界的初始值
  const mine = el("button", "hero custom" + (pick.hero === CUSTOM ? " chosen" : ""));
  mine.type = "button";
  mine.dataset.id = CUSTOM;
  mine.append(el("div", "title", "＋自創主角"), el("div", "small", "自己寫，或請 AI 寫"));
  mine.disabled = !s || !!s.error;
  mine.onclick = () => { pick.hero = CUSTOM; fillPlayable(); };
  $("#new-heroes").replaceChildren(...list, mine);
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
  if (s && !s.error && !heroes.length) {
    $("#new-error").hidden = false;
    $("#new-error").textContent = "這個劇本沒有可以扮演的主角。";
  }
  $("#btn-new").disabled = !s || !!s.error || !pick.hero;
}

// 主角預覽：簡介、給說書人的描述、起始地點、開場白（主角專屬的優先，否則劇本的）
function fillPreview() {
  const s = scenOf();
  const mine = pick.hero === CUSTOM && s && !s.error;
  $("#new-custom").hidden = !mine;
  $("#new-name-row").hidden = mine;
  if (mine) { $("#new-preview").hidden = true; fillCustom().catch((e) => { $("#custom-note").textContent = e.message; }); return; }
  const p = s && !s.error && s.playable.find((x) => x.id === pick.hero);
  const box = $("#new-preview");
  box.hidden = !p;
  if (!p) return;
  const who = [p.gender, p.age != null ? `${p.age} 歲` : ""].filter(Boolean).join("・");
  box.replaceChildren(el("div", "title", p.name + (who ? `（${who}）` : "")));
  box.append(el("div", "small", `${s.world_name}｜${s.title}`));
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

// === 自創主角（開新局第三步）：空白人物卡表單、AI 人設、匯入人物卡 ===

const CUSTOM = "$custom";
const custom = { scenario: "", fields: [], stats: null };   // 目前表單對應的劇本、描述欄位、匯入時帶來的數值

async function fillCustom() {
  const s = scenOf();
  if (custom.scenario !== s.id) {
    const r = await api(`/api/card_blank?scenario=${encodeURIComponent(s.id)}`);
    custom.scenario = s.id;
    custom.fields = r.fields;
    custom.stats = null;
    for (const id of ["custom-name", "custom-gender", "custom-age", "custom-brief", "custom-idea"]) $("#" + id).value = "";
    $("#custom-desc").replaceChildren(...r.fields.map((f) => {
      const l = el("label", "wide", f.name);
      const box = el(f.multiline ? "textarea" : "input");
      if (f.multiline) box.rows = 2;
      box.dataset.desc = f.id;
      l.append(box);
      return l;
    }));
    $("#custom-note").textContent = "";
  }
  const cards = await api("/api/cards").catch(() => ({ cards: [] }));
  $("#custom-cards").replaceChildren(...[["", cards.cards.length ? "選擇人物卡…" : "（data\\cards 裡沒有人物卡）"],
    ...cards.cards.map((c) => [c.file, c.name + (c.world ? `（${c.world}）` : "")])]
    .map(([v, t]) => { const o = el("option", null, t); o.value = v; return o; }));
  $("#btn-custom-import").disabled = !cards.cards.length;
  $("#btn-custom-ai").disabled = engineState !== "ready";
  $("#btn-custom-ai").title = engineState === "ready" ? "依上面的方向（可以留空）請 AI 寫名字、簡介與描述；數值一律用世界的初始值"
    : "模型就緒後才能用";
}

function customCard() {
  const age = $("#custom-age").value.trim();
  const card = { name: $("#custom-name").value.trim(), gender: $("#custom-gender").value.trim(),
    brief: $("#custom-brief").value.trim(), desc: {} };
  if (age !== "") card.age = Number(age);
  for (const d of root.querySelectorAll("#custom-desc [data-desc]")) card.desc[d.dataset.desc] = d.value.trim();
  return { ...(custom.stats || {}), ...card };
}

function fillCustomForm(card) {
  $("#custom-name").value = card.name || "";
  $("#custom-gender").value = card.gender || "";
  $("#custom-age").value = card.age ?? "";
  $("#custom-brief").value = card.brief || "";
  for (const d of root.querySelectorAll("#custom-desc [data-desc]")) d.value = (card.desc || {})[d.dataset.desc] || "";
}

async function customAI() {
  const b = $("#btn-custom-ai");
  b.disabled = true;
  $("#custom-note").textContent = "AI 正在想人設…";
  try {
    const r = await api("/api/generate", { kind: "persona", scenario: custom.scenario, idea: $("#custom-idea").value.trim(),
      context: $("#custom-brief").value.trim() });
    const keep = $("#custom-name").value.trim();
    fillCustomForm({ ...r.fields, name: keep || r.fields.name, age: $("#custom-age").value === "" ? undefined : Number($("#custom-age").value) });
    $("#custom-note").textContent = "已填入 AI 草稿，可以直接修改。" + (r.notes?.length ? "（" + r.notes.join("；") + "）" : "");
  } catch (e) {
    $("#custom-note").textContent = e.message;
  } finally {
    b.disabled = engineState !== "ready";
  }
}

async function customImport() {
  const file = $("#custom-cards").value;
  if (!file) return;
  try {
    const r = await api("/api/card_import", { file, scenario: custom.scenario });
    const { attrs, skills, status, ...text } = r.card;
    custom.stats = Object.fromEntries(Object.entries({ attrs, skills, status }).filter(([, v]) => v));
    fillCustomForm(text);
    $("#custom-note").textContent = "已匯入人物卡。" + (r.notes.length ? r.notes.join("；") : "");
  } catch (e) {
    $("#custom-note").textContent = e.message;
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
    const mine = pick.hero === CUSTOM;
    await api("/api/new", { scenario: pick.scenario, protagonist: mine ? "" : pick.hero,
      custom: mine ? customCard() : undefined,
      player_name: mine ? "" : $("#new-player-name").value.trim(),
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
  if (!LB.canLeave()) return;   // 說書人還在寫：遊戲畫面會先確認
  if (!confirm(`存檔並離開 ${LB.APP.name}？`)) return;
  await LB.saver.flushAll().catch(() => {});   // 工坊還沒寫出的修改
  await api("/api/shutdown", {}).catch(() => {});
  document.body.innerHTML = "<p style='padding:40px'>已存檔並結束，可以關閉這個視窗。</p>";
  window.close();
}

function bind() {
  $("#btn-new").onclick = startNew;
  for (const b of root.querySelectorAll("#new-steps button")) b.onclick = () => goStep(b.dataset.step);
  $("#btn-legacy-export").onclick = exportLegacy;
  $("#btn-custom-ai").onclick = customAI;
  $("#btn-custom-import").onclick = customImport;
  $("#btn-guide-skip").onclick = skipGuide;
  // 關掉環境設定後更新首頁的引導（可能剛裝好引擎、下載了模型）
  LB.on("settings-closed", () => { if (LB.current() === "menu" && !$('[data-name="home"]').hidden) fillHome().catch(() => {}); });
}

// 每次回到主選單：進度可能變了（玩了幾回合、開了新局）；從其他畫面的主選單點「開始新局」等，直接打開那一頁
function onShow(opts = {}) {
  refreshCurrent().catch((e) => renderEngine({ state: "error", message: "無法連線：" + e.message }));
  showPanel(opts.panel || "home");
}

function canLeave() {
  return true;
}

bind();
LB.onBeat((r) => renderEngine(r.engine), () => renderEngine({ state: "error", message: "已離線" }));

return { show: onShow, canLeave, showPanel, refreshCurrent, quit };
})();
