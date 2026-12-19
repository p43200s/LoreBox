"use strict";

// 環境設定：主選單與遊戲共用的視窗（#dlg-env）。推論引擎、模型管理、參數設定、遊戲、介面設定。
// 每次修改立即寫入 config.json（文字與數字欄停止輸入約 1 秒後寫入，勾選與下拉選單立即寫入），
// 寫入後 LB.emit("config", env)，遊戲畫面據此立即更新。需要重新載入模型的設定照樣寫入，
// 視窗上方顯示提示條與「立即重載」；下次啟動才生效的設定另有提示。
const Settings = (() => {
const root = document.getElementById("dlg-env");
const dlgImport = document.getElementById("dlg-model-import");
const dlgUrl = document.getElementById("dlg-model-url");
const $ = (sel) => root.querySelector(sel);
const $imp = (sel) => dlgImport.querySelector(sel);
const $url = (sel) => dlgUrl.querySelector(sel);
const { api, el } = LB;

let env = null;     // /api/config：欄位定義與目前值、硬體檔次推薦值、字型、需要重新載入的欄位
let setup = null;   // /api/setup：bin 的狀態、硬體偵測、模型清單、背景工作
let envTab = "engine";
let engineState = null;
const nextStart = new Set();   // 這次執行中改過、下次啟動才生效的欄位名稱
const gb = (n) => (n / 1073741824).toFixed(n >= 1073741824 * 10 ? 1 : 2) + " GB";
const mb = (n) => (n / 1048576).toFixed(0) + " MB";
const size = (n) => (n >= 1073741824 ? gb(n) : mb(n));
const SETUP_TABS = ["engine", "models"];
const TABS = ["narrative", "engine", "models", "params", "game", "ui"];

async function loadEnv() { env = await api("/api/config"); }
async function loadSetup() { setup = await api("/api/setup"); }

async function open(tab) {
  const [, , game] = await Promise.all([loadEnv(), loadSetup(), api("/api/settings", {})]);
  $("#set-debug").checked = game.debug;
  renderAll();
  await renderGameNarration();
  showTab(TABS.includes(tab) ? tab : envTab);
  $("#env-error").hidden = true;
  if (!root.open) root.showModal();
}

function close() {
  saver.flush();
  if (root.open) root.close();
}

function renderAll() {
  renderForm($("#narr-form"), byTab("narrative"));
  renderNarrative();
  renderForm($("#env-form"), byTab("params"));
  renderForm($("#game-form"), byTab("game"));
  renderForm($("#ui-form"), byTab("ui"));
  $("#env-path").textContent = `設定檔：${env.config_path}　模型資料夾：${env.bin_dir}\\models`;
  renderPresets();
  renderEngineTab();
  renderModels();
  renderBanner();
}

function showTab(name) {
  envTab = name;
  for (const b of root.querySelectorAll(".tabs [data-tab]")) b.classList.toggle("active", b.dataset.tab === name);
  for (const p of root.querySelectorAll("[data-tabpane]")) p.hidden = p.dataset.tabpane !== name;
  renderJob();
}

// === 這一局的說書人（0.13.1，原本在遊戲畫面頂列）：只在遊戲中出現，改了立即套用到這一局 ===

async function renderGameNarration() {
  const box = $("#env-narration");
  let n = null;
  if (LB.current() === "game") n = (await api("/api/state").catch(() => null))?.narration;
  box.hidden = !n;
  if (!n) return;
  const sel = $("#nar-preset");
  const base = n.presets.find((p) => p.id === n.base.preset);
  sel.replaceChildren(new Option(`世界原本的設定${base ? `（${base.label}）` : ""}`, n.base.preset),
    ...n.presets.filter((p) => p.id !== n.base.preset).map((p) => new Option(p.label, p.id)));
  sel.value = n.current.preset;
  $("#nar-view").value = n.current.view;
  $("#nar-person").value = n.current.person || "third";
  $("#nar-backstage").checked = !!n.current.backstage;
  $("#nar-backstage").disabled = !n.novel;
  $("#nar-note").textContent = n.novel ? "" : "幕後場景要有 AI 說書人（目前是無 AI 模式或手動轉貼）。";
}

async function saveGameNarration() {
  const values = { preset: $("#nar-preset").value, view: $("#nar-view").value,
    person: $("#nar-person").value, backstage: $("#nar-backstage").checked };
  try {
    LB.emit("view", await api("/api/narration", { values }));
    flashSaved("已套用到這一局");
  } catch (e) {
    $("#env-error").textContent = e.message;
    $("#env-error").hidden = false;
  }
}

// === 欄位表單（依後端的欄位定義產生），每次修改立即寫入 ===

const byTab = (tab) => env.fields.filter((f) => f.tab === tab);
const fieldOf = (key) => env.fields.find((f) => f.key === key);

function fieldInput(f) {
  let input;
  if (f.type === "bool") {
    input = el("input");
    input.type = "checkbox";
    input.checked = !!f.value;
  } else if (f.type === "int") {
    input = el("input");
    input.type = "number";
    Object.assign(input, { min: f.min, max: f.max, step: f.step || 1, value: f.value });
  } else if (f.type === "text") {
    input = el("input");
    Object.assign(input, { type: "text", value: f.value || "", placeholder: f.placeholder || "", spellcheck: false });
  } else {   // choice / model
    input = el("select");
    for (const [v, text] of f.options) {
      const o = el("option", null, text);
      o.value = v;
      o.selected = v === f.value;
      input.append(o);
    }
  }
  input.name = f.key;
  return input;
}

function readField(f, input) {
  if (f.type === "bool") return input.checked;
  if (f.type === "int") return input.value === "" ? null : Number(input.value);
  return input.value;
}

function setField(f, input, v) {
  if (f.type === "bool") input.checked = !!v; else input.value = v;
  const slider = input.closest(".field")?.querySelector("input[type=range]");
  if (slider) slider.value = v;
}

function renderForm(form, fields) {
  const groups = new Map();
  for (const f of fields) {
    if (!groups.has(f.group)) {
      const fs = el("fieldset");
      const lg = el("legend", null, f.group);
      fs.append(lg);
      LB.foldable(lg, `env.${f.tab}.${f.group}`);
      groups.set(f.group, fs);
    }
    const row = el("label", "field");
    row.dataset.key = f.key;
    const name = el("span", null, f.label);
    if (f.note) name.append(" ", LB.info(f.note));
    const input = fieldInput(f);
    const ctl = el("span", "ctl");
    // 介面設定的數字（字型大小）：橫向拉霸＋數字欄，兩者同步
    if (f.type === "int" && f.tab === "ui") {
      const range = el("input");
      Object.assign(range, { type: "range", min: f.min, max: f.max, step: f.step || 1, value: f.value });
      range.setAttribute("aria-label", f.label);
      range.oninput = () => { input.value = range.value; input.dispatchEvent(new Event("input", { bubbles: true })); };
      input.addEventListener("input", () => { range.value = input.value; });
      ctl.append(range);
      row.classList.add("slider");
    }
    ctl.append(input);
    if (f.restart) ctl.append(el("span", "tag", "重載模型後生效"));
    if (f.next_start) ctl.append(el("span", "tag", "下次啟動生效"));
    row.append(name, ctl);
    groups.get(f.group).append(row);
  }
  form.replaceChildren(...groups.values());
  form.oninput = form.onchange = onFieldEdit;
}

// 文字與數字欄：停止輸入 1 秒後寫入；勾選、下拉選單、拉霸放開與離開欄位（change）：立即寫入
const saver = LB.saver(1000);
const pending = {};

function onFieldEdit(e) {
  const row = e.target.closest(".field");
  if (!row) return;
  const f = fieldOf(row.dataset.key);
  const input = row.querySelector(`[name="${CSS.escape(f.key)}"]`);
  const v = readField(f, input);
  if (v === null || (f.type === "int" && !input.checkValidity())) {
    row.classList.add("bad");
    return;
  }
  row.classList.remove("bad");
  if (f.tab === "ui") previewUi();
  if (v === f.value && !(f.key in pending)) return;
  pending[f.key] = v;
  const typing = e.type === "input" && (input.type === "number" || input.type === "text");
  saver.later("config", writePending, typing ? 1000 : 0);
}

async function writePending(opts = {}) {
  const values = { ...pending };
  for (const k of Object.keys(pending)) delete pending[k];
  if (!Object.keys(values).length) return;
  if (!env.params_done && Object.keys(values).some((k) => fieldOf(k)?.tab === "params")) values["setup.params_done"] = true;
  try {
    const r = await api("/api/config", { values }, opts);
    if (opts.keepalive) return;
    env = r;
    for (const k of r.changed) if (fieldOf(k)?.next_start) nextStart.add(fieldOf(k).label);
    $("#env-error").hidden = true;
    for (const row of root.querySelectorAll(".field.bad")) row.classList.remove("bad");
    flashSaved(r.changed.length ? "已儲存" : "");
    // 寫入期間又改了介面設定（還沒寫入）時保留預覽，否則套用寫入後的設定
    if (Object.keys(pending).some((k) => k.startsWith("ui."))) previewUi();
    else { LB.uiPreview = false; LB.applyUi(env.ui, true); }
    renderBanner();
    LB.emit("config", env);
  } catch (e) {
    if (opts.keepalive) return;
    $("#env-error").textContent = e.message;
    $("#env-error").hidden = false;
    for (const k of Object.keys(values)) root.querySelector(`.field[data-key="${CSS.escape(k)}"]`)?.classList.add("bad");
  }
}

function flashSaved(text) {
  const s = $("#env-saved");
  s.textContent = text;
  clearTimeout(flashSaved.t);
  flashSaved.t = setTimeout(() => { s.textContent = ""; }, 2500);
}

// === 提示條：需要重新載入模型／下次啟動才生效 ===

function renderBanner() {
  if (!env) return;
  const e = env.engine;
  const canLoad = !env.offline && !env.external && e.state !== "loading";
  const ready = setup && setup.bin.llama && setup.catalog.some((m) => m.active && m.installed);
  const notLoaded = e.state === "error" && ready;   // 第一次設定好引擎與模型，還沒載入
  const r = $("#env-restart");
  r.hidden = !canLoad || !(env.restart_needed.length || notLoaded);
  $("#env-restart-text").textContent = env.restart_needed.length
    ? `部分參數需重新載入模型才會生效：${env.restart_needed.join("、")}`
    : "推論引擎與模型都準備好了，還沒載入模型。";
  $("#btn-env-reload").textContent = env.restart_needed.length ? "立即重載" : "載入模型";
  const n = $("#env-next");
  n.hidden = !nextStart.size;
  n.textContent = `已修改 ${[...nextStart].join("、")}，下次啟動程式才會生效。`;
  const rb = $("#btn-env-restart");
  rb.disabled = !canLoad;
  rb.title = env.offline ? "離線模式沒有載入模型" : env.external ? "推論伺服器不是本程式啟動的" : "";
}

async function reloadEngine() {
  await saver.flush();
  try {
    await api("/api/engine/restart", {});
    await loadEnv();
    renderBanner();
    renderEngineTab();
  } catch (e) {
    LB.alert(e.message);
  }
}

// 模型重新載入完成（或失敗）時更新提示條與狀態
function onBeat(r) {
  const st = r.engine?.state;
  if (root.open && engineState && st !== engineState) {
    Promise.all([loadEnv(), loadSetup()]).then(() => { renderBanner(); renderEngineTab(); renderModels(); }).catch(() => {});
  }
  engineState = st;
}

// === 推論引擎 ===

function hwText(hw) {
  const g = (hw.gpus || []).map((x) => `${x.name}${x.vram_gb ? `（${x.vram_gb} GB）` : ""}`).join("、") || "沒有偵測到顯示卡";
  const ram = hw.ram_gb ? `、記憶體 ${Math.round(hw.ram_gb)} GB` : "";
  return `偵測到：${g}${ram}`;
}

function renderEngineTab() {
  const b = setup.bin;
  const label = (id) => setup.backends.find((x) => x.id === id)?.label || id;
  const st = el("div", b.llama ? "ok-text" : "bad-text",
    b.llama ? `已安裝 llama.cpp ${b.llama}${b.backend ? `（${label(b.backend)}）` : ""}` : "尚未安裝推論引擎");
  const parts = [st, el("div", "small", `模型狀態：${env.engine.message || env.engine.state}`)];
  if (env.engine.warning) parts.push(el("div", "bad-text", `顯存警告：${env.engine.warning}`));
  $("#engine-status").replaceChildren(...parts);
  const check = $("#btn-llama-check");
  check.textContent = b.llama ? "查詢最新版本並更新" : "下載並安裝";
  check.classList.toggle("primary", !b.llama);
  const rec = setup.hardware.recommend;
  $("#hw-info").textContent = `${hwText(setup.hardware)}。建議：${label(rec.backend)}。${rec.reason}`;

  const box = $("#backend-list");
  const chosen = box.querySelector("input:checked")?.value || b.backend || rec.backend;
  box.replaceChildren(...setup.backends.map((x) => {
    const row = el("label", "choice");
    const r = el("input");
    Object.assign(r, { type: "radio", name: "backend", value: x.id, checked: x.id === chosen });
    r.onchange = () => { $("#btn-llama-install").hidden = true; $("#llama-release").textContent = ""; };
    const body = el("div");
    const title = el("div", "title", x.label);
    if (x.id === rec.backend) title.append(el("span", "badge good", "建議"));
    if (x.id === b.backend) title.append(el("span", "badge", "已安裝"));
    body.append(title, el("div", "small", x.desc));
    row.append(r, body);
    return row;
  }));
}

async function checkLlama() {
  const backend = $("#backend-list input:checked")?.value;
  if (!backend) return;
  const box = $("#llama-release");
  box.textContent = "查詢中…（連線到 api.github.com）";
  $("#btn-llama-install").hidden = true;
  try {
    const rel = await api("/api/setup/llama_check", { backend });
    const total = rel.files.reduce((a, f) => a + f.size, 0);
    box.replaceChildren(el("div", null, `最新版本 ${rel.tag}，共 ${size(total)}：`),
      ...rel.files.map((f) => el("div", "mono", `${f.name}（${size(f.size)}）`)),
      el("div", null, `目前已安裝：${setup.bin.llama || "沒有"}。安裝時會先停掉正在使用這份 llama.cpp 的模型，裝好後自動重新載入。`));
    $("#btn-llama-install").hidden = false;
    $("#btn-llama-install").dataset.backend = backend;
  } catch (e) {
    box.textContent = e.message;
  }
}

function installLlama() {
  const backend = $("#btn-llama-install").dataset.backend;
  $("#btn-llama-install").hidden = true;
  setupAction("/api/setup/llama_install", { backend });
}

// === 模型管理 ===
// 清單＝預設（跟著程式、不能改）＋自訂（data\models_user.json）＋bin\models 裡不在清單上的檔案，
// 依系列分組（可以收合），上方可以篩選、排序、搜尋。加入模型用兩個小視窗；下載進度留在模型清單上方。

const modelView = { show: "all", sort: "rec", q: "", closed: new Set() };

function recommendedPreset(e = env, s = setup) {
  const tier = s?.hardware?.recommend?.tier;
  return e?.presets.find((p) => p.id === tier) || null;
}

const modelSize = (m) => m.size_gb || m.local_gb || 0;

function modelMatches(m) {
  const v = modelView;
  if (v.show === "fit" && !m.fits) return false;
  if (v.show === "installed" && !m.installed) return false;
  if (v.show === "uncensored" && !m.uncensored) return false;
  if (v.show === "user" && m.source === "default") return false;
  const q = v.q.trim().toLowerCase();
  return !q || [m.name, m.desc, m.file, m.family].some((s) => (s || "").toLowerCase().includes(q));
}

function modelCompare(rec) {
  const byName = (a, b) => (a.name || "").localeCompare(b.name || "", "zh-Hant");
  if (modelView.sort === "name") return byName;
  if (modelView.sort === "size") return (a, b) => modelSize(a) - modelSize(b) || byName(a, b);
  // 建議優先：使用中 → 建議（硬體檔次）→ 適合這台電腦 → 其他，同一組內由小到大
  const rank = (m) => (m.active ? 0 : rec.has(m.file) ? 1 : m.fits ? 2 : 3);
  return (a, b) => rank(a) - rank(b) || modelSize(a) - modelSize(b) || byName(a, b);
}

function renderModels() {
  const rec = new Set(recommendedPreset()?.models || []);
  const list = setup.catalog.filter(modelMatches).sort(modelCompare(rec));
  const box = $("#model-list");
  if (!list.length) {
    box.replaceChildren(el("div", "model-empty", setup.catalog.length ? "沒有符合條件的模型。" : "清單是空的。"));
    renderJob();
    return;
  }
  const groups = new Map();   // 群組的順序＝排序後第一筆出現的順序
  for (const m of list) {
    const g = m.family || (m.source === "local" ? "不在清單上的檔案" : "其他");
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(m);
  }
  box.replaceChildren(...[...groups].map(([g, ms]) => {
    const d = el("details", "model-group");
    d.open = !modelView.closed.has(g);
    d.ontoggle = () => (d.open ? modelView.closed.delete(g) : modelView.closed.add(g));
    const s = el("summary", null, g);
    s.append(el("span", "count small", String(ms.length)));
    d.append(s, ...ms.map((m) => modelRow(m, rec)));
    return d;
  }));
  renderJob();
}

function modelRow(m, rec) {
  const row = el("div", "model");
  row.dataset.file = m.file;
  const info = el("div", "info");
  const title = el("div", "title", m.name);
  const badge = (text, cls) => title.append(el("span", "badge" + (cls ? " " + cls : ""), text));
  if (m.active) badge("使用中", "good");
  if (m.loaded) badge("已載入", "good");
  if (rec.has(m.file)) badge("建議", "accent");
  if (m.source === "user") badge("自訂");
  if (m.source === "local") badge("不在清單");
  if (m.path) badge("外部檔案");
  if (m.missing) badge("找不到檔案", "bad");
  const parts = [];
  if (m.desc) parts.push(m.desc);
  if (modelSize(m)) parts.push(`約 ${modelSize(m)} GB`);
  if (m.vram_min) parts.push(`建議顯存 ${m.vram_min} GB 以上`);
  if (!m.installed && m.partial) parts.push(`已下載 ${gb(m.partial)}，可續傳`);
  info.append(title, el("div", "small", parts.join("・")));
  if (m.path) info.append(el("div", "small mono path", m.path));
  else if (m.url && !m.installed) info.append(el("div", "small mono url", m.url));
  const btns = el("div", "acts");
  const add = (text, cls, fn, key) => {
    const b = el("button", cls, text);
    b.type = "button";
    b.dataset.act = key;
    b.onclick = fn;
    btns.append(b);
  };
  // 順序：刪除（紅底，放最左邊，離常用按鈕遠一點）→ 啟用／下載 → 加入清單 → 編輯 → 移出清單
  if (!m.path && (m.installed || m.partial)) add("刪除", "danger", () => deleteModel(m), "delete");
  if (m.installed && !m.active) add("啟用", "primary", () => activateModel(m), "activate");
  if (!m.installed && !m.path && m.url) add(m.partial ? "續傳" : "下載", "primary", () => downloadModel(m), "download");
  if (m.source === "local") add("加入清單", null, () => listLocalModel(row, m), "list");
  if (m.source === "user") add("編輯", null, () => editModel(row, m), "edit");
  if (m.source === "user") add("移出清單", "del", () => removeModel(m), "remove");
  if (m.source === "default" && m.path) add("取消連結", "del", () => removeModel(m), "remove");
  row.append(info, btns);
  return row;
}

function editForm(row, fields, onSave) {
  const form = el("div", "edit");
  const inputs = {};
  const checks = el("div", "checks");
  for (const [key, label, value, type] of fields) {
    const l = el("label", null, type === "check" ? null : label);
    const i = el("input");
    if (type === "check") {
      Object.assign(i, { type: "checkbox", checked: !!value, name: key });
      l.append(i, document.createTextNode(label));
      checks.append(l);
    } else {
      Object.assign(i, { type: "text", value: value ?? "", name: key });
      l.append(i);
      form.append(l);
    }
    inputs[key] = i;
  }
  if (checks.children.length) form.append(checks);
  const btns = el("div", "btns");
  const cancel = el("button", null, "取消");
  cancel.type = "button";
  cancel.onclick = () => renderModels();
  const save = el("button", "primary", "儲存");
  save.type = "button";
  save.onclick = () => {
    const values = {};
    for (const [key, , , type] of fields) values[key] = type === "check" ? inputs[key].checked : inputs[key].value;
    onSave(values);
  };
  btns.append(cancel, save);
  form.append(btns);
  row.replaceChildren(form);
  inputs[fields[0][0]].focus();
  return form;
}

function editModel(row, m) {
  const fields = [["name", "名稱", m.name], ["desc", "簡介", m.desc], ["family", "系列（分組用，例如 Gemma 4）", m.family],
    ["vram_min", "建議顯存（GB，判斷「適合這台電腦」用）", m.vram_min]];
  if (m.url) fields.push(["url", "網址", m.url]);
  fields.push(["uncensored", "無限制版", m.uncensored, "check"], ["thinking", "預設會先思考", m.thinking, "check"]);
  const form = editForm(row, fields, (values) => setupAction("/api/setup/model_edit", { file: m.file, values }));
  if (m.url && (m.installed || m.partial))
    form.insertBefore(el("div", "small", "已下載的模型改了網址，檔名維持不變；要換成另一個檔案請用「從網址加入模型」。"), form.lastChild);
}

function listLocalModel(row, m) {
  editForm(row, [["name", "名稱", m.name], ["desc", "簡介", ""]], (values) =>
    setupAction("/api/setup/model_import", { path: `${setup.bin.path}\\models\\${m.file}`, name: values.name, desc: values.desc, copy: false }));
}

async function downloadModel(m) {
  const left = m.partial ? `（已下載 ${gb(m.partial)}，會從中斷處續傳）` : "";
  const sz = m.size_gb ? `約 ${m.size_gb} GB` : "大小不明";
  if (!(await LB.confirm(`下載「${m.name}」${sz}${left}\n\n${m.url}\n\n存到遊戲資料夾的 bin\\models。確定？`, { ok: "下載" }))) return;
  setupAction("/api/setup/model", { file: m.file });
}

// 啟用後模型要重新載入才生效：提示條會出現「立即重載」
async function activateModel(m) {
  await setupAction("/api/setup/model_activate", { file: m.file });
  await loadEnv();
  renderBanner();
  LB.emit("config", env);
}

async function deleteModel(m) {
  const keep = m.source === "local" ? "" : "\n（只刪除下載的檔案，清單上的項目會保留，之後可以再下載）";
  if (!(await LB.confirm(`刪除模型檔「${m.file}」？${keep}`, { ok: "刪除", danger: true }))) return;
  setupAction("/api/setup/model_delete", { file: m.file });
}

async function removeModel(m) {
  let extra = "";
  if (m.path) extra = "\n不會刪除電腦上的檔案。";
  else if (m.installed) extra = "\n已下載的檔案不會刪除，仍會以「不在清單」顯示。";
  const what = m.source === "default" ? `取消「${m.name}」和 ${m.path} 的連結？` : `把「${m.name}」移出清單？`;
  if (!(await LB.confirm(what + extra, { ok: "移出" }))) return;
  setupAction("/api/setup/model_remove", { file: m.file });
}

function openSub(d, first) {
  d.querySelector(".small[id$='-msg']").textContent = "";
  d.showModal();
  d.querySelector(first).focus();
}

async function addModel() {
  const msg = $url("#add-msg");
  msg.textContent = "查詢檔案大小中…";
  try {
    const r = await api("/api/setup/model_add", { url: $url("#add-url").value, name: $url("#add-name").value, desc: $url("#add-desc").value });
    setup = r;
    for (const id of ["#add-url", "#add-name", "#add-desc"]) $url(id).value = "";
    dlgUrl.close();
    $("#model-msg").textContent = r.warning || "已加入自訂清單，按「下載」開始下載。";
    renderModels();
  } catch (e) {
    msg.textContent = e.message;
  }
}

async function pickModelFile() {
  const b = $imp("#btn-imp-pick");
  const msg = $imp("#imp-msg");
  b.disabled = true;
  msg.textContent = "請在跳出的視窗選擇檔案（視窗可能在瀏覽器後面）…";
  try {
    const r = await api("/api/setup/model_pick", {});
    if (r.path) $imp("#imp-path").value = r.path;
    msg.textContent = "";
  } catch (e) {
    msg.textContent = e.message;
  } finally {
    b.disabled = false;
  }
}

async function importModel() {
  const msg = $imp("#imp-msg");
  const copy = dlgImport.querySelector('input[name="imp-mode"]:checked').value === "copy";
  msg.textContent = copy ? "準備複製…" : "檢查檔案中…";
  try {
    const r = await api("/api/setup/model_import", { path: $imp("#imp-path").value, name: $imp("#imp-name").value, desc: $imp("#imp-desc").value, copy });
    setup = r;
    for (const id of ["#imp-path", "#imp-name", "#imp-desc"]) $imp(id).value = "";
    dlgImport.close();
    $("#model-msg").textContent = r.message || "已加入";
    await loadEnv();
    renderModels();
  } catch (e) {
    msg.textContent = e.message;
  }
}

// === 背景工作（下載、安裝）的進度 ===

function renderJob() {
  const j = setup?.job;
  const box = $("#setup-job");
  box.hidden = !j || !SETUP_TABS.includes(envTab);
  const busy = !!(j && !j.finished);
  for (const b of [$("#btn-llama-install"), $("#btn-llama-check"), $url("#btn-add-model"), $imp("#btn-imp-model")]) b.disabled = busy;
  for (const b of root.querySelectorAll('#model-list button[data-act="download"], #model-list button[data-act="delete"]')) b.disabled = busy;
  if (!j) return;
  box.className = "job" + (j.finished ? (j.ok ? " done" : " failed") : "");
  $("#job-title").textContent = j.title;
  $("#job-status").textContent = j.finished ? (j.ok ? j.status : j.error) : j.status;
  const pct = j.total > 0 ? Math.min(100, (j.done / j.total) * 100) : j.finished && j.ok ? 100 : 0;
  $("#job-bar").style.width = pct.toFixed(1) + "%";
  let detail = j.file ? j.file + "　" : "";
  if (j.total > 0) detail += `${size(j.done)} / ${size(j.total)}（${pct.toFixed(0)}%）`;
  else if (j.done) detail += size(j.done);
  if (!j.finished && j.done) {
    const now = Date.now() / 1000;
    const prev = renderJob.prev;
    if (prev && prev.done <= j.done && now > prev.t) {
      const speed = (j.done - prev.done) / (now - prev.t);
      if (speed > 0) detail += `　${mb(speed)}/s`;
    }
    renderJob.prev = { done: j.done, t: now };
  }
  $("#job-detail").textContent = detail;
  $("#btn-job-cancel").hidden = j.finished;
}

function watchSetup() {
  setInterval(async () => {
    if (!root.open || !setup || !(setup.job && !setup.job.finished)) return;
    setup = await api("/api/setup").catch(() => setup);
    if (setup.job?.finished) {   // 完成：更新已安裝的項目
      await loadEnv();
      renderEngineTab();
      renderModels();
      renderBanner();
    } else renderJob();
  }, 1000);
}

async function setupAction(path, body) {
  try {
    setup = await api(path, body);
    renderEngineTab();
    renderModels();
  } catch (e) {
    LB.alert(e.message);
  }
}

// === 參數設定：依硬體檔次套用推薦值（套用＝把推薦值寫入） ===

function renderPresets() {
  const rec = setup?.hardware?.recommend;
  const recP = recommendedPreset();
  $("#hw-tier").textContent = setup ? `${hwText(setup.hardware)}${recP ? `，建議「${recP.label}」檔次` : ""}。` : "";
  $("#preset-list").replaceChildren(...env.presets.map((p) => {
    const card = el("div", "preset" + (rec && p.id === rec.tier ? " recommended" : ""));
    const head = el("div", "title", p.label);
    if (rec && p.id === rec.tier) head.append(el("span", "badge accent", "建議"));
    const b = el("button", null, "套用");
    b.type = "button";
    b.dataset.preset = p.id;
    b.onclick = () => applyPreset(p);
    card.append(head, el("div", "small", p.desc), b);
    return card;
  }));
}

function applyPreset(p) {
  const form = $("#env-form");
  for (const [key, value] of Object.entries(p.values)) {   // 檔次也帶記憶參數與劇情建議（遊戲分頁的欄位不在這個表單）
    const f = fieldOf(key);
    if (!f) continue;
    if (form.elements[key]) setField(f, form.elements[key], value);
    if (value !== f.value) pending[key] = value;
  }
  if (!env.params_done) pending["setup.params_done"] = true;
  saver.later("config", writePending, 0);
  const names = new Map(setup.catalog.map((m) => [m.file, m]));
  const have = p.models.filter((f) => names.get(f)?.installed);
  let note = `已套用「${p.label}」的推薦值。`;
  if (!p.models.includes(setup.model)) {
    const first = names.get(p.models[0]);
    note += have.length
      ? `建議改用模型「${names.get(have[0]).name}」：到「模型管理」按「啟用」。`
      : `這個檔次建議的模型是「${first ? first.name : p.models[0]}」，可以到「模型管理」下載。`;
  }
  $("#preset-note").textContent = note;
}

// === 介面設定：修改時立即預覽（寫入前心跳不會把畫面改回去） ===

function previewUi() {
  const form = $("#ui-form");
  const get = (k) => readField(fieldOf(k), form.elements[k]);
  const css = Object.fromEntries(env.fonts.map(([id, , stack]) => [id, stack]));
  const zoom = (get("ui.font_size") || 12) / 14;   // 14px 是 CSS 的原始大小
  LB.uiPreview = true;
  LB.applyUi({
    theme: get("ui.theme"),
    vars: { "--font": css[get("ui.font")], "--story-font": css[get("ui.story_font")],
      "--ui-zoom": zoom.toFixed(4), "--story-size": ((get("ui.story_font_size") || 14) / zoom).toFixed(2) + "px" },
  }, true);
}

// === 對外 ===

// === 敘事來源：連線 API 金鑰與用量 ===

function renderNarrative() {
  const n = env.narrative || {};
  $("#api-key-state").textContent = n.key_set ? `已儲存金鑰：${n.key_masked}` : "還沒有儲存金鑰";
  const u = n.usage;
  $("#api-usage").textContent = u && u.calls
    ? `這次執行已用：輸入 ${u.prompt_tokens.toLocaleString()} tokens、輸出 ${u.completion_tokens.toLocaleString()} tokens（${u.calls} 次呼叫）；費用依服務的價格計算`
    : "";
}

async function saveKey(key) {
  try {
    env = await api("/api/narrative/key", { key });
    $("#api-key").value = "";
    renderNarrative();
    renderBanner();
    if (env.notice) {   // 存好了、但引擎正忙還不能換上
      $("#env-error").textContent = env.notice;
      $("#env-error").hidden = false;
    } else {
      flashSaved(key ? "金鑰已儲存" : "金鑰已清除");
    }
  } catch (e) {
    $("#env-error").textContent = e.message;
    $("#env-error").hidden = false;
  }
}

// 主選單首頁的引導需要的資料
async function load() {
  await Promise.all([loadEnv(), loadSetup()]);
  return { env, setup };
}

function bind() {
  LB.decorate(root);
  LB.decorate(dlgImport);
  LB.decorate(dlgUrl);
  for (const b of root.querySelectorAll(".tabs [data-tab]")) b.onclick = () => showTab(b.dataset.tab);
  $("#btn-env-close").onclick = close;
  root.addEventListener("close", () => { saver.flush(); LB.emit("settings-closed"); });
  $("#btn-env-reload").onclick = reloadEngine;
  $("#btn-api-key").onclick = () => { const k = $("#api-key").value.trim(); if (k) saveKey(k); };
  $("#btn-api-key-clear").onclick = async () => { if (await LB.confirm("清除已儲存的 API 金鑰？", { ok: "清除" })) saveKey(""); };
  $("#btn-env-restart").onclick = async () => {
    if (await LB.confirm("重新載入模型需要一些時間，期間無法進行遊戲。確定？", { ok: "重新載入" })) reloadEngine();
  };
  $("#btn-llama-check").onclick = checkLlama;
  $("#btn-llama-install").onclick = installLlama;
  $("#btn-job-cancel").onclick = () => setupAction("/api/setup/cancel", {});
  $("#model-show").onchange = (e) => { modelView.show = e.target.value; renderModels(); };
  $("#model-sort").onchange = (e) => { modelView.sort = e.target.value; renderModels(); };
  $("#model-search").oninput = (e) => { modelView.q = e.target.value; renderModels(); };
  $("#btn-open-import").onclick = () => openSub(dlgImport, "#imp-path");
  $("#btn-open-url").onclick = () => openSub(dlgUrl, "#add-url");
  $imp("#btn-imp-pick").onclick = pickModelFile;
  $imp("#btn-imp-model").onclick = importModel;
  $url("#btn-add-model").onclick = addModel;
  for (const d of [dlgImport, dlgUrl]) {
    for (const b of d.querySelectorAll('button[value="close"]')) b.onclick = () => d.close();
  }
  $("#set-debug").onchange = async (e) => {
    await api("/api/settings", { debug: e.target.checked }).catch((err) => LB.alert(err.message));
    LB.emit("config", env);
  };
  for (const id of ["#nar-preset", "#nar-view", "#nar-person", "#nar-backstage"]) $(id).onchange = () => saveGameNarration();
  $("#btn-layout-reset").onclick = () => { LB.emit("layout-reset"); flashSaved("已還原遊戲版面"); };
  watchSetup();
}

bind();
LB.onBeat(onBeat);

return { open, close, load, hwText, recommendedPreset, isOpen: () => root.open };
})();
