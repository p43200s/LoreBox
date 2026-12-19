"use strict";
// 遊戲畫面：所有遊戲邏輯都在 Python 端，這裡只負責顯示與送出操作。
//
// 互動一律用左鍵：畫面上帶 data-ref 的東西（主角名、地點、人物、物品、環境物、出口、敘事裡畫底線的名稱）
// 點下去跳出選單，列出能對它做的行動（view.actions 中 targets 含這個 ref 的行動），最後一項是「其他……」：
// 選了之後在輸入框寫下想做的事，送出時由規則判為「其他」，說書人依輸入發揮。
// 人物（含主角）的選單另有「詳細資訊…」（檢視與修改）；不在場人物另有「安排出場…」（下一回合到場）。

const Game = (() => {
const root = document.getElementById("scr-game");
const $ = (sel) => root.querySelector(sel);
const { api, el } = LB;

let view = null;      // 最近一次 /api/state 的內容
let busy = false;     // 是否正在生成
let lastMemoryError = "";   // 已經提示過的摘要失敗原因
let pending = null;   // 「其他……」選好的對象：{action, ref, name}

const KIND = { self: "自己", here: "這裡", npc: "在場人物", foe: "敵人", absent: "不在場", item: "隨身物品", object: "環境", exit: "出口" };

// === API ===

// NDJSON 串流：每行一個事件
async function stream(path, body, onEvent) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-LoreBox": "1" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({ error: res.statusText }));
    throw new Error(data.error || res.statusText);
  }
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, i);
      buf = buf.slice(i + 1);
      if (line.trim()) onEvent(JSON.parse(line));
    }
  }
}

// === 可點的東西 ===

const thing = (ref) => view?.things.find((t) => t.ref === ref);

function refNode(tag, ref, text, cls = "") {
  const n = el(tag, "ref " + cls, text);
  n.dataset.ref = ref;
  return n;
}

// 敘事裡出現的名稱（目前可以點的東西）畫底線。長的名稱先比對，避免「伊格尼斯」被「格尼斯」之類的短名稱切開
let nameRe = null;
let nameRef = {};
function buildNames() {
  nameRef = {};
  for (const t of view.things) if (t.name && !(t.name in nameRef)) nameRef[t.name] = t.ref;
  const names = Object.keys(nameRef).filter((n) => n.length >= 2).sort((a, b) => b.length - a.length);
  nameRe = names.length ? new RegExp(names.map((n) => n.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|"), "g") : null;
}

function linkText(text) {
  if (!nameRe) return [document.createTextNode(text)];
  const out = [];
  let last = 0;
  for (const m of text.matchAll(nameRe)) {
    if (m.index > last) out.push(document.createTextNode(text.slice(last, m.index)));
    out.push(refNode("span", nameRef[m[0]], m[0], "inline"));
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(document.createTextNode(text.slice(last)));
  return out;
}

// === 行動選單 ===

function actionsFor(ref) {
  const out = [];
  for (const a of view.actions) {
    if (a.builtin === "other") continue;
    for (const t of a.targets) {
      if (t.ref === ref) out.push({ a, t, label: a.name });
      else if (ref === "self" && t.ref.startsWith("skill:")) out.push({ a, t, label: `${a.name}：${t.name}` });   // 修練
      else if (ref === "here" && t.ref.startsWith("slot:")) out.push({ a, t, label: `${a.name}到${t.name}` });   // 等待到某個時段
    }
  }
  return out;
}

// 行動名稱後面的耗時（0.13.1）：「（耗時：1刻）」；不花時間的不寫
const costText = (a) => (a.cost ? `（耗時：${a.cost}）` : "");

function closeMenu() {
  $("#menu-pop").hidden = true;
}

function openMenu(ref, anchor) {
  const t = thing(ref) || (ref === "self" ? { ref, kind: "self", name: view.player.name } : null);
  const pop = $("#menu-pop");
  pop.replaceChildren();
  if (!t) {
    pop.append(el("div", "pop-head", "（現在不在這裡）"));
  } else {
    const head = el("div", "pop-head");
    head.append(el("b", null, t.name), el("small", null, "　" + (KIND[t.kind] || "") + (t.count > 1 ? ` ×${t.count}` : "")));
    pop.append(head);
    if (t.desc) pop.append(el("div", "pop-desc", t.desc));
    const ready = ["ready", "offline"].includes(view.engine.state) && !busy && !view.ending;
    // 0.13.1：分隔線上面是會占一回合的行動（標出耗時），下面是不花時間的系統功能
    const turnItems = [], sysItems = [];
    const item = (group, label, cls, title, disabled, onclick) => {
      const b = el("button", "pop-item" + (cls ? " " + cls : ""), label);
      b.type = "button";
      b.title = title || "";
      b.disabled = disabled;
      b.onclick = onclick;
      group.push(b);
      return b;
    };
    const list = actionsFor(ref);
    for (const { a, t: target, label } of list) {
      const b = item(turnItems, label + (a.items.length ? "…" : "") + costText(a), "", a.hint, !ready,
        // 組合互動（行動有搭配物品）：從對象的選單點，接著選要用的物品
        () => (a.items.length ? comboMenu(a, { target, anchor }) : act(a, target, label)));
      addChance(b, target);
    }
    if (t.kind === "item") {   // 組合互動：先選物品，再選對象
      const iid = ref.slice(5);
      for (const a of view.actions.filter((x) => x.items.some((i) => i.id === iid))) {
        item(turnItems, `${a.name}…${costText(a)}`, "", (a.hint ? a.hint + "\n" : "") + "接著選擇對象", !ready,
          () => comboMenu(a, { item: a.items.find((i) => i.id === iid), anchor }));
      }
    }
    const cid = cardId(ref);
    if (ref.startsWith("npc:") && tradeOptions(cid).length) {   // 贈送：選一件身上的東西（選了就是這回合的行動）
      const give = tradeOptions(cid)[0].a;
      item(turnItems, "贈送…" + costText(give), "", "把身上的東西送給、交給或還給對方（選一件就當作這一回合的行動）", !ready,
        () => { closeMenu(); openTrade(cid); });
    }
    const other = view.actions.find((a) => a.builtin === "other" && a.targets.some((x) => x.ref === ref));
    if (other) {
      item(turnItems, "其他……", "", "自己寫想做的事（占一回合）", !ready || view.engine.state !== "ready",
        () => { closeMenu(); setPending({ action: other.id, ref, name: t.name }); });
    }
    const offers = (view.offers || []).filter((o) => o.where.includes(ref));
    if (offers.length) {   // 布告欄（地點、環境物）與委託人：查看可以接的委託，不占回合
      item(sysItems, `${ref.startsWith("npc:") ? "委託" : "查看委託"}（${offers.length}）…`, "extra",
        "看看這裡可以接的委託；接下不占回合，下一回合開始時生效", false, () => { closeMenu(); openBoard(ref, t.name); });
    }
    const mate = cid && combatUnit(cid);
    if (mate?.moves?.length) {   // 戰鬥中的同行者：指揮下一回合的招式與對象，不占回合
      item(sysItems, "指揮（下一回合）…", "extra", "指定這個同伴下一回合用的招式與對象；沒指揮時由同伴自己判斷",
        busy || !!view.ending, () => orderMenu(mate, anchor));
      if (mate.order) item(sysItems, "取消指揮", "extra", "", busy || !!view.ending, () => { closeMenu(); orderCancel(mate.id); });
    }
    const npc = ref.startsWith("npc:") && view.npcs.find((n) => n.id === cid);
    if (npc && (npc.temporary || npc.leaving)) {   // 臨時出場的人：下一回合開始時離開，不占回合
      item(sysItems, npc.leaving ? "取消目送離去" : "目送離去", "extra", "讓這個臨時出場的人在下一回合離開（說書人會寫出告別），不占回合",
        busy || !!view.ending, () => { closeMenu(); npc.leaving ? cancelSendOff(cid) : sendOff(cid); });
    }
    if (ref.startsWith("absent:")) {
      const queued = view.summons.some((q) => q.id === cid);
      // 人物卡不允許安排出場時照樣列出但停用，並寫出原因（0.14.1：和右欄未登場角色一致）
      const block = !queued && view.npcs.find((n) => n.id === cid)?.summon_block;
      item(sysItems, queued ? "取消安排出場" : "安排出場…", "extra",
        block ? `不能安排出場：${block}` : "讓這個人物在下一回合來到你身邊（巧遇、救援、偷襲……），不占回合",
        busy || !!view.ending || !!block, () => { closeMenu(); queued ? cancelSummon(cid) : openSummon(cid); });
      if (block) sysItems.push(el("div", "pop-desc", block));
    }
    if (cid) item(sysItems, "詳細資訊…", "extra", "看描述、陣營、數值與關係，也可以修改（不花時間）", false, () => { closeMenu(); openCard(cid); });
    const who = cid && view.npcs.find((n) => n.id === cid);
    if (who && who.known === false) {   // 還不認識的人（0.15.0）：顯示的是稱呼
      item(sysItems, "我知道他的名字了", "extra", "主角已經知道這個人的名字：之後畫面與說書人都用真名（不花時間）",
        busy, () => { closeMenu(); markKnown(cid); });
    }
    // 編輯（0.15.0）：AI 寫錯的物品、地點自己改，不花時間
    const editable = t.kind === "item" ? ["item", ref.slice(5)] : ref === "here" ? ["location", view.location.id]
      : ref.startsWith("exit:") ? ["location", ref.slice(5)] : null;
    if (editable) item(sysItems, "編輯…", "extra", "改名稱、描述" + (t.kind === "item" ? "、數量" : "") + "（只改這一局，不花時間）",
      busy || !!view.ending, () => { closeMenu(); openEdit(...editable); });
    if (!turnItems.length && !offers.length) pop.append(el("div", "pop-desc", "現在沒有能做的事"));
    pop.append(...turnItems);
    if (turnItems.length && sysItems.length) pop.append(el("div", "pop-sep"));
    pop.append(...sysItems);
  }
  pop.hidden = false;
  LB.place(pop, anchor);   // 貼著被點的東西出現，整個留在視窗內
  pop.querySelector("button:not(:disabled)")?.focus();
}

// === 任務、本局新增、交易 ===

const QUEST_ORDER = { active: 0, pending: 1, done: 2, failed: 3 };

function renderQuests(v) {
  const list = [...(v.quests || [])].sort((a, b) => QUEST_ORDER[a.status] - QUEST_ORDER[b.status]);
  root.querySelector('[data-panel="quests"]').hidden = !list.length;
  const active = list.filter((q) => q.status === "active").length;
  $("#quest-info").textContent = list.length ? `進行中 ${active}` : "";
  // 0.13.1：只列名稱與狀態，點了開詳情（委託人、說明、階段、期限、放棄）
  $("#quests").replaceChildren(...list.map((q) => {
    const row = el("button", "quest-row " + q.status);
    row.type = "button";
    row.dataset.quest = q.id;
    row.title = "看任務的詳細內容";
    const note = q.accepting ? "下一回合接下" : q.abandoning ? "下一回合放棄" : q.deadline ? "剩 " + q.deadline : "";
    row.append(el("span", "qname", q.name), el("small", "qnote", note),
      el("span", "badge " + ({ done: "good", failed: "bad" }[q.status] || ""), q.status_label));
    row.onclick = () => openQuest(q.id);
    return row;
  }));
  if ($("#dlg-quest").open) openQuest($("#dlg-quest").dataset.quest, true);
}

function openQuest(id, refresh) {
  const q = (view.quests || []).find((x) => x.id === id);
  const dlg = $("#dlg-quest");
  if (!q) { if (dlg.open) dlg.close(); return; }
  dlg.dataset.quest = id;
  $("#quest-title").textContent = q.name;
  const badge = $("#quest-badge");
  badge.className = "badge " + ({ done: "good", failed: "bad" }[q.status] || "");
  badge.textContent = q.status_label;
  const body = [];
  if (q.giver) body.push(el("p", "small", "委託人：" + q.giver));
  if (q.deadline) body.push(el("p", "small qdeadline", "期限：剩 " + q.deadline));
  if (q.desc) body.push(el("p", null, q.desc));
  if ((q.status === "active" || q.status === "done") && q.stages.length) {
    const ul = el("ul", "qstages");
    for (const st of q.stages) ul.append(el("li", st.done || q.status === "done" ? "done" : "now", st.text));
    body.push(el("h4", null, "階段"), ul);
  }
  if (q.accepting) body.push(el("p", "small", "下一回合開始時接下（送出回合前都可以取消）。"));
  if (q.abandoning) body.push(el("p", "small", "下一回合開始時放棄（送出回合前都可以取消）。"));
  $("#quest-body").replaceChildren(...body);
  const off = busy || !!view.ending;
  const ops = [];
  const btn = (label, title, url, cls = "") => {
    const b = el("button", cls, label);
    b.type = "button";
    b.title = title;
    b.disabled = off;
    b.onclick = () => simple(url, { quest: q.id }).catch((e) => notice(e.message));
    ops.push(b);
  };
  if (q.accepting) btn("取消接下", "不接這個委託了", "/api/quest_accept_cancel");
  else if (q.status === "active") btn(q.abandoning ? "取消放棄" : "放棄任務", "下一回合開始時放棄這個任務",
    q.abandoning ? "/api/quest_abandon_cancel" : "/api/quest_abandon", q.abandoning ? "" : "del");
  const ed = el("button", "", "編輯…");   // 0.15.0：改名稱、描述；新增的任務還能改進度
  ed.type = "button";
  ed.title = "改任務的名稱、描述（說書人或你新增的任務還能改進度）；只改這一局";
  ed.disabled = off;
  ed.onclick = () => openEdit("quest", q.id);
  ops.push(ed);
  $("#quest-ops").replaceChildren(...ops);
  if (!refresh && !dlg.open) openDialog("dlg-quest");
}

function renderCreated(v) {
  const list = v.created || [];
  root.querySelector('[data-panel="created"]').hidden = !list.length;
  $("#created-info").textContent = list.length ? `${list.length} 項` : "";
  $("#created").replaceChildren(...list.map((c) => {
    const row = el("div", "created-row");
    const ref = { character: "npc", item: "item", location: "exit" }[c.kind];
    const t = ref && (thing(`${ref}:${c.id}`) || (c.kind === "character" && thing(`absent:${c.id}`)));
    row.append(t ? refNode("span", t.ref, c.name) : el("span", null, c.name),
      el("small", null, c.kind_label + (c.player ? "・你新增的" : (c.touched ? "・互動過" : "") + (c.reviewed ? "・已檢查" : ""))));
    const b = el("button", "mini del", "移除");
    b.type = "button";
    b.title = "從這一局拿掉（撤回可以還原）";
    b.disabled = busy;
    b.onclick = () => removeCreated(c);
    row.append(b);
    return row;
  }));
}

async function removeCreated(c) {
  if (busy || !(await LB.confirm(`從這一局移除${c.kind_label}「${c.name}」？\n（撤回上一回合可以還原）`, { ok: "移除" }))) return;
  setBusy(true);
  try {
    const r = await api("/api/created_remove", { id: c.id });
    view = r.view;
    renderStory();
    renderSide();
    if (r.removed?.length) notice("已移除：" + r.removed.join("、"));
  } catch (e) {
    notice(e.message);
  } finally {
    setBusy(false);
  }
}

// === 玩家新增人物、物品、地點；編輯物品、地點、任務；認識的人（0.15.0） ===

const ADD_KIND = { character: "角色", item: "物品", location: "地點" };
const EDIT_KIND = { item: "物品", location: "地點", quest: "任務" };
let adding = null;      // 新增對話框：{kind, extra（AI 生成、人物卡匯入帶來的其他欄位：數值、目標、陣營…）, made（AI 生成過的名字）}
let editTarget = null;  // 編輯對話框：/api/edit_info 的內容＋op（任務進度）

const labeled = (text, ctl, cls) => { const l = el("label", cls || null, text); l.append(ctl); return l; };
function box(tag, name, props = {}) {
  const b = el(tag);
  b.name = name;
  Object.assign(b, props);
  return b;
}
function noteOf(id, msg = "", bad = false) {
  const n = $(id);
  n.textContent = msg;
  n.classList.toggle("error", bad);
}

async function openAdd(kind) {
  if (busy || view.ending) return;
  adding = { kind, extra: {}, made: [] };
  $("#add-title").textContent = "新增" + ADD_KIND[kind];
  noteOf("#add-note");
  const body = [labeled("名稱", box("input", "name", { type: "text", maxLength: 20 }))];
  const helpers = [];
  if (kind === "character") {
    let blank, cards;
    try {
      [blank, cards] = await Promise.all([api(`/api/card_blank?scenario=${encodeURIComponent(view.scenario.id)}`),
        api("/api/cards").catch(() => ({ cards: [] }))]);
    } catch (e) {
      return notice(e.message);
    }
    const ai = view.engine.state === "ready";
    const idea = box("input", "idea", { type: "text", placeholder: ai ? "例如：總是在圖書館打瞌睡的學姐（可以留空）" : "模型就緒後才能用" });
    const go = el("button", "mini", "生成");
    Object.assign(go, { type: "button", disabled: !ai, title: "請 AI 寫一張完整的人物卡填進下面的表單（數值照這個世界的範圍），可以再修改" });
    go.onclick = () => addAI(go);
    idea.disabled = !ai;
    idea.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); go.click(); } });
    const pick = box("select", "cardfile");
    for (const [v, t] of [["", cards.cards.length ? "選擇人物卡…" : "（data\\cards 裡沒有人物卡）"],
      ...cards.cards.map((c) => [c.file, c.name + (c.world ? `（${c.world}）` : "")])]) {
      const o = el("option", null, t);
      o.value = v;
      pick.append(o);
    }
    const imp = el("button", "mini", "匯入");
    Object.assign(imp, { type: "button", disabled: !cards.cards.length, title: "用人物卡填好下面的表單（其他世界的人物卡只帶文字）" });
    imp.onclick = () => addCard(pick.value);
    const row = (label, ...xs) => { const r = el("div", "helper"); r.append(el("b", null, label), ...xs); return r; };
    helpers.push(row("AI 一句話", idea, go), row("從人物卡", pick, imp));
    const pair = el("div", "pair");
    pair.append(labeled("性別", box("input", "gender", { type: "text", maxLength: 10 })),
      labeled("年齡", box("input", "age", { type: "number", min: 0, max: 9999 })));
    body.push(pair, labeled("簡介（一句話）", box("input", "brief", { type: "text", maxLength: 60 })));
    for (const f of blank.fields || []) {
      const d = box(f.multiline ? "textarea" : "input", "desc." + f.id, f.multiline ? { rows: 2 } : { type: "text" });
      d.dataset.desc = f.id;
      body.push(labeled(f.name, d));
    }
    const where = box("select", "where");
    for (const [v, t] of [["here", `出現在這裡（${view.location.name}）`], ["away", "不在場（列在未登場角色，可以安排出場）"]]) {
      const o = el("option", null, t);
      o.value = v;
      where.append(o);
    }
    body.push(labeled("出場", where));
  } else {
    body.push(labeled("描述", box("textarea", "desc", { rows: 3, maxLength: 400 })));
    if (kind === "item") body.push(labeled("數量", box("input", "count", { type: "number", min: 1, max: 999, value: 1 })));
    else {
      const io = box("select", "indoor");
      for (const [v, t] of [["", "（不指定）"], ["true", "室內"], ["false", "室外"]]) {
        const o = el("option", null, t);
        o.value = v;
        io.append(o);
      }
      body.push(labeled("室內／室外", io), el("p", "small", `會和目前所在的「${view.location.name}」相連。`));
    }
  }
  $("#add-helpers").replaceChildren(...helpers);
  $("#add-body").replaceChildren(...body);
  openDialog("dlg-add");
  $("#add-body [name=name]").focus();
}

