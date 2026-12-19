"use strict";
// 單一頁面的共用部分：API 呼叫、心跳、介面設定、畫面切換、共用元件（折疊標題、ⓘ 說明、延遲存檔）。
// 三個畫面（主選單 Menu、遊戲 Game、工坊 Workshop）各自在 web_menu.js、web_game.js、web_workshop.js，
// 每個都包在自己的作用域裡，只操作自己的容器（#scr-menu、#scr-game、#scr-workshop）；
// 環境設定是三個畫面共用的視窗（web_settings.js，#dlg-env）。

const LB = (() => {
  // keepalive：關閉視窗時送出的最後一次存檔（瀏覽器在頁面卸載後仍會送完）
  async function api(path, body, { keepalive = false } = {}) {
    const opt = body === undefined ? {} : {
      method: "POST", keepalive,
      headers: { "Content-Type": "application/json", "X-LoreBox": "1" },
      body: JSON.stringify(body),
    };
    const r = await fetch(path, opt);
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(data.error || `HTTP ${r.status}`), { status: r.status, data });
    return data;
  }

  // 視窗 id 存在 sessionStorage，重新整理時沿用，伺服器才不會誤以為視窗關了
  function clientId() {
    const key = "lorebox-client";
    let id = sessionStorage.getItem(key);
    if (!id) {
      id = "app-" + Math.random().toString(36).slice(2) + Date.now().toString(36);
      sessionStorage.setItem(key, id);
    }
    return id;
  }

  // 介面設定（主題、字型、大小）：{theme, vars}，見 sys_config.py 的 ui_style。心跳回應附帶目前的設定。
  // 主選單在介面設定分頁預覽時把 LB.uiPreview 設為 true，暫停套用伺服器的設定。
  let uiKey = "";
  function applyUi(ui, force = false) {
    if (!ui || (LB.uiPreview && !force)) return;
    const key = JSON.stringify(ui);
    if (key === uiKey && !force) return;
    uiKey = key;
    const r = document.documentElement;
    r.dataset.theme = ui.theme;
    for (const [k, v] of Object.entries(ui.vars)) r.style.setProperty(k, v);
  }

  // 心跳：伺服器在視窗關閉後才結束。每個畫面都可以註冊 onBeat(回應)、onFail(錯誤)
  const beatListeners = [];
  function onBeat(ok, fail) { beatListeners.push({ ok, fail }); }
  function lifecycle() {
    const client = clientId();
    const beat = () => api("/api/heartbeat", { client, page: "app" })
      .then((r) => { applyUi(r.ui); for (const l of beatListeners) l.ok && l.ok(r); })
      .catch((e) => { for (const l of beatListeners) l.fail && l.fail(e); });
    beat();
    setInterval(beat, 3000);
    window.addEventListener("pagehide", () => {
      fetch("/api/bye", {
        method: "POST", keepalive: true,
        headers: { "Content-Type": "application/json", "X-LoreBox": "1" },
        body: JSON.stringify({ client }),
      });
    });
  }

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }

  // 彈出選單貼著被點的東西出現，並且整個留在視窗內（太高時捲動）。所有彈出選單都用這個。
  // 介面縮放是 body { zoom }：getBoundingClientRect 與 innerWidth 是畫面上的像素，
  // style.left／top 與 max-height 卻會再乘上 zoom，所以設定前要除以 zoom。
  function place(pop, anchor, gap = 4) {
    const z = parseFloat(getComputedStyle(document.body).zoom) || 1;
    const margin = 6;
    pop.style.maxHeight = (innerHeight - margin * 2) / z + "px";
    pop.style.overflowY = "auto";
    pop.style.left = "0px";
    pop.style.top = "0px";
    const p = pop.getBoundingClientRect();   // 畫面像素（已含 zoom）
    const r = anchor.getBoundingClientRect();
    const left = Math.max(margin, Math.min(r.left, innerWidth - p.width - margin));
    const below = r.bottom + gap;
    const top = below + p.height <= innerHeight - margin ? below
      : r.top - gap - p.height >= margin ? r.top - gap - p.height
      : Math.max(margin, innerHeight - margin - p.height);
    pop.style.left = left / z + "px";
    pop.style.top = top / z + "px";
  }

  // === 共用元件 ===

  // 畫面之間的通知：emit("config", env)＝環境設定寫入了（遊戲畫面據此立即更新）；emit("layout-reset")
  const listeners = {};
  function on(name, fn) { (listeners[name] ||= []).push(fn); }
  function emit(name, data) { for (const fn of listeners[name] || []) fn(data); }

  // 延遲自動存檔：later(key, fn) 在停止輸入 delay 毫秒後執行 fn；換了 key（例如切換到別的檔案）時，
  // 先立即執行上一個 key 待存的 fn，不會把 A 檔的修改寫進 B 檔，也不遺失最後一秒的輸入。
  // flush() 立即執行待存的 fn（切換檔案、回主選單、關閉視窗前呼叫）；關閉視窗時 fn 會收到 {keepalive: true}。
  const savers = [];
  function saver(delay = 1000) {
    let pending = null;   // {key, fn, timer}
    function flush(opts = {}) {
      if (!pending) return Promise.resolve();
      const p = pending;
      pending = null;
      clearTimeout(p.timer);
      return Promise.resolve().then(() => p.fn(opts));
    }
    // 計時器與換檔時自動執行：沒有人等這個 Promise，失敗只記在主控台（fn 自己負責顯示錯誤）
    const autoFlush = () => flush().catch((e) => console.error(e));
    function later(key, fn, wait = delay) {
      if (pending && pending.key !== key) autoFlush();
      if (pending) clearTimeout(pending.timer);
      pending = { key, fn, timer: setTimeout(autoFlush, wait) };
    }
    const s = { later, flush, busy: () => !!pending, key: () => pending?.key };
    savers.push(s);
    return s;
  }
  saver.flushAll = () => Promise.all(savers.map((s) => s.flush()));   // 離開遊戲前
  window.addEventListener("pagehide", () => { for (const s of savers) s.flush({ keepalive: true }); });

  // 只採用最後一次請求的結果（同一件事連續送出時，較早的回應晚到也不會蓋掉新的）
  function latest() {
    let n = 0;
    return async (promise) => {
      const mine = ++n;
      const r = await promise;
      if (mine !== n) throw Object.assign(new Error("stale"), { stale: true });
      return r;
    };
  }

  // 折疊標題：點標題右側的按鈕收合整個區塊（section、fieldset），狀態記在瀏覽器（key 相同的區塊共用狀態）。
  // head 是標題元素（h3、legend…），box 是要收合的容器（預設為 head 的父元素）。
  // closed：玩家還沒收合／展開過時的預設狀態（標題上寫 data-folded）
  function foldable(head, key, box = head.parentElement, closed0 = head.hasAttribute("data-folded")) {
    if (head.querySelector(":scope > .fold")) return;
    const b = el("button", "fold", "");
    b.type = "button";
    b.title = "收合／展開";
    const folds = store.get("folds", {});
    const set = (closed) => {
      box.classList.toggle("folded", closed);
      b.textContent = closed ? "▸" : "▾";
    };
    set(folds[key] ?? closed0);
    b.onclick = (e) => {
      e.preventDefault();
      const closed = !box.classList.contains("folded");
      set(closed);
      store.set("folds", { ...store.get("folds", {}), [key]: closed });
    };
    head.append(b);
  }

  // 「ⓘ」說明：滑鼠移上去時顯示；點一下（觸控螢幕）或按 Enter／空白鍵固定顯示，再點一次或點旁邊就關閉。
  // 聚焦時不自動顯示（0.14.1）：對話框打開時會自動聚焦第一個可聚焦的東西，常常就是標題旁的 ⓘ，說明就整段攤開了。
  // 提示框放在最上層的對話框裡（否則會被對話框蓋住）。
  let tip = null, pinned = null;
  const hideTip = () => { if (tip) tip.hidden = true; };
  document.addEventListener("click", (e) => {
    if (pinned && !pinned.contains(e.target)) { pinned = null; hideTip(); }
  });
  function info(text) {
    const s = el("span", "info", "ⓘ");
    s.tabIndex = 0;
    s.setAttribute("role", "button");
    s.setAttribute("aria-label", text);
    const show = () => {
      tip ||= el("div", "lb-tip");
      (s.closest("dialog[open]") || document.body).append(tip);
      tip.textContent = text;
      tip.hidden = false;
      place(tip, s);
    };
    const hide = () => { if (pinned !== s) hideTip(); };
    const toggle = (e) => {
      e.preventDefault();      // ⓘ 在 label、summary 裡時不要連帶勾選或展開
      e.stopPropagation();
      if (pinned === s && tip && !tip.hidden) { pinned = null; hideTip(); } else { pinned = s; show(); }
    };
    s.addEventListener("mouseenter", show);
    s.addEventListener("mouseleave", hide);
    s.addEventListener("blur", () => { if (pinned === s) pinned = null; hideTip(); });
    s.addEventListener("click", toggle);
    s.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") toggle(e); });
    return s;
  }

  // 對話框外框（0.14.0 Dialog）：標題（＋ⓘ）與右上角的 ✕ 放在同一列 .dlg-head，內容在中間，按鈕在底部。
  // 已經自己寫了標題列（.dlg-head、header）的對話框不動。✕ 等同按 Esc（returnValue 是 cancel）
  function dialogHead(dlg) {
    if (dlg.dataset.head || dlg.querySelector(":scope > .dlg-head, :scope > header, :scope > form > .dlg-head")) return;
    const h = dlg.querySelector(":scope > :is(h2, h3), :scope > form > :is(h2, h3)");
    if (!h) return;
    dlg.dataset.head = "1";
    const head = el("div", "dlg-head");
    h.before(head);
    const x = el("button", "mini dlg-x", "✕");
    x.type = "button";
    x.title = "關閉";
    x.onclick = () => dlg.close("cancel");
    head.append(h, x);
  }

  // 把容器裡寫在 data-info 的說明換成標題旁的 ⓘ；有 data-fold 的標題加上折疊按鈕（key＝data-fold 的值）。可以重複呼叫。
  function decorate(rootEl) {
    for (const d of rootEl.querySelectorAll("dialog")) dialogHead(d);
    for (const h of rootEl.querySelectorAll("[data-info]")) {
      h.append(" ", info(h.dataset.info));
      h.removeAttribute("data-info");
    }
    for (const h of rootEl.querySelectorAll("[data-fold]")) {
      foldable(h, h.dataset.fold);
      h.removeAttribute("data-fold");   // 重複呼叫不會加第二個折疊按鈕
    }
  }

  // 共用的訊息框（0.15.0）：取代瀏覽器內建的 alert／confirm／prompt（位置偏上、字不跟著介面縮放、不好看）。
  // 都回傳 Promise：alert → undefined；confirm → true／false；prompt → 文字或 null（取消）。
  // 同時有好幾個時依序顯示。Enter＝確定（prompt 的多行輸入除外）、Esc 或 ✕＝取消。
  let askChain = Promise.resolve();
  function ask(kind, msg, opts = {}) {
    const run = () => new Promise((resolve) => {
      const dlg = el("dialog", "lb-ask" + (opts.danger ? " danger" : ""));
      dlg.dataset.kind = kind;
      const head = el("div", "dlg-head");
      const h = el("h3", null, opts.title || { alert: "提示", confirm: "確認", prompt: "請輸入" }[kind]);
      const x = el("button", "mini dlg-x", "✕");
      x.type = "button";
      x.title = "關閉";
      x.onclick = () => dlg.close("cancel");
      head.append(h, x);
      const body = el("div", "lb-ask-msg", String(msg ?? ""));
      dlg.append(head, body);
      let input = null;
      if (kind === "prompt") {
        input = el(opts.multiline ? "textarea" : "input", "lb-ask-input");
        if (!opts.multiline) input.type = "text";
        input.value = opts.value ?? "";
        if (opts.placeholder) input.placeholder = opts.placeholder;
        dlg.append(input);
      }
      const btns = el("div", "dlg-btns");
      const ok = el("button", "primary", opts.ok || "確定");
      ok.type = "button";
      ok.dataset.ask = "ok";
      ok.onclick = () => dlg.close("ok");
      if (kind !== "alert") {
        const cancel = el("button", null, opts.cancel || "取消");
        cancel.type = "button";
        cancel.dataset.ask = "cancel";
        cancel.onclick = () => dlg.close("cancel");
        btns.append(cancel);
      }
      btns.prepend(ok);
      dlg.append(btns);
      dlg.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.isComposing && !(input && input.tagName === "TEXTAREA") && e.target.tagName !== "BUTTON") {
          e.preventDefault();
          dlg.close("ok");
        }
      });
      dlg.addEventListener("close", () => {
        const yes = dlg.returnValue === "ok";
        dlg.remove();
        resolve(kind === "confirm" ? yes : kind === "prompt" ? (yes ? input.value : null) : undefined);
      });
      document.body.append(dlg);
      dlg.showModal();
      (input || ok).focus();
      if (input && !opts.multiline) input.select();
    });
    const p = askChain.then(run, run);
    askChain = p.catch(() => {});
    return p;
  }
  const alertBox = (msg, opts) => ask("alert", msg, opts);
  const confirmBox = (msg, opts) => ask("confirm", msg, opts);
  const promptBox = (msg, value = "", opts = {}) => ask("prompt", msg, { ...opts, value });

  // 提示框放在 anchor 的左側或右側（side＝"left"／"right"），放不下時換到另一側；上下對齊 anchor 並留在視窗內。
  // 用於側欄人物卡的人際關係提示框（不遮住卡片本身）。zoom 換算同 place。
  function placeSide(pop, anchor, side, gap = 8) {
    const z = parseFloat(getComputedStyle(document.body).zoom) || 1;
    const margin = 6;
    pop.style.left = "0px";
    pop.style.top = "0px";
    const p = pop.getBoundingClientRect();
    const r = anchor.getBoundingClientRect();
    const leftPos = r.left - gap - p.width;
    const rightPos = r.right + gap;
    const fitsLeft = leftPos >= margin;
    const fitsRight = rightPos + p.width <= innerWidth - margin;
    let left = side === "left" ? (fitsLeft || !fitsRight ? leftPos : rightPos) : (fitsRight || !fitsLeft ? rightPos : leftPos);
    left = Math.max(margin, Math.min(left, innerWidth - p.width - margin));
    const top = Math.max(margin, Math.min(r.top, innerHeight - margin - p.height));
    pop.style.left = left / z + "px";
    pop.style.top = top / z + "px";
  }

  // 版面記憶（欄寬、面板收合）：存在瀏覽器裡，遊戲用專屬的瀏覽器設定檔，關掉再開也會保留
  const store = {
    get(key, dflt) {
      try { const v = JSON.parse(localStorage.getItem("lorebox." + key)); return v ?? dflt; } catch (e) { return dflt; }
    },
    set(key, v) { localStorage.setItem("lorebox." + key, JSON.stringify(v)); },
  };

  // === 畫面切換：網址的 #menu、#game、#workshop ===
  const SCREENS = ["menu", "game", "workshop"];
  let current = null;
  function screens() { return { menu: Menu, game: Game, workshop: Workshop }; }

  // 畫面的 canLeave 可以回傳 Promise（要先問玩家時，0.15.0）：這時 show 也回傳 Promise
  function show(name, opts = {}) {
    if (!SCREENS.includes(name)) name = "menu";
    const all = screens();
    if (current && current !== name && !opts.force) {
      const ok = all[current].canLeave();
      if (ok instanceof Promise) {
        history.replaceState(null, "", "#" + current);
        return ok.then((yes) => yes && show(name, { ...opts, force: true }));
      }
      if (!ok) {
        history.replaceState(null, "", "#" + current);
        return false;
      }
    }
    for (const s of SCREENS) document.getElementById("scr-" + s).hidden = s !== name;
    const first = current !== name;
    current = name;
    if (location.hash !== "#" + name) history.replaceState(null, "", "#" + name);
    document.title = { menu: APP.title, game: APP.title, workshop: `${APP.name} 工坊` }[name];
    emit("screen", name);
    all[name].show(opts, first);
    return true;
  }

  // 目前的畫面能不能離開（例如說書人還在寫時先確認）；離開遊戲前用。回傳 Promise<boolean>
  async function canLeave() { return !current || await screens()[current].canLeave(); }

  const meta = (n) => document.querySelector(`meta[name="${n}"]`)?.content || "";
  const APP = { name: meta("app-name"), version: meta("app-version"), title: document.title };

  // 按鈕符號：照按鈕文字加上 data-ico，由 CSS 的 ::before 顯示（textContent 不變，螢幕閱讀器與測試照舊讀文字）。
  // 畫面內容常重畫：MutationObserver 的回呼在畫面重繪之前執行，符號和按鈕同時出現，版面不會晚一步跳動。
  // 文字改了會跟著換或拿掉（設定 data-ico 是屬性變更，不會再觸發回呼）。
  const ICONS = { 撤回: "↶", 重做: "↷", 重寫敘事: "⟳", 給我建議: "✦", 送出: "➤", 開始新局: "▶", 儲存紀錄: "⬇",
    讀取紀錄: "⬆", 匯出: "⇪", 修改: "✎", 編輯: "✎", 重新命名: "✎", 刪除: "✕", 移除: "✕", 永久刪除: "✕", 還原: "↺",
    環境設定: "⚙", 自訂工坊: "⚒", 離開遊戲: "⏻", 圖鑑: "❖" };
  function icons(rootEl) {
    for (const b of rootEl.querySelectorAll("button")) {
      const ic = ICONS[b.textContent.trim()];
      if (ic) { if (b.dataset.ico !== ic) b.dataset.ico = ic; } else if (b.dataset.ico) delete b.dataset.ico;
    }
  }
  new MutationObserver(() => icons(document.body))
    .observe(document.documentElement, { childList: true, subtree: true, characterData: true });

  function start() {
    window.addEventListener("hashchange", () => show(location.hash.slice(1)));
    window.addEventListener("beforeunload", (e) => { if (current && !screens()[current].canLeave(true)) e.preventDefault(); });
    lifecycle();
    icons(document.body);
    decorate(document.body);   // 各畫面先處理自己的；剩下的（主選單、工坊、共用對話框）在這裡換成 ⓘ
    show(location.hash.slice(1) || "menu");
  }

  const LB = { api, el, APP, applyUi, uiPreview: false, onBeat, store, place, show, start, current: () => current, canLeave,
    placeSide, on, emit, saver, latest, foldable, info, decorate, alert: alertBox, confirm: confirmBox, prompt: promptBox,
    dialogs: { alert: alertBox, confirm: confirmBox, prompt: promptBox } };   // dialogs：測試把 LB.confirm 換掉時仍可用原本的
  return LB;
})();