// 人物卡（AI 生成或匯入）填進表單；表單沒有的欄位（數值、目標、陣營…）留在 adding.extra，新增時一起送
function fillAdd(card) {
  const { name, gender, age, brief, desc, ...extra } = card || {};
  adding.extra = extra;
  const b = $("#add-body");
  b.querySelector("[name=name]").value = name || "";
  b.querySelector("[name=gender]").value = gender || "";
  b.querySelector("[name=age]").value = age ?? "";
  b.querySelector("[name=brief]").value = brief || "";
  for (const d of b.querySelectorAll("[data-desc]")) d.value = (desc || {})[d.dataset.desc] || "";
}

async function addAI(btn) {
  btn.disabled = true;
  noteOf("#add-note", "AI 正在寫人物卡…");
  try {
    const r = await api("/api/generate", { kind: "card", scenario: view.scenario.id,
      idea: $("#add-helpers [name=idea]").value.trim(), avoid: adding.made });
    if (r.fields.name) adding.made.push(r.fields.name);
    fillAdd(r.fields);
    noteOf("#add-note", "已填入 AI 草稿，可以直接修改。" + (r.notes?.length ? `（已略過：${r.notes.join("；")}）` : ""));
  } catch (e) {
    noteOf("#add-note", e.message, true);
  } finally {
    btn.disabled = view.engine.state !== "ready";
  }
}

async function addCard(file) {
  if (!file) return noteOf("#add-note", "先選一張人物卡", true);
  try {
    const r = await api("/api/card_import", { file, scenario: view.scenario.id });
    fillAdd(r.card);
    noteOf("#add-note", "已匯入人物卡，可以直接修改。" + (r.notes?.length ? r.notes.join("；") : ""));
  } catch (e) {
    noteOf("#add-note", e.message, true);
  }
}

async function addNow() {
  if (!adding || busy) return;
  const b = $("#add-body");
  const v = (n) => (b.querySelector(`[name="${n}"]`)?.value ?? "").trim();
  if (!v("name")) return noteOf("#add-note", "名稱不能空白", true);
  let req;
  if (adding.kind === "character") {
    const card = { ...adding.extra, name: v("name") };
    for (const k of ["gender", "brief"]) if (v(k)) card[k] = v(k);
    if (v("age") !== "") card.age = Number(v("age"));
    const desc = {};
    for (const d of b.querySelectorAll("[data-desc]")) if (d.value.trim()) desc[d.dataset.desc] = d.value.trim();
    if (Object.keys(desc).length) card.desc = desc;
    req = { kind: "character", card, fields: { where: v("where") } };
  } else if (adding.kind === "item") {
    const count = Number(v("count") || 1);
    if (!Number.isInteger(count) || count < 1 || count > 999) return noteOf("#add-note", "數量必須是 1～999 的整數", true);
    req = { kind: "item", fields: { name: v("name"), desc: v("desc"), count } };
  } else {
    const fields = { name: v("name"), desc: v("desc") };
    if (v("indoor")) fields.indoor = v("indoor") === "true";
    req = { kind: "location", fields };
  }
  setBusy(true);
  try {
    const r = await api("/api/entity_add", req);
    view = r.view;
    $("#dlg-add").close();
    buildNames();
    renderStory();
    renderSide();
    notice(`已新增${ADD_KIND[adding.kind]}「${r.created.name}」` + (adding.kind === "character"
      ? "。想帶回工坊：點名字開「詳細資訊」→「匯出人物卡」，或用「另存為新世界」" : ""));
    if ($("#dlg-map").open) openMap();
  } catch (e) {
    noteOf("#add-note", e.message, true);
  } finally {
    setBusy(false);
  }
}

async function openEdit(kind, id) {
  if (busy || view.ending) return;
  let info;
  try {
    info = await api(`/api/edit_info?kind=${kind}&id=${encodeURIComponent(id)}`);
  } catch (e) {
    return notice(e.message);
  }
  editTarget = { ...info, op: "" };
  $("#edit-title").textContent = `編輯${EDIT_KIND[kind]}：${info.name}`;
  noteOf("#edit-note");
  const nodes = [labeled("名稱（清空＝恢復原本的）", box("input", "name", { type: "text", maxLength: 20, value: info.name })),
    labeled("描述（清空＝恢復原本的）", box("textarea", "desc", { rows: 4, maxLength: 400, value: info.desc }))];
  if (kind === "item") nodes.push(labeled("身上的數量（0＝拿掉；撤回時一起還原）", box("input", "count", { type: "number", min: 0, max: 999, value: info.count })));
  if (info.exits) {
    const checks = el("div", "checks");
    for (const [lid, name] of info.options) {
      const c = box("input", "exit", { type: "checkbox", value: lid, checked: info.exits.includes(lid) });
      const l = el("label");
      l.append(c, name);
      checks.append(l);
    }
    nodes.push(el("h4", null, "相連的地點"), el("p", "small", "出口一律雙向，至少要連著一個地方；只列去過的地點。"), checks);
  }
  if (kind === "quest" && info.made && info.status === "active") {
    const ops = el("div", "qops");
    for (const [op, label, title] of [["next", "進到下一個階段", "目前的階段當作完成（最後一個階段時就是完成任務）"],
      ["done", "完成任務", "直接當作完成（照任務的獎勵與後續）"], ["fail", "任務失敗", "直接當作失敗"]]) {
      const b = el("button", "mini" + (op === "fail" ? " del" : ""), label);
      Object.assign(b, { type: "button", title });
      b.dataset.op = op;
      b.onclick = () => {
        editTarget.op = editTarget.op === op ? "" : op;
        for (const x of ops.children) x.classList.toggle("on", x.dataset.op === editTarget.op);
      };
      ops.append(b);
    }
    nodes.push(el("h4", null, "進度"), el("p", "small", `目前在第 ${Math.min(info.stage + 1, info.stages)}／${info.stages} 階段。選一個，按「儲存」才生效（撤回時一起還原）。`), ops);
  } else if (!info.made && kind !== "item") {
    nodes.push(el("p", "small", `世界原本就有的${EDIT_KIND[kind]}只能改名稱與描述；說書人或你新增的還能改${kind === "location" ? "相連的地點" : "進度"}。`));
  }
  $("#edit-body").replaceChildren(...nodes);
  openDialog("dlg-edit");
  $("#edit-body [name=name]").focus();
}

async function editNow() {
  const t = editTarget;
  if (!t || busy) return;
  const b = $("#edit-body");
  const values = {};
  const name = b.querySelector("[name=name]").value.trim(), desc = b.querySelector("[name=desc]").value.trim();
  if (name !== t.name) values.name = name;
  if (desc !== t.desc) values.desc = desc;
  if (t.kind === "item") {
    const c = Number(b.querySelector("[name=count]").value);
    if (c !== t.count) {
      if (!Number.isInteger(c) || c < 0 || c > 999) return noteOf("#edit-note", "數量必須是 0～999 的整數", true);
      values.count = c;
    }
  }
  if (t.exits) {
    const on = [...b.querySelectorAll("[name=exit]:checked")].map((x) => x.value);
    if ([...on].sort().join("|") !== [...t.exits].sort().join("|")) {
      if (!on.length) return noteOf("#edit-note", "至少要連著一個地方，不然到不了", true);
      values.exits = on;
    }
  }
  if (t.op) values.quest_op = t.op;
  if (!Object.keys(values).length) return $("#dlg-edit").close();
  setBusy(true);
  try {
    view = await api("/api/edit", { kind: t.kind, id: t.id, values });
    $("#dlg-edit").close();
    buildNames();
    renderStory();
    renderSide();
    if ($("#dlg-map").open) openMap();
  } catch (e) {
    noteOf("#edit-note", e.message, true);
  } finally {
    setBusy(false);
  }
}

// 主角知道這個人的名字了（手動標記）：之後畫面與說書人都用真名
async function markKnown(cid) {
  await simple("/api/known", { id: cid });
  if ($("#dlg-card").open && card?.id === cid) openCard(cid);
}

// 側欄與故事裡屬於「本局新增」的名稱加上「新」標記
function markNew() {
  const ids = new Set((view.created || []).map((c) => c.id));
  for (const n of root.querySelectorAll("#col-left [data-ref], #col-right [data-ref], #story [data-ref]")) {
    const id = n.dataset.ref.slice(n.dataset.ref.indexOf(":") + 1);
    n.classList.toggle("is-new", ids.has(id));
  }
}

function renderDrops(v) {
  const box = $("#here-drops");
  box.hidden = !v.drops?.length;
  box.textContent = v.drops?.length ? "留在這裡的東西：" + v.drops.map((d) => d.name + (d.count > 1 ? `×${d.count}` : "")).join("、")
    + "（點地點名稱「搜刮」）" : "";
}

// 0.14.0 拿掉買賣、索取、偷竊（東西換手改由說書人寫、回合後整理提議、程式檢查後套用），只剩贈送
const TRADE_KINDS = [["give", "贈送"]];

// 贈送的對象 offer:<人物>.<物品>：屬於這個人物的選項
function tradeOptions(cid) {
  const out = [];
  for (const [b, label] of TRADE_KINDS) {
    const a = view.actions.find((x) => x.builtin === b);
    const ts = a ? a.targets.filter((t) => t.ref.slice(t.ref.indexOf(":") + 1).split(".")[0] === cid) : [];
    if (ts.length) out.push({ a, label, targets: ts });
  }
  return out;
}

function openTrade(cid) {
  const n = view.npcs.find((x) => x.id === cid);
  const groups = tradeOptions(cid);
  $("#trade-title").replaceChildren(`贈送給${n ? n.name : cid}`, " ", LB.info("選一件就當作這一回合的行動送出。買賣、付錢、討要直接打字，說書人寫完後程式會照劇情調整雙方的物品。"));
  const ready = ["ready", "offline"].includes(view.engine.state) && !busy && !view.ending;
  $("#trade-body").replaceChildren(...(groups.length ? groups.map(({ a, label, targets }) => {
    const sec = el("section", "trade-sec");
    const h = el("h4", null, label);
    if (a.hint) h.title = a.hint;
    sec.append(h);
    const list = el("div", "trade-list");
    for (const t of targets) {
      const b = el("button", "trade-opt", t.name);
      b.type = "button";
      b.disabled = !ready;
      addChance(b, t);
      b.onclick = () => { $("#dlg-trade").close(); act(a, t, `${a.name}：${t.name}`); };
      list.append(b);
    }
    sec.append(list);
    return sec;
  }) : [el("p", "small", "身上沒有可以送的東西。")]));
  $("#dlg-trade").showModal();
}

// === 節列表、另存為新世界 ===

const ACTION_TEXT = { keep: "留下", drop: "刪除", merge: "併入" };

// 記憶面板空白時的同一句話（0.13.1）；why 放在滑鼠提示
function memEmpty(tag, why = "") {
  const n = el(tag, "mempty", "（尚無）");
  if (why) n.title = why;
  return n;
}

function renderSections(m) {
  const list = m.sections || [];
  $("#sections-info").textContent = list.length ? `${list.length} 節` : "";
  $("#sections").replaceChildren(...(list.length ? list.slice().reverse().map((s) => {
    const d = el("details", "section-item");
    const sum = el("summary", null, s.title);
    sum.append(el("small", null, `　第 ${s.from}～${s.to - 1} 回合`));
    d.append(sum);
    if (s.text) d.append(el("div", "pre small", s.text));
    if (s.created.length) {
      d.append(el("div", "small sec-review", "節檢查：" + s.created.map((c) =>
        `${ACTION_TEXT[c.action] || c.action}「${c.name}」` + (c.action === "merge" && c.into ? `→${c.into}` : "")).join("、")));
    } else if (s.reviewed && !s.applied) d.append(el("div", "small sec-review", "節檢查：下一回合開始時套用"));
    if (s.errors.length) {
      const ul = el("ul", "small sec-errors");
      for (const e of s.errors) ul.append(el("li", null, e));
      d.append(el("div", "small", "和系統狀態對不上的地方（已在摘要裡更正）："), ul);
    }
    const b = el("button", "mini", "跳到正文");
    b.type = "button";
    b.onclick = () => jumpToTurn(s.from);
    d.append(b);
    return d;
  }) : [memEmpty("div", "回合數還沒超過原文視窗")]));
}

// 線索簿（0.13.0）：故事裡出現過的伏筆；還沒解開的在上面，收尾的劃線
const HOOK_STAGE = { planted: "", growing: "漸漸明朗", reveal: "即將揭曉" };
function renderHooks(v) {
  const list = [...(v.hooks || [])].sort((a, b) => (a.done - b.done) || (b.turn - a.turn));
  const open = list.filter((h) => !h.done).length;
  $("#hooks-info").textContent = list.length ? `未解 ${open}` : "";
  $("#hooks").replaceChildren(...(list.length ? list.map((h) => {
    const li = el("li", h.done ? "done" : null, h.text);
    if (!h.done && HOOK_STAGE[h.stage]) li.append(el("small", null, `　${HOOK_STAGE[h.stage]}`));
    li.title = `第 ${h.turn} 回合出現`;
    return li;
  }) : [memEmpty("li")]));
}

// 捲到某一回合；還沒載入時先往前載入
async function jumpToTurn(n) {
  const story = $("#story");
  for (;;) {
    const node = story.querySelector(`.turn[data-turn="${n}"]`);
    if (node) {
      node.scrollIntoView({ block: "start" });
      node.classList.add("flash");
      setTimeout(() => node.classList.remove("flash"), 1500);
      return;
    }
    const older = story.querySelector(".older-turns");
    if (!older || older.disabled) return;
    if (!(await loadOlder(older, Number(older.dataset.before)))) return;
  }
}

// 委託（0.13.0）：ref 是布告欄（here、object:…）或委託人（npc:…）；null 是這裡所有接得到的委託
let boardRef = null, boardName = "";
function openBoard(ref, name) {
  boardRef = ref;
  boardName = name || "";
  drawBoard();
  openDialog("dlg-board");
}

function drawBoard() {
  const list = (view.offers || []).filter((o) => !boardRef || o.where.includes(boardRef));
  $("#board-title").textContent = boardRef ? `委託：${boardName}` : "這裡可以接的委託";
  const off = busy || !!view.ending;
  $("#board-list").replaceChildren(...(list.length ? list.map((o) => {
    const box = el("div", "quest pending");
    const head = el("div", "qhead");
    head.append(el("b", null, o.name));
    if (o.accepting) head.append(el("span", "badge", "接下中"));
    box.append(head);
    if (o.giver) box.append(el("div", "small", "委託人：" + o.giver));
    if (o.desc) box.append(el("div", "small", o.desc));
    const b = el("button", "mini", o.accepting ? "取消接下" : "接下");
    b.type = "button";
    b.title = o.accepting ? "不接這個委託了" : "下一回合開始時接下，不占回合";
    b.disabled = off;
    b.onclick = async () => {
      await simple(o.accepting ? "/api/quest_accept_cancel" : "/api/quest_accept", { quest: o.id });
      if ($("#dlg-board").open) drawBoard();
    };
    box.append(b);
    return box;
  }) : [el("div", "small", "（現在沒有可以接的委託）")]));
}

// 路線圖（0.13.0）：和工坊的連接圖用同一套排版（web_layout.js 的 autoLayout），只畫去過的與相鄰的地點
let mapData = null;
async function openMap() {
  mapData = await api("/api/map");
  drawMap();
  openDialog("dlg-map");
}

function mapActions(n) {
  const acts = $("#map-acts");
  acts.replaceChildren();
  const ready = ["ready", "offline"].includes(view.engine.state) && !busy && !view.ending;
  const add = (label, title, fn, cls) => {
    const b = el("button", cls || "", label);
    b.type = "button";
    b.title = title || "";
    b.disabled = !ready;
    b.onclick = () => { $("#dlg-map").close(); fn(); };
    acts.append(b);
  };
  const edit = () => {   // 編輯（0.15.0）：不花時間，所有地點都可以改名稱與描述
    const b = el("button", "", "編輯…");
    b.type = "button";
    b.title = "改這個地點的名稱、描述（新增的地點還能改相連的地點）；只改這一局";
    b.disabled = busy || !!view.ending;
    b.onclick = () => openEdit("location", n.id);
    acts.append(b);
  };
  if (n.here) { $("#map-info").textContent = `你在「${n.name}」。`; edit(); return; }
  const ref = `exit:${n.id}`;
  const direct = actionsFor(ref);
  const route = (view.routes || []).find((r) => r.id === n.id);
  if (direct.length) {
    $("#map-info").textContent = `「${n.name}」就在旁邊。`;
    for (const { a, t, label } of direct) add(label, a.hint, () => act(a, t, label), "primary");
    const other = view.actions.find((a) => a.builtin === "other" && a.targets.some((x) => x.ref === ref));
    if (other && view.engine.state === "ready")
      add("其他……", "自己寫想做的事", () => setPending({ action: other.id, ref, name: n.name }));
  } else if (route) {
    $("#map-info").textContent = `「${n.name}」：${route.hops} 站` + (route.via.length ? `，經過 ${route.via.join("→")}` : "")
      + (route.took ? `，${route.took}` : "") + "。路上發生事情、遇到敵人就會停在那一站。";
    add("前往", "一回合沿最快的路線走過去", () => submit({ action: route.action, target: route.first, goal: route.id, label: `前往：${route.name}` }), "primary");
  } else {
    $("#map-info").textContent = `「${n.name}」現在到不了${n.visited ? "" : "（還沒去過）"}。`;
  }
  edit();
}

function drawMap() {
  const m = mapData;
  const ids = Array.from({ length: m.graph.n }, (_, i) => i);
  const full = autoLayout(ids, m.graph.edges.map(([a, b]) => ({ a, b })), { ...m.graph.pos });
  const byId = Object.fromEntries(m.nodes.map((n) => [n.id, n]));
  // 只畫一部分地點時位置撐開（最多 2.5 倍），字的大小不變
  const raw = m.nodes.map((n) => full[n.i]);
  const sx = Math.max(Math.max(...raw.map((p) => p[0])) - Math.min(...raw.map((p) => p[0])), 1);
  const sy = Math.max(Math.max(...raw.map((p) => p[1])) - Math.min(...raw.map((p) => p[1])), 1);
  const k = Math.min(2.5, Math.max(1, Math.min(480 / sx, 260 / sy)));
  const pos = {};
  for (const n of m.nodes) pos[n.i] = [full[n.i][0] * k, full[n.i][1] * k];
  const pts = m.nodes.map((n) => pos[n.i]);
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  // 地點少時不要放大到字很大：畫布至少 640×380，圖放在中間
  const pad = 80, W = Math.max(Math.max(...xs) - Math.min(...xs) + 2 * pad, 640);
  const H = Math.max(Math.max(...ys) - Math.min(...ys) + 2 * pad, 380);
  const x0 = (Math.max(...xs) + Math.min(...xs)) / 2 - W / 2, y0 = (Math.max(...ys) + Math.min(...ys)) / 2 - H / 2;
  const NS = "http://www.w3.org/2000/svg";
  const mk = (tag, attrs) => { const x = document.createElementNS(NS, tag); for (const k in attrs) x.setAttribute(k, attrs[k]); return x; };
  const svg = mk("svg", { viewBox: `${x0} ${y0} ${W} ${H}`, class: "routemap" });
  const defs = mk("defs", {});
  const mark = mk("marker", { id: "rm-arrow", viewBox: "0 0 10 10", refX: "24", refY: "5", markerWidth: "7", markerHeight: "7", orient: "auto" });
  mark.append(mk("path", { d: "M0,0 L10,5 L0,10 z", class: "rm-head" }));
  defs.append(mark);
  svg.append(defs);
  const at = (id) => pos[byId[id].i];
  for (const e of m.edges) {
    const [x1, y1] = at(e.a), [x2, y2] = at(e.b);
    const attrs = { x1, y1, x2, y2, class: "rm-edge" + (e.open || e.back_open ? "" : " closed") };
    if (e.oneway) attrs["marker-end"] = "url(#rm-arrow)";
    const line = mk("line", attrs);
    line.append(mk("title", {}));
    line.firstChild.textContent = `${byId[e.a].name} ${e.oneway ? "→" : "↔"} ${byId[e.b].name}${e.label ? "：" + e.label : ""}`
      + (e.open || e.back_open ? "" : "（現在走不通）");
    svg.append(line);
    if (e.label) {
      const t = mk("text", { x: (x1 + x2) / 2, y: (y1 + y2) / 2 - 4, "text-anchor": "middle", class: "rm-cost" });
      t.textContent = e.label;
      svg.append(t);
    }
  }
  for (const n of m.nodes) {
    const [x, y] = pos[n.i];
    const reach = n.here || actionsFor(`exit:${n.id}`).length || (view.routes || []).some((r) => r.id === n.id);
    const grp = mk("g", { class: "rm-node" + (n.here ? " here" : "") + (n.visited ? "" : " unknown") + (reach ? "" : " far"),
                          transform: `translate(${x},${y})`, "data-loc": n.id, tabindex: "0" });
    grp.append(mk("circle", { r: n.here ? 16 : 12 }));
    const t = mk("text", { y: n.here ? 32 : 28, "text-anchor": "middle" });
    t.textContent = n.name;
    grp.append(t);
    const pick = () => {
      for (const g of svg.querySelectorAll(".rm-node.sel")) g.classList.remove("sel");
      grp.classList.add("sel");
      mapActions(n);
    };
    grp.addEventListener("click", pick);
    grp.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } });
    svg.append(grp);
  }
  $("#map-box").replaceChildren(svg);
  $("#map-acts").replaceChildren();
  $("#map-info").textContent = "點一下地點選擇前往。";
}

// 人際關係圖（0.12.0）
let relGraph = null;
async function openRelGraph() {
  relGraph = await api("/api/relations_graph");
  drawRelGraph();
  openDialog("dlg-relgraph");
}

// 點人物或線：在旁邊開一個浮動框，一條關係一行（0.14.1；以前全擠在標題列右上角的一行字裡）
function relPop(anchor, title, sub, rows) {
  const dlg = $("#dlg-relgraph");
  let pop = dlg.querySelector(".rg-pop");
  if (!pop) {
    pop = el("div", "rg-pop");
    pop.addEventListener("click", (e) => e.stopPropagation());
    dlg.append(pop);
    dlg.addEventListener("click", () => { pop.hidden = true; });
    dlg.addEventListener("close", () => { pop.hidden = true; });
  }
  const head = el("div", "rg-pop-title", title);
  if (sub) head.append(el("small", null, "　" + sub));
  const list = el("div", "rg-pop-list");
  for (const r of rows.length ? rows : [{ text: "（沒有記錄的關係）" }]) {
    const line = el("div", "rg-pop-row" + (r.k ? " rg-" + r.k : ""));
    if (r.who) line.append(el("b", null, r.who + "："));
    line.append(r.text);
    if (r.stance) line.append(el("span", "rg-stance", r.stance));
    list.append(line);
  }
  pop.replaceChildren(head, list);
  pop.hidden = false;
  LB.place(pop, anchor);
}

function drawRelGraph() {
  const g = relGraph;
  const old = $("#dlg-relgraph .rg-pop");
  if (old) old.hidden = true;
  const onlyHere = $("#relgraph-here").checked;
  const nodes = g.nodes.filter((n) => n.player || !onlyHere || n.present).filter((n) => n.player || !n.minor || n.present);
  const ids = new Set(nodes.map((n) => n.id));
  const W = 640, H = 460, cx = W / 2, cy = H / 2, R = Math.min(W, H) / 2 - 50;
  const pos = {};
  const others = nodes.filter((n) => !n.player);
  others.forEach((n, i) => {
    const a = (i / Math.max(1, others.length)) * Math.PI * 2 - Math.PI / 2;
    pos[n.id] = [cx + R * Math.cos(a), cy + R * Math.sin(a)];
  });
  nodes.filter((n) => n.player).forEach((n) => { pos[n.id] = [cx, cy]; });
  const NS = "http://www.w3.org/2000/svg";
  const mk = (tag, attrs) => { const x = document.createElementNS(NS, tag); for (const k in attrs) x.setAttribute(k, attrs[k]); return x; };
  const svg = mk("svg", { viewBox: `0 0 ${W} ${H}`, class: "relgraph" });
  const defs = mk("defs", {});
  for (const k of ["good", "bad", "mid"]) {
    const m = mk("marker", { id: `rg-arrow-${k}`, viewBox: "0 0 10 10", refX: "22", refY: "5", markerWidth: "6", markerHeight: "6", orient: "auto" });
    m.append(mk("path", { d: "M0,0 L10,5 L0,10 z", class: `rg-${k}` }));
    defs.append(m);
  }
  svg.append(defs);
  const info = $("#relgraph-info");
  const name = (id) => g.nodes.find((n) => n.id === id)?.name || id;
  // 兩人之間只畫一條線（雙向的關係合在一起）：有一方敵對就是紅色，否則有盟友是綠色；點線看兩個方向的關係
  const byPair = new Map();
  for (const e of g.edges) {
    if (!ids.has(e.from) || !ids.has(e.to)) continue;
    const key = [e.from, e.to].sort().join(">");
    if (!byPair.has(key)) byPair.set(key, []);
    byPair.get(key).push(e);
  }
  for (const list of byPair.values()) {
    const [x1, y1] = pos[list[0].from], [x2, y2] = pos[list[0].to];
    const k = list.some((e) => e.stance === "敵對") ? "bad" : list.some((e) => e.stance === "盟友") ? "good" : "mid";
    const attrs = { x1, y1, x2, y2, class: `rg-edge rg-${k}` };
    if (list.length === 1) attrs["marker-end"] = `url(#rg-arrow-${k})`;   // 只有單向的關係才畫箭頭
    const line = mk("line", attrs);
    const text = list.map((e) => `${name(e.from)} → ${name(e.to)}：${e.text || "（沒有特別的關係）"}・${e.stance}${e.conflicted ? "（立場矛盾）" : ""}`).join("；");
    line.append(mk("title", {}));
    line.firstChild.textContent = text;
    line.addEventListener("click", (ev) => {
      ev.stopPropagation();
      relPop(line, list.map((e) => name(e.from)).concat(name(list[0].to)).filter((x, i, a) => a.indexOf(x) === i).join(" ⇄ "), "",
        list.map((e) => ({ who: `${name(e.from)} → ${name(e.to)}`, text: e.text || "（沒有特別的關係）",
          stance: e.stance + (e.conflicted ? "・立場矛盾" : ""), k: e.stance === "敵對" ? "bad" : e.stance === "盟友" ? "good" : "" })));
    });
    svg.append(line);
  }
  for (const n of nodes) {
    const [x, y] = pos[n.id];
    const grp = mk("g", { class: "rg-node" + (n.player ? " player" : "") + (n.present ? "" : " away"), transform: `translate(${x},${y})`, "data-id": n.id });
    grp.append(mk("circle", { r: n.player ? 24 : 18 }));
    const t = mk("text", { y: n.player ? 40 : 34, "text-anchor": "middle" });
    t.textContent = n.name;
    grp.append(t);
    grp.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const rows = g.edges.filter((e) => e.from === n.id || e.to === n.id)
        .map((e) => ({ who: `${name(e.from)} → ${name(e.to)}`, text: e.text || "（沒有特別的關係）",
          stance: e.stance + (e.conflicted ? "・立場矛盾" : ""), k: e.stance === "敵對" ? "bad" : e.stance === "盟友" ? "good" : "" }));
      relPop(grp, n.name, [n.factions.map((f) => f.name).join("、"), n.present ? "" : "不在場"].filter(Boolean).join("・"), rows);
    });
    svg.append(grp);
  }
  const fac = g.stances.map((s) => `${g.factions.find((f) => f.id === s.a)?.name}—${g.factions.find((f) => f.id === s.b)?.name}：${s.stance}`);
  info.textContent = fac.length ? "陣營之間：" + fac.join("；") : "點一下人物或線看關係。";
  $("#relgraph-box").replaceChildren(svg);
}

function openSaveWorld() {
  if (!view) return;
  const list = view.created || [];
  $("#saveworld-list").replaceChildren(list.length
    ? el("div", null, "會帶入的新事物：" + list.map((c) => `${c.kind_label}「${c.name}」`).join("、"))
    : el("div", null, "這一局還沒有 AI 新增的事物，新世界會和原世界一樣。"));
  $("#saveworld-name").value = `${view.scenario.world_name}冒險紀錄`;
  $("#saveworld-result").textContent = "";
  $("#saveworld-ok").disabled = false;
  $("#dlg-saveworld").showModal();
  $("#saveworld-name").select();
}

async function saveWorld() {
  const name = $("#saveworld-name").value.trim();
  if (!name) { $("#saveworld-result").textContent = "請輸入新世界的名稱"; return; }
  $("#saveworld-ok").disabled = true;
  try {
    const r = await api("/api/save_as_world", { name });
    $("#saveworld-result").textContent = `已另存成新世界「${r.world}」，可以在工坊或開始新局時找到。`;
  } catch (e) {
    $("#saveworld-result").textContent = e.message;
    $("#saveworld-ok").disabled = false;
  }
}

// === 輸入模式、手動拋接 ===

const MODE_KEY = "lorebox.inputMode";
const MODE_HINT = { act: "輸入你的行動（Enter 送出，Shift+Enter 換行）", say: "輸入主角要說的話（Enter 送出）",
  narrate: "直接寫一段故事走向，說書人照著寫下去（Enter 送出）" };
let inputMode = ["act", "say", "narrate"].includes(localStorage.getItem(MODE_KEY)) ? localStorage.getItem(MODE_KEY) : "act";

function setInputMode(m) {
  inputMode = m;
  localStorage.setItem(MODE_KEY, m);
  for (const b of root.querySelectorAll("#input-mode button")) b.classList.toggle("on", b.dataset.mode === m);
  updateButtons();
}

function modeHint() {
  if (inputMode === "say" && view?.focus.length) return `對${view.focus.join("、")}說的話（Enter 送出）`;
  return MODE_HINT[inputMode];
}

let relayId = "";   // 正在等待貼回的 Prompt

function showRelay(ev) {
  relayId = ev.id;
  $("#relay-prompt").value = ev.prompt;
  $("#relay-kind").textContent = ev.full ? "完整版（世界設定、前情與這一回合）" : "只有這一回合（接著上一則對話）";
  $("#relay-kind").className = "badge " + (ev.full ? "accent" : "");
  $("#relay-reply").value = "";
  $("#relay-error").textContent = "";
  $("#relay-copy").textContent = "複製";
  if (!$("#dlg-relay").open) $("#dlg-relay").showModal();
  $("#relay-copy").focus();
}

function closeRelay() {
  relayId = "";
  if ($("#dlg-relay").open) $("#dlg-relay").close();
}

async function copyRelay() {
  const t = $("#relay-prompt");
  try {
    await navigator.clipboard.writeText(t.value);
  } catch {   // 沒有剪貼簿權限時改用選取＋複製
    t.select();
    document.execCommand("copy");
  }
  $("#relay-copy").textContent = "已複製 ✓";
  $("#relay-reply").focus();
}

async function sendRelay() {
  const text = $("#relay-reply").value.trim();
  if (!text) { $("#relay-error").textContent = "請貼上網頁版 AI 的回應"; return; }
  try {
    await api("/api/relay", { text, id: relayId });   // 換成完整版重送後，舊 Prompt 的回應會被拒絕
    closeRelay();
  } catch (e) {
    $("#relay-error").textContent = e.message;
  }
}

async function resetRelay() {
  try {
    await api("/api/relay_reset", {});
    $("#relay-error").textContent = relayId ? "" : "下一回合會送完整版。";
  } catch (e) {
    $("#relay-error").textContent = e.message;
  }
}

// === 戰鬥 ===

const combatUnit = (id) => view.combat && [...view.combat.allies, ...view.combat.enemies].find((u) => u.id === id);

// 指揮同行者：先列招式與對象（招式 → 對象），選了就送出
function orderMenu(u, anchor) {
  const pop = $("#menu-pop");
  const head = el("div", "pop-head");
  head.append(el("b", null, u.name), el("small", null, "　下一回合的招式"));
  pop.replaceChildren(head);
  for (const m of u.moves) {
    if (!m.targets.length) continue;
    pop.append(el("div", "pop-desc", m.name + (m.desc ? `：${m.desc}` : "")));
    for (const t of m.targets) {
      const b = el("button", "pop-item", `${m.name} → ${t.name}`);
      b.type = "button";
      b.dataset.order = `${m.id}|${t.ref}`;
      b.onclick = () => { closeMenu(); orderSet(u.id, m.id, t.ref); };
      pop.append(b);
    }
  }
  if (pop.children.length === 1) pop.append(el("div", "pop-desc", "現在沒有可以用的招式"));
  pop.hidden = false;
  LB.place(pop, anchor);
  pop.querySelector("button")?.focus();
}

const orderSet = (npc, move, target) => simple("/api/order", { npc, move, target });
const orderCancel = (npc) => simple("/api/order_cancel", { npc });

// 敵方面板的卡片：名字可點（選單裡有招式等行動）、簡介、狀態；倒下的變淡，瀕死標紅
function foeCard(u) {
  const box = el("div", "ccard foe" + (u.standing ? "" : " down") + (u.dying ? " dying" : ""));
  const head = el("div", "chead");
  const name = refNode("span", u.ref, u.name);
  if (u.brief) name.title = u.brief;
  head.append(name);
  if (u.dying) head.append(el("span", "badge bad", "瀕死"));
  else if (!u.standing) head.append(el("small", null, "倒下"));
  box.append(head);
  cardBody(box, u.status);
  return box;
}

function renderCombat(v) {
  const c = v.combat;
  root.querySelector('[data-panel="enemies"]').hidden = !c;
  if (!c) return;
  const tier = el("span", "badge " + ({ 碾壓: "good", 優勢: "good", 劣勢: "bad", 絕望: "bad" }[c.tier] || ""), c.tier);
  tier.title = "位階差：我方與敵方戰力的比較";
  $("#enemy-info").replaceChildren(tier);
  $("#enemies").replaceChildren(...(c.enemies.length ? c.enemies.map(foeCard) : [el("div", "small", "（敵人都倒下了）")]),
                                ...(c.withdrawn.length ? [el("div", "small", "已撤離：" + c.withdrawn.join("、"))] : []));
}

// 墓地：死去的具名人物（死因、時間、地點）
function renderGraveyard(v) {
  const g = v.graveyard || [];
  root.querySelector('[data-panel="graveyard"]').hidden = !g.length;
  $("#graveyard").replaceChildren(...g.map((d) => {
    const row = el("div", "grave-row");
    row.append(el("b", null, d.name), el("small", null, `　${d.cause}`));
    row.title = [d.when, d.location].filter(Boolean).join("・");
    return row;
  }));
}

function addChance(b, target) {
  if (target.chance != null && view.settings.show_chance) {
    const pct = Math.round(target.chance * 100);
    b.append(el("span", "chance " + (pct >= 70 ? "hi" : pct >= 40 ? "mid" : "lo"), ` ${pct}%`));
  }
}

function act(a, target, label, item) {
  closeMenu();
  const who = /^(skill|slot):/.test(target.ref) || ["self", "here"].includes(target.ref) ? "" : "：" + target.name;
  submit({ action: a.id, target: target.ref, item: item?.id,
           label: `${label}${who}${item ? `（${item.name}）` : ""}` });
}

// 組合互動的第二段：已選對象 → 選物品；已選物品 → 選對象。只有一個選擇時直接執行
function comboMenu(a, { target, item, anchor }) {
  const choices = target ? a.items : a.targets;
  if (choices.length === 1) {
    return target ? act(a, target, a.name, choices[0]) : act(a, choices[0], a.name, item);
  }
  const pop = $("#menu-pop");
  pop.replaceChildren(el("div", "pop-head", target ? `${a.name} → ${target.name}：用哪一件？` : `${a.name}（${item.name}）：對誰？`));
  for (const c of choices) {
    const b = el("button", "pop-item", target ? `${c.name}${c.use ? `（用掉 ${c.use}，有 ${c.count}）` : "（不消耗）"}` : c.name);
    b.type = "button";
    if (!target) addChance(b, c);
    b.onclick = () => (target ? act(a, target, a.name, c) : act(a, c, a.name, item));
    pop.append(b);
  }
  const back = el("button", "pop-item extra", "取消");
  back.type = "button";
  back.onclick = closeMenu;
  pop.append(back);
  pop.hidden = false;
  LB.place(pop, anchor);
  pop.querySelector("button")?.focus();
}

// 對象 ref → 人物 id（主角、在場、不在場人物）；不是人物時為 null
function cardId(ref) {
  if (ref === "self") return view.player.id;
  const m = /^(npc|absent):(.+)$/.exec(ref);
  return m ? m[2] : null;
}

function setPending(p) {
  pending = p;
  $("#pending").hidden = !p;
  if (p) $("#pending-text").textContent = `其他 → ${p.name}：在下面寫下想做的事`;
  $("#input").focus();
}

// === 故事區 ===

function renderNarration(node, text, link) {
  node.replaceChildren();
  for (const para of text.split(/\n+/)) {
    if (!para.trim()) continue;
    const p = el("p");
    // 「」內的台詞上色
    for (const part of para.split(/(「[^」]*」?)/)) {
      if (!part) continue;
      const kids = link ? linkText(part) : [document.createTextNode(part)];
      if (part.startsWith("「")) {
        const s = el("span", "speech");
        s.append(...kids);
        p.append(s);
      } else {
        p.append(...kids);
      }
    }
    node.append(p);
  }
}

function renderVerdict(node, t) {
  node.replaceChildren();
  if (!t.action || t.turn === 0) return;
  const show = view?.settings.show_numbers;
  node.append(`〔${t.action_name}${t.target_name ? " → " + t.target_name : ""}${t.item_name ? `（${t.item_name}）` : ""}`);
  if (t.check) {
    if (show) {
      // 和 game_rules.check_text 同樣的寫法：優勢／劣勢列出捨棄的骰面，對抗檢定列出對方的骰子
      const roll = (r) => `${r.dice}[${r.rolls.join(",")}]`
        + (r.adv ? `（${r.adv > 0 ? "優勢" : "劣勢"}，捨棄[${(r.dropped || []).join(",")}]）` : "")
        + (r.bonus >= 0 ? `+${r.bonus}` : `${r.bonus}`);
      const c = t.check;
      node.append(`｜${roll(c)} = ${c.total} vs ${c.vs ? `對方 ${roll(c.vs)} = ${c.vs.total}` : c.dc} → `);
    } else {
      node.append("｜");
    }
    node.append(el("span", `outcome-${t.check.outcome}`, t.check.outcome_text));
  }
  if (t.verdict) {   // 「其他」由 AI 裁定（0.14.0）
    const cls = { "成功": "success", "部分成功": "partial", "失敗": "failure" }[t.verdict.outcome] || "";
    node.append("｜AI 裁定：", el("span", `outcome-${cls}`, t.verdict.outcome));
    if (t.verdict.why) node.append(`（${t.verdict.why}）`);
  }
  node.append("〕");
  for (const x of t.revealed || []) node.append(el("span", "chip secret", `解開秘密：${x}`));
  if (show) {
    const me = view?.player.name;
    for (const d of t.deltas) {
      // 誰的數值：NPC 對主角只寫 NPC；NPC 之間寫「甲→乙」；主角自己的能力值不寫
      let who = d.who && d.who !== me ? d.who : "";
      if (d.whom && d.whom !== me) who = `${d.who}→${d.whom}`;
      const prefix = who ? who + "・" : "";
      if (d.owner === "tags") {
        for (const x of d.after.filter((v) => !d.before.includes(v))) node.append(el("span", "chip up", `${prefix}關係 +${x}`));
        for (const x of d.before.filter((v) => !d.after.includes(v))) node.append(el("span", "chip down", `${prefix}關係 −${x}`));
        continue;
      }
      if (typeof d.after === "string") {   // 標籤型狀態：直接顯示新的選項
        node.append(el("span", "chip", `${prefix}${d.label}：${d.after}`));
        continue;
      }
      const diff = d.after - d.before;
      node.append(el("span", "chip " + (diff > 0 ? "up" : "down"), `${prefix}${d.label} ${diff > 0 ? "+" : ""}${diff}`));
    }
  }
  if (t.legacy) node.append(el("span", "chip", "已保存這一章的傳承"));
}

function renderDebug(node, t) {
  node.replaceChildren();
  if (!view?.settings.debug || t.turn === 0) return;
  const lines = [];
  if (t.intent) lines.push("意圖：" + JSON.stringify(t.intent));
  if (t.facts?.length) lines.push("事實：" + t.facts.join("／"));
  if (t.ticks) lines.push(`耗時：${t.ticks} 刻` + (t.mode ? `；局面：${t.mode}` : ""));
  if (t.lore?.length) lines.push("世界書：" + t.lore.join("、"));
  if (t.prompt_estimate) lines.push(`prompt 估計：約 ${t.prompt_estimate} tokens`);
  if (t.trimmed?.length) lines.push("容量不足，已縮減：" + t.trimmed.join("、"));
  if (t.stats) lines.push(`敘事：${t.stats.seconds}s，prompt ${t.stats.prompt_tokens}（快取 ${t.stats.cached_tokens}），生成 ${t.stats.gen_tokens} tokens，${t.stats.tok_per_s} tok/s`);
  if (lines.length) node.append(el("div", "debug", lines.join("\n")));
}

// 回合分隔線「── 時間｜地點 ──」：和上一回合相同的部分淡化，跨日、移動時突顯
function renderSep(node, at, prev) {
  node.replaceChildren();
  if (!at || !at.time) return;
  const cls = (same, changed) => (!prev ? "" : changed ? "hl" : same ? "dim" : "");
  node.append("── ",
    el("span", cls(prev && prev.time === at.time, prev && prev.day !== at.day), at.time), "｜",
    el("span", cls(prev && prev.loc_id === at.loc_id, prev && prev.loc_id !== at.loc_id), at.loc), " ──");
}

// 回合後整理時 AI 新增的事物：故事區那一回合底下一行小字，不跳視窗
function renderNews(node, list) {
  node.hidden = !list?.length;
  node.textContent = list?.length ? "新登場：" + list.map((c) => c.name).join("、") : "";
}

// 回合後整理照劇情套用的變化（0.14.0）：物品換手、敘事數值；沒通過檢查的提議另列
function renderChanges(node, t) {
  const ch = t.changes || [], rej = t.rejected || [];
  node.hidden = !ch.length && !rej.length;
  node.replaceChildren(...ch.map((c) => el("div", null, "◆ " + c)), ...rej.map((r) => el("div", "rejected", "✕ " + r)));
}

// 全知視角的幕後場景（0.13.0）：正文下方，不寫進正文
function renderBackstage(node, bs) {
  node.hidden = !bs?.text;
  node.replaceChildren(...(bs?.text ? [el("b", null, `幕後・${bs.name}`), bs.text] : []));
}

function turnNode(t, prev) {
  const div = el("div", "turn");
  const sep = el("div", "sep");
  div.append(sep);
  if (t.turn > 0) div.append(el("div", "player", t.input));
  const verdict = el("div", "verdict");
  const narr = el("div", "narration");
  const back = el("div", "backstage");
  const news = el("div", "news small");
  const changes = el("div", "changes small");
  const debug = el("div");
  div.append(verdict, narr, back, news, changes, debug);
  div._parts = { sep, verdict, narr, back, news, changes, debug };
  div._prevAt = prev || null;
  div._turn = t;
  fillTurn(div, t, false);
  return div;
}

function fillTurn(div, t, link) {
  div._turn = t;
  div.dataset.turn = t.turn;
  renderSep(div._parts.sep, t.at, div._prevAt);
  renderVerdict(div._parts.verdict, t);
  renderNarration(div._parts.narr, t.narration || "", link);
  renderBackstage(div._parts.back, t.backstage);
  renderNews(div._parts.news, t.created);
  renderChanges(div._parts.changes, t);
  renderDebug(div._parts.debug, t);
}

// 只有最後一回合的敘事畫底線：名稱對應的是「現在」能點的東西
function linkLast() {
  const turns = $("#story").querySelectorAll(".turn");
  for (const d of turns) if (d._linked) { d._linked = false; renderNarration(d._parts.narr, d._turn.narration || "", false); }
  const last = turns[turns.length - 1];
  if (last && last._turn) {
    renderNarration(last._parts.narr, last._turn.narration || "", true);
    last._linked = true;
  }
}

function renderStory() {
  const nodes = view.turns.map((t, i) => turnNode(t, i ? view.turns[i - 1].at : null));
  $("#story").replaceChildren(...(view.turns_from > 0 ? [olderButton(view.turns_from)] : []), ...nodes);
  linkLast();
  scrollBottom(true);
}

// 故事很長時畫面資料只帶最後幾十回合；最上面的按鈕往前載入更早的回合（保持目前的捲動位置）
function olderButton(before) {
  const b = el("button", "older-turns", `顯示更早的回合（還有 ${before} 回合）`);
  b.type = "button";
  b.dataset.before = before;
  b.onclick = () => loadOlder(b, before);
  return b;
}

async function loadOlder(b, before) {
  b.disabled = true;
  try {
    const r = await api(`/api/turns?before=${before}`);
    const story = $("#story");
    const keep = story.scrollHeight - story.scrollTop;
    const first = story.querySelector(".turn");
    const nodes = r.turns.map((t, i) => turnNode(t, i ? r.turns[i - 1].at : null));
    if (first && r.turns.length) {   // 原本最上面那回合的分隔線改成和前一回合比較
      first._prevAt = r.turns[r.turns.length - 1].at;
      renderSep(first._parts.sep, first._turn.at, first._prevAt);
    }
    b.replaceWith(...(r.from > 0 ? [olderButton(r.from)] : []), ...nodes);
    story.scrollTop = story.scrollHeight - keep;
    return true;
  } catch (e) {
    b.disabled = false;
    notice(e.message);
    return false;
  }
}

function scrollBottom(force) {
  const s = $("#story");
  if (force || s.scrollHeight - s.scrollTop - s.clientHeight < 160) s.scrollTop = s.scrollHeight;
}

// 結局橫幅：故事結束時固定顯示在故事最後（撤回後自動移除）
function showEnding() {
  const old = $("#ending-banner");
  if (!view?.ending || busy) { old?.remove(); return; }
  const kind = { good: "圓滿結局", bad: "遺憾結局", normal: "結局" }[view.ending.kind] || "結局";
  const b = old || el("div", "ending");
  b.id = "ending-banner";
  const file = view.turns[view.turns.length - 1]?.legacy;   // 這一章剛保存的傳承包
  const end = el("div", "small", "故事到此結束。");
  end.append(" ", LB.info((file ? "這一章的傳承已經保存（接續的章節開新局時可以帶入）。" : "") + "也可以撤回上一回合換個走向。"));
  b.replaceChildren(el("div", "ending-kind", kind), el("div", "ending-title", `── ${view.ending.name} ──`), end);
  if (file && view.next_chapters.length) {
    const row = el("div", "ending-next");
    for (const n of view.next_chapters) {
      const btn = el("button", "primary", `進入下一章：${n.name}`);
      btn.type = "button";
      btn.title = "以下一章開新局，並帶入剛保存的傳承（目前進度已自動存檔）";
      btn.onclick = () => nextChapter(n, file);
      row.append(btn);
    }
    b.append(row);
  }
  if (view.created?.length) {   // 結局後也可以把這一局新增的事物留成新世界
    const sw = el("button", null, "另存為新世界…");
    sw.type = "button";
    sw.title = "把目前的世界連同這一局 AI 新增的事物另存成新世界";
    sw.onclick = openSaveWorld;
    b.append(el("div", "ending-next", sw));
  }
  if (!old || b !== $("#story").lastElementChild) $("#story").append(b);
  scrollBottom(true);
}

function notice(msg) {
  $("#story").append(el("div", "notice", msg));
  scrollBottom(true);
}

// === 狀態列與側欄 ===

// 數值型狀態：長條＋數值與分級（不顯示數值時只有分級）；上限是運算式的狀態沒有長條
function statRow(s) {
  const row = el("div", "stat");
  const name = el("span", "sname", s.name);
  name.title = s.name;
  const show = view.settings.show_numbers;
  const val = el("span", "val", (show ? s.value + " " : "") + (s.tier || ""));
  if (s.max == null) {
    row.append(name, el("span"), val);
    return row;
  }
  const bar = el("div", "bar");
  const fill = el("i");
  fill.style.width = Math.max(0, Math.min(100, ((s.value - s.min) / (s.max - s.min)) * 100)) + "%";
  bar.append(fill);
  if (!show) bar.style.visibility = "hidden";
  row.append(name, bar, val);
  return row;
}

// 人物卡的內容：數值型狀態一列一條，標籤型狀態與關係標籤放成一排小標籤。
// 名稱欄寬依這張卡最長的狀態名稱決定（上限 5 個字，更長的截斷、滑鼠移上去看全名）
function cardBody(box, status, relTags = []) {
  const bars = status.filter((s) => typeof s.value !== "string");
  const longest = Math.max(2, ...bars.map((s) => [...s.name].length));
  box.style.setProperty("--name-w", Math.min(5, longest) + "em");
  box.append(...bars.map(statRow));
  const chips = el("div", "chips");
  for (const s of status.filter((x) => typeof x.value === "string")) {
    const c = el("span", "chip", s.value);
    c.title = s.name;
    chips.append(c);
  }
  for (const t of relTags) chips.append(el("span", "chip rel", t));
  if (chips.children.length) box.append(chips);
}

const STANCE_CLS = { 盟友: "good", 敵對: "bad" };

// 側欄的人物卡（同行者、在場人物）：名字（可點）、主要陣營與對主角的立場、狀態。
// 滑鼠移到卡片上顯示與主角之間雙向的關係分級與標籤（提示框不攔截滑鼠，放在卡片旁邊）
function npcCard(n, side) {
  const box = el("div", "ccard" + (n.focus ? " focus" : ""));
  const head = el("div", "chead");
  head.append(refNode("span", n.ref, n.name));
  const f = n.factions[0];
  if (f || n.stance !== "中立") {
    const b = el("span", "badge " + (n.conflicted ? "accent" : STANCE_CLS[n.stance] || ""), (f ? f.name + "・" : "") + n.stance + (n.conflicted ? "？" : ""));
    if (n.conflicted) b.title = "立場矛盾：兩人的陣營之間同時有盟友與敵對，依主要陣營算是" + n.stance;
    head.append(b);
  }
  if (n.focus) head.append(el("small", null, "交談中"));
  box.append(head);
  cardBody(box, n.status, n.tags);
  const u = combatUnit(n.id);
  if (u?.moves?.length) {   // 戰鬥中的同行者：下一回合的指揮（點一下改）
    const o = el("button", "order-line" + (u.order ? " set" : ""), u.order ? `指揮：${u.order.move_name} → ${u.order.target_name}` : "自行判斷（點一下指揮）");
    o.type = "button";
    o.title = "指定這個同伴下一回合的招式與對象";
    o.disabled = busy || !!view.ending;
    o.onclick = (e) => { e.stopPropagation(); orderMenu(u, o); };
    box.append(o);
  }
  box.addEventListener("mouseenter", () => showRelTip(box, n, side));
  box.addEventListener("mouseleave", hideRelTip);
  return box;
}

function showRelTip(anchor, n, side) {
  const tip = $("#rel-tip");
  tip.replaceChildren(...n.rel.map((r) => {
    const sec = el("div", "rsec");
    sec.append(el("div", "rlabel", r.label));
    const list = r.stats.map((s) => `${s.name}：${s.tier || "—"}`);
    if (list.length) sec.append(el("div", null, list.join("　")));
    if (r.tags.length) sec.append(el("div", "small", "標籤：" + r.tags.join("、")));
    return sec;
  }));
  tip.hidden = false;
  LB.placeSide(tip, anchor, side);
}

function hideRelTip() { $("#rel-tip").hidden = true; }

// 時段格子：時段有寫天色時依天色上色（世界的 time_slots 寫 [名稱, 天色]）；
// 每格依刻度數畫出分隔線，滑鼠移上去顯示時段與刻度

function renderClock(c) {
  const box = $("#clock");
  box.replaceChildren(el("span", "clock-text", view.time));
  const strip = el("span", "slots" + (c.slot_skies?.some(Boolean) ? " sky" : ""));
  const marks = c.ticks > 1 && c.ticks <= 24;   // 刻度太多時分隔線會糊成一片，只畫進度
  if (marks) strip.style.setProperty("--ticks", c.ticks);
  if (marks) strip.classList.add("ticked");
  c.slots.forEach((s, i) => {
    const cell = el("i", i < c.slot_index ? "past" : i === c.slot_index ? "now" : "");
    const s2 = c.slot_skies?.[i];
    if (s2) cell.classList.add("sky-" + s2);
    cell.title = !c.ticks ? s
      : i === c.slot_index ? `${s}・第 ${c.tick}／${c.ticks} ${c.tick_unit}`
      : `${s}・${c.ticks} ${c.tick_unit}`;
    if (i === c.slot_index && c.ticks) {   // 目前的時段：刻度畫成進度
      const fill = el("b");
      fill.style.width = Math.round((c.tick / c.ticks) * 100) + "%";
      cell.append(fill);
    }
    strip.append(cell);
  });
  box.append(strip);
  box.title = `${c.slot}${c.ticks ? `，第 ${c.tick}／${c.ticks} ${c.tick_unit}` : ""}`;
  const env = view.environment || {};
  if (env.weather || env.season) {   // 天氣（滑鼠移上去看季節與說明）
    const w = el("span", "weather", env.weather || env.season);
    w.title = [env.season && `季節：${env.season}${env.season_desc ? `（${env.season_desc}）` : ""}`,
               env.weather && view.location.indoor ? "人在室內" : ""].filter(Boolean).join("\n");
    box.append(w);
  }
}

// AI 記憶容量（0.12.0 的情境健康度，0.13.1 改名）：最新一回合送給說書人的資料各占多少容量、快取命中、裁掉了什麼、最近幾回合的秒數
const PART_COLORS = ["var(--sky-night)", "var(--accent)", "var(--sky-day)", "var(--good)", "var(--sky-dusk)", "var(--speech)", "var(--muted)"];   // 只用 CSS 變數（深色模式也對）
function renderHealth(v) {
  const box = $("#health");
  const turns = v.turns.filter((t) => t.prompt_parts && t.budget);
  const t = turns[turns.length - 1];
  if (!t) { box.replaceChildren(memEmpty("div", "說書人寫過一回合後才有")); $("#health-info").textContent = ""; return; }
  const parts = Object.entries(t.prompt_parts);
  const used = parts.reduce((a, [, n]) => a + n, 0);
  $("#health-info").textContent = `${Math.round((used / t.budget) * 100)}%`;
  const bar = el("div", "hbar");
  parts.forEach(([name, n], i) => {
    if (!n) return;
    const seg = el("span", null);
    seg.style.width = `${Math.min(100, (n / t.budget) * 100)}%`;
    seg.style.background = PART_COLORS[i % PART_COLORS.length];
    seg.title = `${name}：約 ${n} token`;
    bar.append(seg);
  });
  const legend = el("div", "hlegend small");
  parts.forEach(([name, n], i) => {
    const k = el("span", null, `${name} ${n}`);
    k.style.setProperty("--c", PART_COLORS[i % PART_COLORS.length]);
    legend.append(k);
  });
  const free = Math.max(0, t.budget - used);
  const warn = [];
  if (free < t.budget * 0.1) warn.push("容量快滿了（剩不到 10%），會開始裁掉舊的內容");
  const hits = turns.slice(-3).map((x) => x.stats && (x.stats.prompt_tokens + x.stats.cached_tokens)
    ? x.stats.cached_tokens / (x.stats.prompt_tokens + x.stats.cached_tokens) : null).filter((x) => x !== null);
  if (hits.length === 3 && hits.every((h) => h < 0.5)) warn.push("連續 3 回合快取命中不到一半，每回合會比較慢");
  if (v.memory.busy) warn.push("記憶整理中");
  const s = t.stats || {};
  const hit = s.prompt_tokens + s.cached_tokens ? Math.round((s.cached_tokens / (s.prompt_tokens + s.cached_tokens)) * 100) : null;
  const lines = [el("div", "small", `第 ${t.turn} 回合：約 ${used}／${t.budget} token，剩 ${free}`
    + (hit !== null ? `・快取命中 ${hit}%` : "") + (s.seconds ? `・${s.seconds} 秒` : ""))];
  const secs = turns.slice(-10).map((x) => x.stats?.seconds).filter((x) => x);
  if (secs.length > 1) {
    const max = Math.max(...secs), w = 120, h = 24;
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
    svg.classList.add("hspark");
    const pl = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
    pl.setAttribute("points", secs.map((x, i) => `${(i / (secs.length - 1)) * w},${h - (x / max) * (h - 2) - 1}`).join(" "));
    svg.append(pl);
    const row = el("div", "small", "最近幾回合的秒數 ");
    row.append(svg);
    lines.push(row);
  }
  if (t.trimmed?.length) lines.push(el("div", "small", "這回合裁掉：" + t.trimmed.join("、")));
  for (const w of warn) lines.push(el("div", "small hwarn", "⚠ " + w));
  box.replaceChildren(bar, legend, ...lines);
}

function thingsList(kinds, empty) {
  const list = view.things.filter((t) => kinds.includes(t.kind));
  if (!list.length) return empty ? [el("span", "small", empty)] : [];
  return list.map((t) => {
    const n = refNode("button", t.ref, t.name + (t.count > 1 ? `×${t.count}` : ""), "chip-btn " + t.kind);
    n.type = "button";
    n.title = t.desc || "";
    return n;
  });
}

function renderSide() {
  const v = view;
  buildNames();
  hideRelTip();
  $("#scen-name").textContent = v.scenario.name;
  renderClock(v.clock);
  const mb = $("#mode-badge");
  mb.hidden = !v.mode;
  if (v.mode) mb.textContent = `⚔ ${v.mode.name}${v.mode.with.length ? "：" + v.mode.with.join("、") : ""}`;
  mb.title = "目前的局面；點一下看看能做什麼（包括結束這個局面）";

  // 左欄：主角、同行者、目前地點、記憶
  $("#player-name").textContent = v.player.name;
  const pc = el("div", "ccard player");
  if (v.player.factions.length) pc.append(el("div", "small", "陣營：" + v.player.factions.map((f) => f.name).join("、")));
  cardBody(pc, v.player.status);
  $("#player-card").replaceChildren(pc);
  $("#player-items").replaceChildren(el("div", "small", "隨身物品"), ...thingsList(["item"], "（沒有）"));
  const party = v.npcs.filter((n) => n.party);
  root.querySelector('[data-panel="party"]').hidden = !party.length;
  $("#party-info").textContent = party.length ? `${party.length} 人` : "";
  $("#party").replaceChildren(...party.map((n) => npcCard(n, "left")));
  $("#here-name").textContent = v.location.name;
  const io = v.location.indoor === true ? "室內" : v.location.indoor === false ? "室外" : "";
  $("#here-meta").textContent = [v.location.area, io].filter(Boolean).join("・");
  $("#here-desc").textContent = v.location.desc;
  const parts = [];
  const objs = thingsList(["object"]);
  if (objs.length) parts.push(el("div", "small", "看得到的東西"), ...objs);
  if (v.offers?.length) {   // 這裡接得到的委託（布告欄、委託人）
    const b = el("button", "chip-btn offer", `委託（${v.offers.length}）`);
    b.type = "button";
    b.id = "btn-offers";
    b.title = "看看這裡可以接的委託";
    b.onclick = () => openBoard(null);
    parts.push(el("div", "small", "這裡有委託可以接"), b);
  }
  $("#here-things").replaceChildren(...parts);
  renderDrops(v);
  renderHealth(v);
  renderQuests(v);
  renderCreated(v);
  const m = v.memory;
  $("#memory-info").textContent = `原文 ${m.window[0]}～${m.window[1]} 回合・摘要 ${m.summary_count} 次${m.busy ? "・整理中…" : ""}`
    + (m.error ? "・上次整理失敗，下回合重試" : "");
  $("#memory-info").classList.toggle("warn", !!m.error);
  if (m.error && m.error !== lastMemoryError)   // 同一個原因只提示一次
    notice(`長期記憶整理失敗（下回合自動重試）：${m.error}`);
  lastMemoryError = m.error;
  $("#memory-summary").replaceChildren(m.summary || memEmpty("div", "回合數還沒超過原文視窗"));
  $("#summary-info").textContent = m.summary ? `${m.summary.length} 字` : "";
  renderSections(m);
  renderHooks(v);
  $("#chronicle-info").textContent = m.chronicle.length ? `${m.chronicle.length} 則` : "";
  $("#chronicle").replaceChildren(...(m.chronicle.length
    ? m.chronicle.map((c) => el("li", null, `${c.when ? c.when + "　" : ""}${c.text}`)) : [memEmpty("li")]));

  // 右欄：敵方（戰鬥中）、在場人物（同行者在左欄，敵方的具名人物在敵方面板）、未登場角色、墓地
  renderCombat(v);
  renderGraveyard(v);
  const foeRefs = new Set((v.combat?.enemies || []).map((u) => u.ref));
  const here = v.npcs.filter((n) => n.present && !n.party && !foeRefs.has(n.ref));
  $("#npcs").replaceChildren(...(here.length ? here.map((n) => npcCard(n, "left"))
    : [el("div", "small", party.length ? "（除了同行者，這裡沒有別人）" : "（這裡沒有別人）")]));
  // 未登場角色：不在場的人物（不顯示位置，保留巧遇感），可以安排出場
  const away = v.npcs.filter((n) => !n.present);
  $("#pool-info").textContent = away.length ? `${away.length} 人` : "";
  $("#pool").replaceChildren(...(away.length ? away.map((n) => {
    const row = el("div", "pool-row" + (n.summoned ? " queued" : ""));
    const name = refNode("span", n.ref, n.name);
    name.title = n.brief || "";
    row.append(name, el("small", null, [n.minor && "配角", n.known === false && "還不認識"].filter(Boolean).join("・")));
    if (n.summon_block && !n.summoned) {   // 人物卡不允許：不給按鈕，改寫「不能安排」，滑過顯示原因
      row.title = n.summon_block;
      const no = el("small", "pool-no", "不能安排");
      no.title = n.summon_block;
      row.append(no);
      return row;
    }
    const btn = el("button", "mini", n.summoned ? "已安排 ✕" : "安排出場");
    btn.type = "button";
    btn.title = n.summoned ? "取消安排出場" : "讓這個人物在下一回合來到你身邊，不占回合";
    btn.disabled = busy || !!v.ending;
    btn.onclick = () => (n.summoned ? cancelSummon(n.id) : openSummon(n.id));
    row.append(btn);
    return row;
  }) : [el("div", "small", "（所有人都在這裡）")]));
  renderSummons();
  markNew();

  renderEngine(v.engine);
  renderSuggestions(v.suggestions);
  updateButtons();
}

function renderEngine(e) {
  const tag = $("#engine");
  tag.className = "engine " + e.state;
  tag.textContent = { ready: "模型就緒", loading: "模型載入中", error: "模型錯誤", offline: "離線模式" }[e.state] || e.state;
  tag.title = e.message;
  $("#loading").hidden = e.state !== "loading";
  $("#loading-msg").textContent = e.message;
  // 同一次失敗只提示一次；恢復後（例如重新載入模型）再失敗會重新提示
  if (e.state !== "error") renderEngine.shown = "";
  else if (renderEngine.shown !== e.message) {
    renderEngine.shown = e.message;
    notice("推論引擎啟動失敗：" + e.message);
  }
}

function renderSuggestions(opts, loading) {
  const box = $("#suggestions");
  box.replaceChildren();
  if (loading) { box.append(el("span", "hint", "正在想下一步的建議…")); return; }
  for (const o of opts || []) {
    const b = el("button", null);
    if (o.tone) b.append(el("span", "tone tone-" + ({ 感情: "love", 劇情: "plot", 生計: "life" }[o.tone] || "plot"), o.tone));
    b.append(o.text);
    b.type = "button";
    b.onclick = () => submit({ action: o.action, target: o.target, text: o.text });
    box.append(b);
  }
}

function updateButtons() {
  const ready = view && ["ready", "offline"].includes(view.engine.state);
  const llm = view && view.engine.state === "ready";
  const hasTurns = view && view.turns_total > 1;
  const ended = !!view?.ending;
  showEnding();
  $("#btn-send").disabled = busy || !llm || ended;
  $("#btn-stop").hidden = !busy;
  $("#btn-send").hidden = busy;
  $("#btn-reroll").disabled = busy || !llm || !hasTurns;
  $("#btn-undo").disabled = busy || !hasTurns;
  $("#btn-redo").disabled = busy || !view?.can_redo;
  $("#btn-redo").hidden = !view?.can_redo;   // 只有撤回後才出現
  $("#btn-suggest").disabled = busy || !llm || ended;
  $("#btn-map").disabled = busy || !ready || ended;
  $("#btn-suggest").hidden = view?.settings.suggestions === "off";
  for (const b of root.querySelectorAll("#suggestions button")) b.disabled = busy || !ready || ended;
  for (const b of root.querySelectorAll("#pool button, #summons button, #quests button")) b.disabled = busy || ended;
  for (const b of root.querySelectorAll("#created button")) b.disabled = busy;
  for (const id of ["#btn-add-char", "#btn-add-item", "#btn-add-loc"]) $(id).disabled = busy || ended;
  $("#input").placeholder = ended ? "故事已經結束：可以撤回上一回合，或從主選單開新局"
    : llm ? modeHint()
    : ready ? (view.engine.source === "none" ? "無 AI 模式：點人名、地點、物品，或下面的行動" : "離線模式：點人名、地點、物品選擇行動")
    : "等待模型載入…";
  // 無 AI（離線）：沒有自由輸入、重寫敘事與建議按鈕，下面的選項列出可以做的行動
  $("#composer").classList.toggle("no-ai", !!view && view.engine.state === "offline");
  for (const b of root.querySelectorAll("#input-mode button")) { b.disabled = busy || !llm; b.classList.toggle("on", b.dataset.mode === inputMode); }
}

function setBusy(b, msg = "") {
  busy = b;
  $("#status-msg").textContent = msg;
  updateButtons();
}

// === 操作 ===

async function refresh(full = true) {
  if (busy) return;   // 這個視窗正在串流：畫面由串流更新，不重畫（伺服器此時回傳的是回合開始前的畫面）
  view = await api("/api/state");
  buildNames();
  if (full) renderStory();
  renderSide();
}

// 一回合：本地先顯示玩家輸入，再依串流事件逐步填入裁定與敘事
async function submit(body) {
  if (busy) return;
  const text = body.text ?? $("#input").value.trim();
  if (!body.action && pending) {   // 「其他……」：玩家寫的文字＋選好的對象
    if (!text) { $("#input").focus(); return; }
    Object.assign(body, { action: pending.action, target: pending.ref });
  }
  if (!body.action && !text) return;
  body.text = text || undefined;
  if (text && !body.action) body.mode = body.mode || inputMode;   // 自己打字時才帶輸入模式（點選行動不需要；「只是對話」指定 say）
  const shown = text || `（${body.label}）`;
  const div = turnNode({ turn: -1, input: shown, narration: "" }, view.turns[view.turns.length - 1]?.at);
  div.querySelector(".player")?.remove();
  div.prepend(el("div", "player", shown));
  $("#story").append(div);
  $("#input").value = "";
  setPending(null);
  renderSuggestions([]);
  scrollBottom(true);
  if (await runStream("/api/turn", body, div) === "cancelled" && text && !$("#input").value) {
    $("#input").value = text;   // 取消了：把玩家寫的字放回去，可以修改後再送出
  }
}

// 重行動確認：「執行」照模型判的行動送出；「只是對話」改用對話模式重送（對話模式不會選到重行動）
function askConfirm(ev) {
  const d = $("#dlg-confirm");
  $("#confirm-label").textContent = ev.label;
  $("#confirm-do").onclick = () => {
    d.close();
    const body = { text: ev.text, action: ev.action, target: ev.target };
    if (ev.item) body.item = ev.item;
    if (ev.goal) body.goal = ev.goal;
    submit(body);
  };
  $("#confirm-talk").onclick = () => { d.close(); submit({ text: ev.text, mode: "say" }); };
  d.showModal();
}

async function reroll() {
  const nodes = $("#story").querySelectorAll(".turn");
  const div = nodes[nodes.length - 1];
  if (!div || busy) return;
  renderSuggestions([]);
  div._parts.narr.replaceChildren();
  await runStream("/api/reroll", {}, div);
}

async function runStream(path, body, div) {
  setBusy(true, "說書人思考中…");
  let text = "";
  const narr = div._parts.narr;
  let failed = false;
  let cancelled = false;
  let confirm = null;
  try {
    await stream(path, body, (ev) => {
      switch (ev.type) {
        case "rewrite":   // 和前幾回合太像：清掉重播
          text = "";
          narr.textContent = "";
          $("#status-msg").textContent = `重寫中（${ev.attempt}/${ev.max}）…`;
          break;
        case "backstage":
          renderBackstage(div._parts.back, ev.backstage);
          break;
        case "confirm":   // 重行動沒有明說：回合不成立，問玩家
          failed = true;
          confirm = ev;
          break;
        case "verdict":
          renderSep(div._parts.sep, ev.turn.at, div._prevAt);
          renderVerdict(div._parts.verdict, ev.turn);
          $("#status-msg").textContent = "說書中…";
          break;
        case "token":
          if (!text) narr.classList.add("streaming");
          text += ev.text;
          narr.textContent = text;
          scrollBottom();
          break;
        case "done":
          narr.classList.remove("streaming");
          fillTurn(div, ev.turn, false);
          break;
        case "suggesting":
          renderSuggestions(null, true);
          $("#status-msg").textContent = "產生建議中…（可以直接輸入）";
          break;
        case "suggestions":
          renderSuggestions(ev.options);
          break;
        case "created":
          renderNews(div._parts.news, ev.items);
          break;
        case "changes":
          div._turn.changes = ev.turn.changes;
          div._turn.rejected = ev.turn.rejected;
          renderChanges(div._parts.changes, div._turn);
          break;
        case "relay":
          showRelay(ev);
          $("#status-msg").textContent = "等待貼回網頁版 AI 的回應…";
          break;
        case "notice":
          notice(ev.message);
          break;
        case "error":
          failed = true;
          notice(ev.message);
          break;
        case "cancelled":
          failed = cancelled = true;
          break;
        case "state":
          view = ev.view;
          break;
      }
    });
  } catch (e) {
    failed = true;
    notice(e.message);
  }
  narr.classList.remove("streaming");
  closeRelay();
  setBusy(false);
  if (failed) {
    await refresh(true).catch((e) => notice(e.message));  // 回合不成立：以伺服器狀態重畫（連不上時只提示）
    if (cancelled) notice(path === "/api/reroll" ? "已取消重寫，保留原本的敘事。" : "已取消這一回合。");
    if (confirm) askConfirm(confirm);
  } else {
    renderSide();
    linkLast();
    scrollBottom();
  }
  $("#input").focus();
  return cancelled ? "cancelled" : failed ? "failed" : "ok";
}

async function simple(path, body) {
  if (busy) return;
  setBusy(true);
  try {
    view = await api(path, body || {});
    buildNames();
    renderStory();
    renderSide();
  } catch (e) {
    notice(e.message);
  } finally {
    setBusy(false);
  }
}

async function suggestNow() {
  if (busy) return;
  setBusy(true, "產生建議中…");
  renderSuggestions(null, true);
  try {
    view = await api("/api/suggest", {});
    renderSide();
  } catch (e) {
    renderSuggestions([]);
    notice(e.message);
  } finally {
    setBusy(false);
  }
}

// === 版面：左右欄可拖曳調寬、可收合，面板標題可折疊（都記在瀏覽器裡）；視窗太窄時左欄自動收合 ===

const COL_DEFAULT = { left: 280, right: 320 };
const NARROW = 1000;            // 視窗（換算縮放後）窄於這個寬度時左欄自動收合，不寫進記錄
const forceOpen = { left: false };   // 自動收合時玩家手動打開左欄（只限這次）
const zoomOf = () => parseFloat(getComputedStyle(document.body).zoom) || 1;

function colState() {
  const saved = LB.store.get("game.cols", {});
  const out = {};
  for (const side of ["left", "right"]) out[side] = { w: COL_DEFAULT[side], closed: false, ...(saved[side] || {}) };
  return out;
}

function saveCol(side, patch) {
  const st = colState();
  LB.store.set("game.cols", { ...st, [side]: { ...st[side], ...patch } });
}

const narrow = () => innerWidth / zoomOf() < NARROW;
const autoClosed = (side) => side === "left" && narrow() && !forceOpen.left;

function applyLayout() {
  const st = colState();
  for (const side of ["left", "right"]) {
    const col = root.querySelector(`.col[data-col="${side}"]`);
    const closed = st[side].closed || autoClosed(side);
    col.classList.toggle("closed", closed);
    col.style.width = closed ? "" : st[side].w + "px";
    root.querySelector(`.splitter[data-col="${side}"]`).hidden = closed;
    const t = col.querySelector(".col-toggle");
    t.textContent = (side === "left") === closed ? "»" : "«";
    t.title = (closed ? "展開" : "收合") + (side === "left" ? "左欄" : "右欄");
  }
}

function toggleCol(side) {
  const st = colState();
  if (autoClosed(side)) forceOpen.left = true;
  else if (side === "left" && narrow() && !st.left.closed) forceOpen.left = false;   // 窄視窗下收回去
  else saveCol(side, { closed: !st[side].closed });
  applyLayout();
}

function bindLayout() {
  for (const split of root.querySelectorAll(".splitter")) {
    const side = split.dataset.col;
    const col = root.querySelector(`.col[data-col="${side}"]`);
    split.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      split.setPointerCapture(e.pointerId);
      const main = $("#game-main").getBoundingClientRect();
      const z = zoomOf();
      const move = (ev) => {
        const px = side === "left" ? ev.clientX - main.left : main.right - ev.clientX;
        col.style.width = Math.round(Math.max(200, Math.min(main.width * 0.4, px)) / z) + "px";
      };
      const up = () => {
        split.removeEventListener("pointermove", move);
        saveCol(side, { w: parseInt(col.style.width, 10) });
      };
      split.addEventListener("pointermove", move);
      split.addEventListener("pointerup", up, { once: true });
    });
    split.addEventListener("dblclick", () => { saveCol(side, { w: COL_DEFAULT[side] }); applyLayout(); });
    col.querySelector(".col-toggle").onclick = () => toggleCol(side);
  }
  LB.decorate(root);
  for (const h of root.querySelectorAll(".panel > h3.phead")) LB.foldable(h, "game.panel." + h.parentElement.dataset.panel);
  window.addEventListener("resize", () => { if (!root.hidden) applyLayout(); });
  LB.on("layout-reset", () => {   // 環境設定「遊戲」分頁的「還原遊戲版面」
    LB.store.set("game.cols", {});
    forceOpen.left = false;
    const folds = LB.store.get("folds", {});
    for (const k of Object.keys(folds)) if (k.startsWith("game.")) delete folds[k];
    LB.store.set("folds", folds);
    for (const p of root.querySelectorAll(".panel.folded")) {
      p.classList.remove("folded");
      p.querySelector(":scope > h3 .fold").textContent = "▾";
    }
    applyLayout();
  });
}

// === 對話框 ===

function openDialog(id) {
  const d = $("#" + id);
  if (id === "dlg-saves") {
    loadSaveList();
    $("#export-result").replaceChildren();
    $("#export-box").open = false;
  }
  if (!d.open) d.showModal();
}

async function exportStory() {
  const box = $("#export-result");
  try {
    const r = await api("/api/export", { format: root.querySelector('input[name="export-fmt"]:checked').value,
      with_input: $("#export-input").checked, with_rolls: $("#export-rolls").checked });
    const open = el("button", "link", "開啟資料夾");
    open.type = "button";
    open.onclick = () => api("/api/open_exports", {}).catch((e) => LB.alert(e.message));
    box.replaceChildren(el("span", null, `已匯出：${r.path}　`), open);
  } catch (e) {
    box.replaceChildren(el("span", "error", e.message));
  }
}

// === 安排出場 ===

function renderSummons() {
  const come = view.summons || [];
  const go = view.send_offs || [];
  const box = $("#summons");
  box.hidden = !come.length && !go.length;
  const chips = (list, cancel) => list.map((q) => {
    const chip = el("span", "chip");
    const x = el("button", "mini", "✕");
    x.type = "button";
    x.title = "取消";
    x.disabled = busy;
    x.onclick = () => cancel(q.id);
    chip.append(q.name + (q.reason ? `（${q.reason}）` : ""), x);
    return chip;
  });
  box.replaceChildren(...(come.length ? [el("span", null, "下一回合出場："), ...chips(come, cancelSummon)] : []),
                      ...(go.length ? [el("span", null, "下一回合離開："), ...chips(go, cancelSendOff)] : []));
}

async function sendOff(cid) {
  try {
    view = await api("/api/send_off", { npc: cid });
    buildNames();
    renderSide();
  } catch (e) { notice(e.message); }
}

async function cancelSendOff(cid) {
  try {
    view = await api("/api/send_off_cancel", { npc: cid });
    buildNames();
    renderSide();
  } catch (e) { notice(e.message); }
}

function openSummon(cid) {
  const n = view.npcs.find((x) => x.id === cid);
  if (!n) return;
  const d = $("#dlg-summon");
  d.dataset.id = cid;
  $("#summon-title").textContent = `安排出場：${n.name}`;
  $("#summon-reason").value = "";
  d.showModal();
  $("#summon-reason").focus();
}

async function summonNow() {
  const d = $("#dlg-summon");
  try {
    view = await api("/api/summon", { npc: d.dataset.id, reason: $("#summon-reason").value.trim() });
    d.close();
    buildNames();
    renderSide();
  } catch (e) { LB.alert(e.message); }
}

async function cancelSummon(cid) {
  try {
    view = await api("/api/summon_cancel", { npc: cid });
    buildNames();
    renderSide();
  } catch (e) { notice(e.message); }
}

// === 詳細資訊（預設唯讀，按「修改」才變成輸入欄；「儲存」或「取消」回到唯讀） ===
// 文字（簡介、描述）只改這一局、撤回不還原；數值、陣營改的是目前的狀態，撤回上一回合時一起還原。

let card = null;      // 對話框裡的人物（/api/card 的內容）
let editing = false;

async function openCard(cid) {
  try {
    card = await api(`/api/card?id=${encodeURIComponent(cid)}`);
    editing = false;
    renderCard();
    $("#dlg-card").showModal();
  } catch (e) { notice(e.message); }
}

function cardSection(title, key, nodes, note) {
  const sec = el("section", "csec");
  const h = el("h4", null, title);
  if (note) h.append(" ", LB.info(note));
  sec.append(h, ...nodes);
  LB.foldable(h, "card." + key);
  return sec;
}

// 唯讀：「名稱 值（分級）」多欄緊密排列；修改：數字欄（標籤型狀態是下拉選單）
function statGrid(list, prefix) {
  const box = el("div", "kv");
  for (const s of list) {
    const k = el("span", "k", s.name);
    k.title = s.name;
    let v;
    if (!editing) {
      const tagType = typeof s.value === "string";
      v = el("span", "v", tagType ? s.value : `${s.value}${s.tier ? `（${s.tier}）` : ""}`);
    } else if (s.options) {
      v = el("select");
      for (const o of s.options) {
        const opt = el("option", null, o);
        opt.value = o;
        opt.selected = o === s.value;
        v.append(opt);
      }
      Object.assign(v.dataset, { path: prefix + s.id, orig: s.value, text: "1" });
    } else {
      v = el("input");
      Object.assign(v, { type: "number", value: s.value });
      if (s.min != null) v.min = s.min;
      if (s.max != null) v.max = s.max;
      Object.assign(v.dataset, { path: prefix + s.id, orig: String(s.orig ?? s.value) });
    }
    box.append(k, v);
  }
  return box;
}

// 技能、物品：只列有的；修改時可改數量（0＝移除），下方「加入」從還沒有的裡面搜尋
function ownedGrid(all, has, prefix, what) {
  const owned = all.filter(has);
  const nodes = [owned.length || editing ? statGrid(owned, prefix) : el("div", "small", `（沒有${what}）`)];
  if (!editing) return nodes;
  const rest = all.filter((x) => !has(x));
  if (!rest.length) return nodes;
  const grid = nodes[0];
  const pick = el("input");
  const listId = `card-add-${prefix.replace(/\W/g, "") || "x"}-${what}`;
  Object.assign(pick, { type: "search", placeholder: `加入${what}（輸入名稱搜尋）` });
  pick.setAttribute("list", listId);
  const dl = el("datalist");
  dl.id = listId;
  for (const x of rest) { const o = el("option"); o.value = x.name; dl.append(o); }
  pick.onchange = () => {
    const x = rest.find((r) => r.name === pick.value.trim());
    if (!x || grid.querySelector(`[data-path="${CSS.escape(prefix + x.id)}"]`)) return;
    const added = statGrid([{ ...x, value: x.value || 1, orig: x.value }], prefix);
    grid.append(...added.childNodes);
    pick.value = "";
  };
  const row = el("div", "add-row");
  row.append(pick, dl);
  return [...nodes, row];
}

function textNodes(c) {
  const field = (label, value, data, rows) => {
    if (!editing) return value ? [el("div", "dk", label), el("div", "dv pre", value)] : [];
    const t = el("textarea");
    t.rows = rows;
    t.value = value;
    Object.assign(t.dataset, data, { orig: value });
    const l = el("label", null, label);
    l.append(t);
    return [l];
  };
  const out = [...field("簡介", c.brief, { field: "brief" }, 1)];
  for (const f of c.desc) out.push(...field(f.name + (f.ai ? "" : "（不給說書人）"), f.text, { desc: f.id }, f.multiline ? 3 : 1));
  return out.length ? out : [el("div", "small", "（沒有描述）")];
}

// 陣營：唯讀時列出（第一個是主要陣營）與對主角的立場；修改時勾選（新勾的排在後面）
function factionNodes(c) {
  const out = [];
  if (!editing) {
    out.push(el("div", null, c.factions.length ? c.factions.map((f) => f.name).join("、") : "（沒有陣營）"));
  } else {
    const box = el("div", "checks");
    box.dataset.factions = c.path + ".factions";
    box.dataset.orig = c.factions.map((f) => f.id).join(",");
    for (const f of c.faction_options) {
      const l = el("label");
      const i = el("input");
      Object.assign(i, { type: "checkbox", value: f.id, checked: c.factions.some((x) => x.id === f.id) });
      l.append(i, f.name);
      box.append(l);
    }
    out.push(box);
  }
  if (!c.player) out.push(el("div", "small", `對${view.player.name}的立場：${c.stance}${c.conflicted ? "（立場矛盾）" : ""}${c.party ? "・同行中" : ""}`));
  return out;
}

function renderCard() {
  const c = card;
  $("#card-title").textContent = "詳細資訊：" + c.name;
  $("#card-meta").textContent = [c.player ? "主角" : c.minor ? "配角" : "", c.gender, c.age != null ? `${c.age} 歲` : ""]
    .filter(Boolean).join("・");
  $("#card-edit").hidden = editing;
  $("#card-export").hidden = editing;   // 0.15.0：所有人物都可以匯出（遊戲中新增的人物用這個帶回工坊）
  $("#card-known").hidden = editing || c.player || c.known !== false;
  $("#card-known").disabled = busy;
  $("#card-edit").disabled = busy;
  $("#card-cancel").hidden = $("#card-save").hidden = !editing;
  $("#card-error").hidden = true;
  const secs = [cardSection("描述", "desc", textNodes(c), editing ? "只改這一局，不改世界檔；撤回不會還原。名字不能修改。" : "")];
  if (c.faction_options.length) secs.push(cardSection("陣營", "factions", factionNodes(c), editing ? "第一個是主要陣營。" : ""));
  if (c.attrs.length) secs.push(cardSection("能力值", "attrs", [statGrid(c.attrs, c.path + ".")]));
  if (c.status.length) secs.push(cardSection("狀態", "status", [statGrid(c.status, c.path + ".status.")]));
  if (c.skills.length) secs.push(cardSection("技能", "skills", ownedGrid(c.skills, (s) => s.learned, c.path + ".skills.", "技能")));
  if (c.items) secs.push(cardSection("隨身物品", "items", ownedGrid(c.items, (i) => i.value > 0, "inv.", "物品")));
  if (c.inv?.length) secs.push(cardSection("身上的東西", "npcinv",
    [el("div", "small", c.inv.map((i) => i.name + (i.count > 1 ? `×${i.count}` : "")).join("、"))],
    "看得到的物品（藏起來的不列）。向對方買、討要時直接打字，說書人寫完後程式會照劇情調整雙方的物品。"));
  for (const r of c.rel || []) {
    const nodes = [statGrid(r.stats, `rel.${r.from}.${r.to}.`)];
    if (editing) {
      const tags = el("input");
      tags.value = r.tags.join("、");
      Object.assign(tags.dataset, { path: `rel.${r.from}.${r.to}.tags`, orig: tags.value, tags: "1" });
      tags.placeholder = "關係標籤，用頓號分隔";
      const l = el("label", "wide", "關係標籤");
      l.append(tags);
      nodes.push(l);
    } else if (r.tags.length) nodes.push(el("div", "small", "標籤：" + r.tags.join("、")));
    secs.push(cardSection(r.label, "rel" + (r.from === c.id ? "out" : "in"), nodes));
  }
  $("#card-body").replaceChildren(...secs);
  if (editing) $("#card-body").querySelector("textarea, input, select")?.focus();
}

async function exportCard() {
  const name = await LB.prompt("人物卡的檔名（存在 data\\cards；工坊可以「從人物卡匯入」，開新局時可以當自創主角）", card.name, { title: "匯出人物卡" });
  if (name === null) return;
  try {
    const r = await api("/api/card_export", { name: name.trim() || card.name, id: card.id });
    notice(`已匯出人物卡：data\\cards\\${r.file}`);
  } catch (e) { showCardError(e.message); }
}

function showCardError(msg) {
  $("#card-error").textContent = msg;
  $("#card-error").hidden = false;
}

async function saveCard() {
  const body = { id: card.id };
  const b = $("#card-body");
  const brief = b.querySelector('[data-field="brief"]');
  if (brief.value !== brief.dataset.orig) body.brief = brief.value;
  const desc = {};
  for (const t of b.querySelectorAll("[data-desc]")) if (t.value !== t.dataset.orig) desc[t.dataset.desc] = t.value;
  if (Object.keys(desc).length) body.desc = desc;
  const stats = {};
  for (const i of b.querySelectorAll("[data-path]")) {
    if (i.value === i.dataset.orig) continue;
    if (i.dataset.tags) stats[i.dataset.path] = i.value.split(/[、,，\s]+/).filter(Boolean);
    else if (i.dataset.text) stats[i.dataset.path] = i.value;
    else {
      const n = Number(i.value);
      if (i.value === "" || !Number.isFinite(n)) { showCardError(`「${i.previousElementSibling.textContent}」必須是數字`); return; }
      stats[i.dataset.path] = n;
    }
  }
  const fb = b.querySelector("[data-factions]");
  if (fb) {
    const orig = fb.dataset.orig ? fb.dataset.orig.split(",") : [];
    const on = [...fb.querySelectorAll("input:checked")].map((x) => x.value);
    const ids = [...orig.filter((x) => on.includes(x)), ...on.filter((x) => !orig.includes(x))];
    if (ids.join(",") !== fb.dataset.orig) stats[fb.dataset.factions] = ids;
  }
  if (Object.keys(stats).length) body.stats = stats;
  if (Object.keys(body).length === 1) { editing = false; renderCard(); return; }
  try {
    const r = await api("/api/card", body);
    view = r.view;
    card = r.card;
    editing = false;
    renderCard();
    buildNames();
    renderStory();
    renderSide();
  } catch (e) { showCardError(e.message); }
}

// === 結局後進入下一章 ===

async function nextChapter(n, file) {
  if (busy) return;
  setBusy(true, "準備下一章…");
  try {
    view = await api("/api/new", { scenario: n.id, legacy: file, protagonist: n.protagonist });
    buildNames();
    renderStory();
    renderSide();
  } catch (e) {
    notice(e.message);
  } finally {
    setBusy(false);
  }
}

// 儲存紀錄的清單（版面同主選單的「讀取紀錄」）：有名字的存檔可以覆蓋或刪除；自動存檔只列出來看
async function loadSaveList() {
  const list = await api("/api/saves");
  $("#save-list").replaceChildren(...list.map((s) => {
    const row = el("div", "save");
    const title = s.name === "autosave" ? "自動存檔" : s.name;
    const info = el("div", "info");
    info.append(el("div", "title", title), el("div", "small", (s.broken ? "（存檔損毀或格式不明）"
      : `${s.scenario_name}・${s.player}・${s.turns} 回合${s.ending ? "・已結局：" + s.ending : ""}`) + `　${s.time}`));
    row.append(info);
    if (s.name === "autosave") {
      row.append(el("span", "small", "每回合自動更新"));
      return row;
    }
    const over = el("button", "primary", "覆蓋");
    over.type = "button";
    over.dataset.op = "overwrite";
    over.onclick = async () => {
      if (await LB.confirm(`用目前的進度覆蓋「${title}」？原本的內容會被取代。`, { ok: "覆蓋" })) saveAs(s.name, true);
    };
    const del = el("button", "del", "刪除");
    del.type = "button";
    del.dataset.op = "delete";
    del.onclick = async () => {
      if (!(await LB.confirm(`刪除存檔「${title}」？這個動作無法復原。`, { ok: "刪除", danger: true }))) return;
      try {
        await api("/api/delete_save", { scenario: s.scenario, name: s.name });
        loadSaveList();
      } catch (e) { LB.alert(e.message); }
    };
    row.append(over, del);
    return row;
  }));
  if (!list.length) $("#save-list").append(el("div", "small", "（沒有存檔）"));
}

// 另存（name 空白時用目前時間）；同名時先問要不要覆蓋
async function saveAs(name, overwrite = false) {
  try {
    let r;
    try {
      r = await api("/api/save", { name, overwrite });
    } catch (e) {
      if (e.status !== 409 || !(await LB.confirm(`已經有名為「${e.data.name}」的存檔，要覆蓋嗎？`, { ok: "覆蓋" }))) throw e;
      r = await api("/api/save", { name, overwrite: true });
    }
    $("#save-name").value = "";
    $("#status-msg").textContent = `已存檔：${r.name}`;
    loadSaveList();
  } catch (e) { if (e.status !== 409) LB.alert(e.message); }
}

// 環境設定寫入後（顯示數值、成功率、劇情建議、除錯資訊）立即更新畫面，不必重新整理或重開局
async function onConfig() {
  if (!view) return;
  view.settings = await api("/api/settings", {});
  renderStory();
  renderSide();
  updateButtons();
}

// === 生命週期 ===

function onBeat(r) {
  if (!view) return;
  const was = view.engine.state;
  view.engine = r.engine;
  renderEngine(r.engine);
  if (was !== r.engine.state) updateButtons();
}

function onBeatFail() {
  $("#engine").className = "engine error";
  $("#engine").textContent = "已離線";
}

// 快捷鍵（只在遊戲畫面）：Ctrl+Z 撤回、Ctrl+Y／Ctrl+Shift+Z 重做、Ctrl+S 存檔對話框、Esc 關選單／取消待選行動／取消生成。
// 輸入框裡有字時，Ctrl+Z／Ctrl+Y 留給輸入框自己的復原
function onKey(e) {
  if (LB.current() !== "game") return;
  const dialogOpen = !!root.querySelector("dialog[open]");
  const k = e.key.toLowerCase();
  if (e.key === "Escape") {
    if (dialogOpen) return;   // 對話框自己會關
    if ($("#menu-pop") && !$("#menu-pop").hidden) return closeMenu();
    if (pending) return setPending(null);
    if (busy && !$("#btn-stop").hidden) { e.preventDefault(); stopTurn(); }
    return;
  }
  if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
  if (k === "s") {
    e.preventDefault();   // 不要跳出瀏覽器的「另存網頁」
    if (!dialogOpen && view) openDialog("dlg-saves");
    return;
  }
  if (dialogOpen) return;
  const t = e.target;
  const editing = t && (t.tagName === "TEXTAREA" || (t.tagName === "INPUT" && !["checkbox", "radio", "button"].includes(t.type)));
  if (editing && t.value) return;
  const redo = k === "y" || (k === "z" && e.shiftKey);
  if (k !== "z" && k !== "y") return;
  e.preventDefault();
  const btn = $(redo ? "#btn-redo" : "#btn-undo");
  if (!btn.disabled && !btn.hidden) btn.click();
}

// 停止目前的回合（連線失敗時提示，不留下未處理的 Promise）
function stopTurn() {
  api("/api/stop", {}).catch((e) => notice(e.message));
}

function bind() {
  $("#btn-send").onclick = () => submit({});
  $("#btn-stop").onclick = stopTurn;
  $("#btn-reroll").onclick = reroll;
  $("#btn-undo").onclick = () => simple("/api/undo");
  $("#btn-relgraph").onclick = () => openRelGraph().catch((e) => LB.alert(e.message));
  $("#btn-map").onclick = () => openMap().catch((e) => notice(e.message));
  LB.on("view", (v) => { view = v; buildNames(); renderStory(); renderSide(); });   // 環境設定改了這一局的說書人
  $("#relgraph-here").onchange = () => { if (relGraph) drawRelGraph(); };
  $("#btn-redo").onclick = () => simple("/api/redo");
  $("#btn-suggest").onclick = suggestNow;
  $("#btn-pending-clear").onclick = () => setPending(null);
  $("#input").addEventListener("keydown", (e) => {
    // isComposing：中文輸入法選字時按 Enter 不送出
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      if (!$("#btn-send").disabled) submit({});
    }
    if (e.key === "Escape" && pending) setPending(null);
  });
  // 左鍵點任何帶 data-ref 的東西：跳出行動選單；點別處關閉
  root.addEventListener("click", (e) => {
    const r = e.target.closest("[data-ref]");
    if (r && root.contains(r) && view) {
      e.preventDefault();
      openMenu(r.dataset.ref, r);
    } else if (!e.target.closest("#menu-pop")) {
      closeMenu();
    }
  });
  document.addEventListener("keydown", onKey);
  // 玩家自己捲動故事區時關閉選單（滾輪、觸控拖曳、按住捲軸）；版面改變（縮放、側欄重畫）造成的捲動不算，
  // 否則故事很長時，選單一打開就被那次捲動關掉
  const story = $("#story");
  for (const ev of ["wheel", "touchmove"]) story.addEventListener(ev, closeMenu, { passive: true });
  story.addEventListener("pointerdown", (e) => { if (e.target === story) closeMenu(); });
  $("#saveworld-ok").onclick = saveWorld;
  for (const b of root.querySelectorAll("#input-mode button")) b.onclick = () => { setInputMode(b.dataset.mode); $("#input").focus(); };
  $("#relay-copy").onclick = copyRelay;
  $("#relay-send").onclick = sendRelay;
  $("#relay-reset").onclick = resetRelay;
  $("#relay-cancel").onclick = () => api("/api/stop", {}).catch(() => {});
  $("#dlg-relay").addEventListener("cancel", (e) => e.preventDefault());   // Esc 不關（要取消請按「取消這一回合」）
  $("#card-export").onclick = exportCard;
  $("#card-known").onclick = () => markKnown(card.id);
  $("#btn-add-char").onclick = () => openAdd("character");
  $("#btn-add-item").onclick = () => openAdd("item");
  $("#btn-add-loc").onclick = () => openAdd("location");
  $("#add-ok").onclick = addNow;
  $("#edit-ok").onclick = editNow;
  for (const id of ["#add-body", "#edit-body"]) {   // 單行輸入欄按 Enter＝新增／儲存
    $(id).addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing && e.target.tagName === "INPUT") { e.preventDefault(); (id === "#add-body" ? addNow : editNow)(); }
    });
  }
  $("#saveworld-name").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); saveWorld(); } });
  for (const b of root.querySelectorAll("[data-open]")) b.onclick = () => openDialog(b.dataset.open);
  for (const d of root.querySelectorAll("dialog")) {
    for (const b of d.querySelectorAll('button[value="close"]')) b.onclick = () => d.close();
  }
  LB.on("config", () => { onConfig().catch(() => {}); });
  $("#btn-save").onclick = () => saveAs($("#save-name").value.trim());
  $("#save-name").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); $("#btn-save").click(); }
  });
  $("#btn-export").onclick = exportStory;
  $("#summon-ok").onclick = summonNow;
  $("#summon-reason").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); summonNow(); }
  });
  for (const b of root.querySelectorAll("#summon-quick button")) b.onclick = () => { $("#summon-reason").value = b.textContent; };
  $("#card-save").onclick = saveCard;
  $("#card-edit").onclick = () => { editing = true; renderCard(); };
  $("#card-cancel").onclick = () => { editing = false; renderCard(); };
  bindLayout();
}

// 每次進入遊戲畫面都向伺服器取最新狀態（主選單可能開了新局或讀了檔）
function onShow() {
  closeMenu();
  setPending(null);
  applyLayout();
  refresh().then(() => {
    $("#input").focus();
    if (view?.upgraded_from) notice(`這個存檔是舊格式（第 ${view.upgraded_from} 版），已自動升級；原檔備份為 .bak。`);
    for (const n of view?.load_notes || []) notice(n);   // 停用的項目、讀檔時的調整，一則一行
  }).catch((e) => notice("無法連線遊戲伺服器：" + e.message));
}

bind();
LB.onBeat(onBeat, onBeatFail);

// 離開遊戲畫面（主選單的開始新局、讀取紀錄、自訂工坊、離開遊戲）：進度每回合都已自動存檔，
// 只有說書人還在寫時先確認，確定就取消這一回合（整回合還原）
// silent：不問，只回答能不能直接離開（同步）；否則回傳 Promise（0.15.0 改用共用訊息框）
function canLeave(silent) {
  if (!busy || $("#btn-stop").hidden) return true;
  if (silent) return false;
  return LB.confirm("說書人還在寫這一回合，離開會取消這一回合（回到這回合開始前）。確定要離開嗎？", { ok: "離開" })
    .then((yes) => {
      if (yes) api("/api/stop", {}).catch(() => {});
      return yes;
    });
}

return { show: onShow, canLeave, openSaves: () => { if (view) openDialog("dlg-saves"); }, openSaveWorld };
})();
