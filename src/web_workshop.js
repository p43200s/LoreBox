"use strict";

const Workshop = (() => {
const root = document.getElementById("scr-workshop");
const $ = (sel) => root.querySelector(sel);

// 工坊的通用表單：依欄位定義（schema）產生表單，直接修改資料物件的副本。
// 表單只動 schema 列出的欄位，其他欄位原樣保留；JSON 模式可以編輯全部內容。
//
// 欄位定義：{key: "a.b", label, type, note, optional, ...}
//   multi 的 collapse：只勾一個時存成字串（多個時是陣列）
//   type：text、textarea（rows）、int、bool（default 為沒寫時的值）、select（options: [[值, 文字]]，num: 值為數字）、
//         tri（未設定／是／否）、lines（每行一項的字串陣列）、json、table、section（分組標題，可折疊，note 放在 ⓘ）、
//         counts（{ID: 數量}，例如起始物品；min 是數量下限，預設 1）、stances（陣營之間的立場表）、
//         weights（{名稱: 權重}，例如天氣權重；名稱自由輸入，權重是 0 以上的數字）
//   multi 的 ordered：保留勾選的先後，第一個標「主要」（人物的陣營）
//   expr／tpl：可以寫運算式／含 {運算式} 的文字（有自動完成與即時檢查；type value 預設是 expr，expr: false 取消）；
//   exprCheck: false：只自動完成、不檢查（例如效果的值也可以是「+標籤」、狀態選項）
//   note：短的顯示在欄位下方，長的放在標題旁的 ⓘ
//   每個欄位、表格的每一列與每一格都有 data-fp（欄位位置，例如 exits.1.when），驗證錯誤據此標紅
//   optional：清空時刪除這個鍵（int、text、select、json 預設都是 optional）
//   table：columns: [{key, label, type, options, width, default}]；
//          keyed: {label, type, options} 表示資料是物件（每列的鍵是物件的鍵）；
//          array: true 表示每列是陣列（columns 的 key 是索引）；
//          toRow / fromRow：自訂資料與列物件的轉換；
//          欄位 type sub：格子裡是按鈕，點開小視窗用 schema(row) 編輯這一列的其他欄位（分級、效果、選項…，
//          不必手打 JSON），按鈕上顯示已填的項目（summary(row) 可自訂）；
//          欄位 type button：格子裡是按鈕（text、title、onClick(row)）；
//          fixed: true：列數固定（沒有刪除、上下移、新增；例如角色表，每一列是一個檔案）

// 這次在工坊裡按「新增」或「複製」加的清單項目：改名稱時 ID 照樣跟著名稱（還沒有地方用到它），見 table 的 origName
const freshRows = new WeakSet();

const Forms = (() => {
  const el = LB.el;
  // 外部掛上的輔助：expr(input, kind) 運算式自動完成與即時檢查、names(getInput, kind) 「{…}」可用名稱按鈕、
  // long(getInput, title, kind) 長文字的「⤢」按鈕（在大視窗裡編輯）
  const hooks = {};

  // 哪些欄位可以寫運算式（expr）或含 {運算式} 的文字（tpl）：type value，或依鍵名判斷；欄位也可以自己標 expr、tpl
  const EXPR_KEY = /(^|\.)(when|requires|exit_when|chance|dc|bonus|grow|adv)$/;
  const TPL_KEY = /(^|\.)(fact|deny_text|reveal_text)$/;
  function exprKind(f) {
    if (f.expr === false) return null;
    const plain = !f.type || f.type === "text" || f.type === "textarea";
    if (f.expr || f.type === "value" || (EXPR_KEY.test(f.key || "") && plain)) return "expr";
    if (f.tpl || (TPL_KEY.test(f.key || "") && plain)) return "tpl";
    return null;
  }

  function getPath(obj, key) {
    let n = obj;
    for (const p of key.split(".")) {
      if (n == null || typeof n !== "object") return undefined;
      n = n[p];
    }
    return n;
  }

  // value 為 undefined 時刪除這個鍵，並移除因此變空的上層物件
  function setPath(obj, key, value) {
    const parts = key.split(".");
    const chain = [obj];
    let n = obj;
    for (const p of parts.slice(0, -1)) {
      if (n[p] == null || typeof n[p] !== "object" || Array.isArray(n[p])) {
        if (value === undefined) return;
        n[p] = {};
      }
      n = n[p];
      chain.push(n);
    }
    const last = parts[parts.length - 1];
    if (value === undefined) {
      delete n[last];
      for (let i = chain.length - 1; i > 0; i--) {
        if (Object.keys(chain[i]).length) break;
        delete chain[i - 1][parts[i - 1]];
      }
    } else {
      n[last] = value;
    }
  }

  function options(sel, opts, value) {
    const vals = opts.map((o) => String(o[0]));
    const list = [...opts];
    if (value !== undefined && value !== null && value !== "" && !vals.includes(String(value))) {
      list.push([value, `${value}（不存在）`]);
    }
    for (const [v, text] of list) {
      const o = el("option", null, text);
      o.value = String(v);
      o.selected = String(v) === String(value ?? "");
      sel.append(o);
    }
  }

  // 建立單一輸入元件；get() 讀出值（undefined 表示刪除），bad 為格式錯誤
  function control(f, value, onInput) {
    const t = f.type || "text";
    let input;
    let get;
    if (t === "textarea") {
      input = el("textarea");
      input.rows = f.rows || 3;
      input.value = value ?? "";
      get = () => (input.value === "" && f.optional !== false ? undefined : input.value);
    } else if (t === "int") {
      input = el("input");
      input.type = "number";
      input.value = value ?? "";
      if (f.placeholder !== undefined) input.placeholder = f.placeholder;
      get = () => {
        if (input.value.trim() === "") return undefined;
        const n = Number(input.value);
        if (!Number.isInteger(n)) throw new Error(`${f.label || f.key}：必須是整數`);
        return n;
      };
    } else if (t === "monthday" && f.months?.length) {
      // [月, 日]（例如生日）：月份下拉＋日；舊的「一年中的第幾天」讀進來時換算成月／日
      input = el("span", "monthday");
      const sel = el("select");
      const day = el("input");
      day.type = "number";
      day.min = 1;
      let m = "", d = "";
      if (Array.isArray(value)) [m, d] = value;
      else if (Number.isInteger(value)) {
        let rest = value;
        m = 1;
        while (m < f.months.length && rest > (f.months[m - 1].days || 0)) rest -= f.months[m - 1].days || 0, m++;
        d = rest;
      }
      options(sel, [["", "（未設定）"], ...f.months.map((x, i) => [String(i + 1), x.name || `${i + 1} 月`])], String(m ?? ""));
      day.value = d ?? "";
      day.placeholder = "日";
      input.append(sel, day);
      get = () => {
        if (sel.value === "" && day.value.trim() === "") return undefined;
        const n = Number(day.value);
        if (sel.value === "" || !Number.isInteger(n) || n < 1) throw new Error(`${f.label || f.key}：請選月份並填日（從 1 起）`);
        const max = f.months[Number(sel.value) - 1].days;
        if (Number.isInteger(max) && n > max) throw new Error(`${f.label || f.key}：${f.months[Number(sel.value) - 1].name || sel.value + " 月"}只有 ${max} 天`);
        return [Number(sel.value), n];
      };
    } else if (t === "monthday") {   // 沒有月份：一年中的第幾天
      input = el("input");
      input.type = "number";
      input.value = Array.isArray(value) ? "" : value ?? "";
      get = () => {
        if (input.value.trim() === "") return undefined;
        const n = Number(input.value);
        if (!Number.isInteger(n)) throw new Error(`${f.label || f.key}：必須是整數`);
        return n;
      };
    } else if (t === "bool") {
      input = el("input");
      input.type = "checkbox";
      const dflt = f.default ?? false;
      input.checked = value ?? dflt;
      get = () => (input.checked === dflt && f.optional !== false ? undefined : input.checked);
    } else if (t === "aistep") {
      // 數值的 ai（0.14.0）：勾選＝AI 可依劇情調整；數字＝一回合最多增減多少（空白＝全距的 10%）
      input = el("span", "aistep");
      const on = el("input"), n = el("input");
      on.type = "checkbox";
      n.type = "number";
      n.min = 1;
      n.placeholder = "10%";
      on.checked = !!value;
      n.value = value && typeof value === "object" && value.step ? value.step : "";
      n.disabled = !on.checked;
      on.addEventListener("change", () => { n.disabled = !on.checked; });
      input.append(on, n);
      get = () => {
        if (!on.checked) return undefined;
        if (n.value.trim() === "") return true;
        const v = Number(n.value);
        if (!Number.isInteger(v) || v < 1) throw new Error(`${f.label || f.key}：一回合的上限必須是正整數`);
        return { step: v };
      };
    } else if (t === "tri") {
      input = el("select");
      options(input, [["", "（未設定）"], ["true", f.yes || "是"], ["false", f.no || "否"]],
        value === undefined ? "" : String(value));
      get = () => (input.value === "" ? undefined : input.value === "true");
    } else if (t === "select" && f.dflt !== undefined) {
      // 有預設值的選單（0.13.1）：選項完整列出、沒寫時選中預設值；選回預設值時不寫進檔案
      input = el("select");
      const opts = typeof f.options === "function" ? f.options() : f.options;
      options(input, opts, value ?? f.dflt);
      get = () => (input.value === String(f.dflt) ? undefined : f.num ? Number(input.value) : input.value);
    } else if (t === "select") {
      input = el("select");
      const opts = typeof f.options === "function" ? f.options() : f.options;
      const list = (o) => (f.required ? o : [["", f.empty || "（未設定）"], ...o]);
      options(input, list(opts), value);
      // 選項來自同一份資料的其他欄位時（例如月份的季節），打開選單前重新讀選項：剛新增的季節不必重新整理就看得到（0.15.0）
      if (typeof f.options === "function") {
        input.addEventListener("focus", () => {
          const v = input.value;
          input.replaceChildren();
          options(input, list(f.options()), v);
        });
      }
      get = () => (input.value === "" ? undefined : f.num ? Number(input.value) : input.value);
    } else if (t === "lines") {
      input = el("textarea");
      input.rows = f.rows || 4;
      input.value = (value || []).join("\n");
      get = () => {
        const v = input.value.split("\n").map((s) => s.trim()).filter(Boolean);
        return v.length || f.optional === false ? v : undefined;
      };
    } else if (t === "json") {
      input = el(f.inline ? "input" : "textarea");
      if (f.inline) input.type = "text"; else input.rows = f.rows || 3;
      input.value = value === undefined ? "" : JSON.stringify(value);
      input.spellcheck = false;
      input.classList.add("mono");
      get = () => {
        if (input.value.trim() === "") return undefined;
        try { return JSON.parse(input.value); } catch (e) {
          throw new Error(`${f.label || f.key}：JSON 格式錯誤`);
        }
      };
    } else if (t === "csv") {
      // 字串陣列，用逗號（全形半形皆可）分隔，適合關鍵字、標籤
      input = el("input");
      input.type = "text";
      input.value = (value || []).join("，");
      if (f.placeholder) input.placeholder = f.placeholder;
      get = () => {
        const v = input.value.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
        return v.length ? v : undefined;
      };
    } else if (t === "value") {
      // 數字、true／false，或運算式字串（效果值、機率、難度等）
      // 物件、陣列、null（例如 mode、weather 效果）以 JSON 顯示與讀取
      input = el("input");
      input.type = "text";
      input.value = value === undefined ? "" : value !== null && typeof value !== "object" ? String(value) : JSON.stringify(value);
      if (f.placeholder !== undefined) input.placeholder = f.placeholder;
      input.classList.add("mono");
      get = () => {
        const s = input.value.trim();
        if (s === "") return undefined;
        if (s === "true" || s === "false") return s === "true";
        if (/^-?\d+(\.\d+)?$/.test(s)) return Number(s);
        if (s === "null" || /^[{[]/.test(s)) {
          try { return JSON.parse(s); } catch (e) { throw new Error(`${f.label || f.key}：JSON 格式錯誤`); }
        }
        return s;
      };
    } else if (t === "multi") {
      // 多選（例如可用地點）：值是陣列
      input = el("div", "multi");
      const opts = typeof f.options === "function" ? f.options() : f.options;
      // f.all：最前面多一個「全部」，勾了存成 true（例如劇本繼承的 id_list_or_all），其他選項變灰
      const allBox = f.all ? el("input") : null;
      if (allBox) {
        allBox.type = "checkbox";
        allBox.className = "all";
        allBox.checked = value === true;
        const lab = el("label", "all");
        lab.append(allBox, " " + (f.all === true ? "全部" : f.all));
        input.append(lab);
      }
      const cur = (Array.isArray(value) ? value : value == null || value === true ? [] : [value]).map(String);
      const list = [...opts, ...cur.filter((v) => !opts.some((o) => String(o[0]) === v)).map((v) => [v, `${v}（不存在）`])];
      for (const [v, text] of list) {
        const lab = el("label");
        const cb = el("input");
        cb.type = "checkbox";
        cb.value = String(v);
        cb.checked = cur.includes(String(v));
        lab.append(cb, " " + text);
        input.append(lab);
      }
      if (f.onAdd) {   // 例如角色的招式：直接新增一個選項（存進對應的清單檔），新增後勾起來
        const add = el("button", "mini add", f.addText || "＋新增");
        add.type = "button";
        add.onclick = async () => {
          const r = await f.onAdd();
          if (!r) return;
          const lab = el("label");
          const cb = el("input");
          Object.assign(cb, { type: "checkbox", value: String(r[0]), checked: true });
          lab.append(cb, " " + r[1]);
          input.insertBefore(lab, add);
          input.dispatchEvent(new Event("change", { bubbles: true }));
        };
        input.append(add);
      }
      let order = [...cur];
      const mark = () => { for (const lab of input.children) lab.classList.toggle("primary", lab.firstChild.value === order[0]); };
      const dim = () => { for (const cb of input.querySelectorAll("input:not(.all)")) cb.disabled = !!allBox?.checked; };
      dim();
      get = () => {
        dim();
        if (allBox?.checked) return true;
        const v = [...input.querySelectorAll("input:not(.all):checked")].map((c) => c.value);
        if (f.ordered) {   // 原有的照原順序，新勾的排在後面
          order = [...order.filter((x) => v.includes(x)), ...v.filter((x) => !order.includes(x))];
          mark();
          return order.length ? [...order] : undefined;
        }
        if (f.collapse && v.length === 1) return v[0];   // 例如行動的 target：只選一種時存成字串
        return v.length ? v : undefined;
      };
      if (f.ordered) mark();
    } else if (t === "counts") {
      // {ID: 數量}：每列一個下拉選單＋數量；選單裡的事件往上冒泡到 input，由下方的 handler 讀出
      input = el("div", "counts");
      const opts = typeof f.options === "function" ? f.options() : f.options;
      const rows = Object.entries(value && typeof value === "object" && !Array.isArray(value) ? value : {});
      const fire = () => input.dispatchEvent(new Event("change"));
      const draw = () => {
        input.replaceChildren(...rows.map((r, i) => {
          const line = el("div", "crow");
          const sel = el("select");
          options(sel, opts, r[0]);
          sel.onchange = () => { r[0] = sel.value; };
          const n = el("input");
          Object.assign(n, { type: "number", min: f.min ?? 1, value: r[1] });
          n.oninput = () => { r[1] = n.value.trim() === "" ? NaN : Number(n.value); };
          const del = el("button", "mini del", "✕");
          del.type = "button";
          del.title = "移除";
          del.onclick = () => { rows.splice(i, 1); draw(); fire(); };
          line.append(del, sel, n);
          return line;
        }));
        const add = el("button", "mini add", "＋ " + (f.addLabel || "物品"));
        add.type = "button";
        add.disabled = !opts.length;
        add.onclick = () => {
          const free = opts.find(([v]) => !rows.some((r) => r[0] === String(v))) || opts[0];
          rows.push([String(free[0]), Math.max(f.min ?? 1, 1)]);
          draw();
          fire();
        };
        input.append(add);
      };
      draw();
      get = () => {
        const o = {};
        for (const [k, n] of rows) {
          if (!Number.isInteger(n) || n < (f.min ?? 1)) throw new Error(`${f.label || f.key}：「${k}」的數量必須是 ${f.min ?? 1} 以上的整數`);
          o[k] = n;
        }
        return Object.keys(o).length ? o : undefined;
      };
    } else if (t === "summon") {
      // 安排出場：可以（不寫）／不能（false）／有條件（{when, deny_text}），選「有條件」才顯示另兩欄
      input = el("div", "summon");
      const sel = el("select");
      const cond = value && typeof value === "object";
      options(sel, [["", "可以"], ["false", "不能"], ["cond", "有條件"]], cond ? "cond" : value === false ? "false" : "");
      const when = el("input");
      Object.assign(when, { type: "text", value: cond ? value.when ?? "" : "", placeholder: "條件，例如 npc.信任 >= 25（npc 是這個人物）" });
      when.classList.add("mono");
      const deny = el("input");
      Object.assign(deny, { type: "text", value: cond ? value.deny_text ?? "" : "", placeholder: "不成立時的說明，例如 {npc.name}現在不會應你的安排而來" });
      const show = () => { when.hidden = deny.hidden = sel.value !== "cond"; };
      sel.addEventListener("change", show);
      show();
      input.append(sel, when, deny);
      get = () => {
        if (sel.value === "false") return false;
        if (sel.value !== "cond") return undefined;
        if (!when.value.trim()) throw new Error(`${f.label}：選「有條件」時要填條件`);
        return deny.value.trim() ? { when: when.value.trim(), deny_text: deny.value.trim() } : { when: when.value.trim() };
      };
    } else if (t === "slots") {
      // 時段：[[名稱, 天色, 開始時刻], …]，每列名稱＋天色下拉＋開始時刻（0.15.0，選填，HH:MM）；↑↓ 調整順序。
      // 天色與時刻都空白時只存名稱；有時刻時天色可以是空字串
      input = el("div", "counts slots");
      const rows = (Array.isArray(value) ? value : []).map((s) => (Array.isArray(s)
        ? [String(s[0] ?? ""), String(s[1] ?? ""), String(s[2] ?? "")] : [String(s), "", ""]));
      const fire = () => input.dispatchEvent(new Event("change"));
      const swap = (i, j) => { [rows[i], rows[j]] = [rows[j], rows[i]]; draw(); fire(); };
      const btn = (text, title, fn, disabled = false, cls = "mini") => {
        const b = el("button", cls, text);
        Object.assign(b, { type: "button", title, disabled });
        b.onclick = fn;
        return b;
      };
      const draw = () => {
        const head = el("div", "crow head small");
        head.append(el("span", "c-btns"), el("span", "c-name", "名稱"), el("span", "c-sky", "天色"), el("span", "c-start", "開始時刻（選填）"));
        input.replaceChildren(...(rows.length ? [head] : []), ...rows.map((r, i) => {
          const line = el("div", "crow");
          const btns = el("span", "c-btns");
          btns.append(btn("✕", "移除", () => { rows.splice(i, 1); draw(); fire(); }, false, "mini del"),
            btn("↑", "上移", () => swap(i - 1, i), i === 0),
            btn("↓", "下移", () => swap(i, i + 1), i === rows.length - 1));
          const name = el("input", "c-name");
          Object.assign(name, { type: "text", value: r[0], placeholder: "時段名稱" });
          name.oninput = () => { r[0] = name.value.trim(); };
          const sel = el("select", "c-sky");
          options(sel, f.skies.map((s) => [s, s]), r[1]);
          sel.insertBefore(new Option("（不上色）", ""), sel.firstChild);
          sel.value = r[1];
          sel.onchange = () => { r[1] = sel.value; fire(); };
          const start = el("input", "c-start mono");
          Object.assign(start, { type: "text", value: r[2], placeholder: "例如 07:00", maxLength: 5 });
          start.title = "這個時段幾點開始（24 小時制）。要填就每個時段都填，遊戲會用刻度換算成幾點幾分";
          start.oninput = () => { r[2] = start.value.trim(); };
          line.append(btns, name, sel, start);
          return line;
        }));
        input.append(btn("＋ 時段", "新增一個時段", () => { rows.push(["", "", ""]); draw(); fire(); }, false, "mini add"));
      };
      draw();
      get = () => {
        const names = rows.map((r) => r[0]);
        if (names.some((n) => !n)) throw new Error(`${f.label}：時段名稱不能空白`);
        if (new Set(names).size !== names.length) throw new Error(`${f.label}：時段名稱不能重複`);
        const bad = rows.find((r) => r[2] && !/^([01]\d|2[0-3]):[0-5]\d$/.test(r[2]));
        if (bad) throw new Error(`${f.label}：「${bad[0]}」的開始時刻要寫成 HH:MM（00:00～23:59），例如 07:00`);
        return rows.length ? rows.map((r) => (r[2] ? [r[0], r[1], r[2]] : r[1] ? [r[0], r[1]] : r[0])) : undefined;
      };
    } else if (t === "weights") {
      // {名稱: 權重}：每列一個名稱＋權重（0 以上的數字，可有小數）
      input = el("div", "counts weights");
      const rows = Object.entries(value && typeof value === "object" && !Array.isArray(value) ? value : {});
      const fire = () => input.dispatchEvent(new Event("change"));
      const draw = () => {
        input.replaceChildren(...rows.map((r, i) => {
          const line = el("div", "crow");
          const name = el("input");
          Object.assign(name, { type: "text", value: r[0], placeholder: f.namePlaceholder || "名稱" });
          name.oninput = () => { r[0] = name.value.trim(); };
          const n = el("input");
          Object.assign(n, { type: "number", min: 0, step: "any", value: r[1] });
          n.oninput = () => { r[1] = n.value.trim() === "" ? NaN : Number(n.value); };
          const del = el("button", "mini del", "✕");
          del.type = "button";
          del.title = "移除";
          del.onclick = () => { rows.splice(i, 1); draw(); fire(); };
          line.append(del, name, n);
          return line;
        }));
        const add = el("button", "mini add", "＋ " + (f.addLabel || "項目"));
        add.type = "button";
        add.onclick = () => { rows.push(["", 1]); draw(); input.querySelector(".crow:last-of-type input")?.focus(); };
        input.append(add);
      };
      draw();
      get = () => {
        const o = {};
        for (const [k, n] of rows) {
          if (!k) continue;
          if (!(Number.isFinite(n) && n >= 0)) throw new Error(`${f.label || f.key}：「${k}」的權重必須是 0 以上的數字`);
          o[k] = n;
        }
        return Object.keys(o).length ? o : undefined;
      };
    } else {
      input = el("input");
      input.type = "text";
      input.value = value ?? "";
      if (f.placeholder) input.placeholder = f.placeholder;
      if (f.mono) input.classList.add("mono");
      get = () => (input.value === "" && f.optional !== false ? undefined : input.value);
    }
    if (f.readonly) input.disabled = true;
    const kind = exprKind(f);
    if (kind && hooks.expr && !f.readonly) hooks.expr(input, kind, f.exprCheck !== false);
    const handler = () => {
      try {
        const v = get();
        input.classList.remove("bad");
        onInput(v);
      } catch (e) {
        input.classList.add("bad");
        input.title = e.message;
      }
    };
    input.addEventListener("input", handler);
    input.addEventListener("change", handler);
    return { input, check: () => { try { get(); return null; } catch (e) { return e.message; } } };
  }

  // 表格：清單（陣列或物件）的每一項一列
  // 表格欄寬（0.14.1）：以前整個表格撐滿寬度、沒寫寬度的欄平分剩下的空間，名稱、ID 這種短欄常常拉得超寬。
  // 現在只有長文字（多行、運算式、描述、事實、子表單）會伸展，其他欄依型別給固定寬度；沒有會伸展的欄時表格不撐滿。
  const LONG_COL = /(^|\.)(desc|fact|text|hint|content|note|opening|reveal_text|deny_text|fail_fact|exit_when|when|requires|effects)$/;
  function colWidth(c) {
    if (c.type === "sub") return c.width || "";
    const long = c.type === "textarea" || c.mono || c.expr || LONG_COL.test(String(c.key || ""))
      || (c.type === "value" && !/^\d+(px|em)$/.test(c.width || ""));
    if (long) return c.width || "";
    if (c.width && !c.width.endsWith("%")) return c.width;
    return { int: "6em", bool: "4.5em", select: "9em", aistep: "90px", button: "76px" }[c.type] || "11em";
  }

  function table(f, work, onChange) {
    const box = el("div", "table" + (f.sheet ? " sheet" : ""));
    const cols = f.columns;
    const keyed = f.keyed;
    const toRow = f.toRow || ((item) => item);
    const fromRow = f.fromRow || ((row) => row);
    let rows = [];
    const raw = getPath(work, f.key);
    if (keyed) {   // keyed.keep：這些鍵不是一列（例如行程的 rest、ai），表格不顯示，存檔時原樣保留（0.14.1）
      for (const [k, v] of Object.entries(raw || {})) {
        if (!(keyed.keep || []).includes(k)) rows.push({ $key: k, ...(typeof v === "object" && v ? v : { $value: v }) });
      }
    } else {
      rows = (raw || []).map((item) => (f.array ? Object.assign({}, item) : toRow(item)));
    }
    const checks = [];
    // 清單項目沒寫 id 時 ID 從名稱產生（物品、任務、招式、敵人、陣營……）：已經存在的項目改名稱時，
    // 先把原本的 ID 寫進 id 欄，用到它的地方（inv.X、quests.X、招式清單）才不會悄悄失效。
    // 「已經存在」＝開啟表格時就有的列（這次按「新增」加的列不算，ID 照樣跟著名稱，見 freshRows）
    const hasIdCol = !keyed && !f.array && cols.some((c) => c.key === "id" && !c.readonly) && cols.some((c) => c.key === "name");
    const origName = new WeakMap();
    let picked = -1;   // 工具列「改 ID」作用的那一列（點一下或游標移進那一列就選取）

    function commit() {
      let v;
      if (keyed) {
        v = {};
        for (const r of rows) {
          if (r.$key === undefined || r.$key === "") continue;
          const { $key, $value, ...rest } = r;
          v[$key] = keyed.scalar ? $value : rest;
        }
        const now = getPath(work, f.key);
        for (const k of keyed.keep || []) if (now && now[k] !== undefined) v[k] = now[k];
        if (!Object.keys(v).length) v = undefined;
      } else if (f.array) {
        v = rows.map((r) => cols.map((c) => r[c.key]));
        if (!v.length) v = undefined;
      } else {
        v = rows.map((r) => fromRow(r));
        if (!v.length) v = undefined;
      }
      setPath(work, f.key, v);
      onChange();
    }

    function render() {
      checks.length = 0;
      const tbl = el("table");
      const head = el("tr");
      const allCols = keyed ? [{ ...keyed, key: "$key" }, ...cols] : cols;
      const ops0 = !f.fixed || f.reorder;   // reorder：固定列（不能刪、不能新增）但可以調整順序
      if (ops0) head.append(el("th", "ops"));   // 刪除、上移、下移放在每一列的最左邊
      const widths = allCols.map((c) => (f.sheet ? c.width || "" : colWidth(c)));
      if (!f.sheet && widths.every(Boolean)) tbl.classList.add("fit");   // 沒有會伸展的欄：照欄寬，不撐滿
      for (const [ci, c] of allCols.entries()) {
        const th = el("th", null, c.label);
        if (widths[ci]) th.style.width = widths[ci];
        if (c.title) th.title = c.title;
        if (c.group) th.className = "g-" + c.group;   // 角色表：能力值、技能、狀態的欄位標題分色
        head.append(th);
      }
      tbl.append(head);
      rows.forEach((row, i) => {
        if (hasIdCol && !row.id && row.name && !origName.has(row) && !freshRows.has(row)) origName.set(row, row.name);
        const tr = el("tr", i === picked ? "picked" : null);
        tr.dataset.fp = `${f.key}.${keyed ? row.$key ?? "" : i}`;
        if (f.renameKind) {
          const pick = () => {
            if (picked === i) return;
            picked = i;
            for (const x of tbl.querySelectorAll("tr.picked")) x.classList.remove("picked");
            tr.classList.add("picked");
            if (renameBtn) renameBtn.disabled = false;
          };
          tr.addEventListener("focusin", pick);
          tr.addEventListener("click", pick);
        }
        const ops = el("td", "ops");
        if (!ops0) ops.hidden = true;
        const mkOp = (text, cls, title, disabled, fn) => {
          const b = el("button", "mini" + (cls ? " " + cls : ""), text);
          b.type = "button";
          b.title = title;
          b.disabled = disabled;
          b.onclick = () => { if (fn() === false) return; commit(); render(); };   // false：交給別人處理，表格不動
          ops.append(b);
        };
        // onDelete（物品表，0.12.0）：回傳 true 表示交給它處理（刪除前選擇怎麼處理引用），否則直接刪掉這一列
        if (!f.fixed) mkOp("✕", "del", "刪除這一列", false, () => { if (f.onDelete?.(row)) return false; rows.splice(i, 1); });
        mkOp("↑", "", "上移", i === 0, () => { [rows[i - 1], rows[i]] = [rows[i], rows[i - 1]]; });
        mkOp("↓", "", "下移", i === rows.length - 1, () => { [rows[i + 1], rows[i]] = [rows[i], rows[i + 1]]; });
        if (ops0) tr.append(ops);
        for (const c of allCols) {
          const td = el("td");
          td.dataset.fp = `${tr.dataset.fp}.${c.key}`;
          if (c.type === "button") {
            const b = el("button", "mini" + (c.cls ? " " + c.cls : ""), c.text);
            b.type = "button";
            b.title = c.title || "";
            b.onclick = () => c.onClick(row);
            td.append(b);
            td.className = "ops";
            tr.append(td);
            continue;
          }
          if (c.type === "sub") {
            td.append(subButton(c, row, `${f.label}「${row.name || row.$key || `第 ${i + 1} 列`}」`, commit));
            tr.append(td);
            continue;
          }
          // 欄位的 key 可以有「.」（例如模式的 exit.name）：讀寫這一列裡的下一層
          const dotted = typeof c.key === "string" && c.key.includes(".");
          const ctl = control({ rows: 1, ...c, label: `${f.label} 第 ${i + 1} 列的${c.label}`, inline: true },
            dotted ? getPath(row, c.key) : row[c.key], (v) => {
              if (c.key === "name" && hasIdCol && !row.id && origName.has(row) && v !== origName.get(row)
                  && makeId(origName.get(row))) {
                row.id = makeId(origName.get(row));   // 固定原本的 ID（見 origName）
                const idInput = tr.querySelector(`td[data-fp="${tr.dataset.fp}.id"] input`);
                if (idInput) idInput.value = row.id;
              }
              if (dotted) setPath(row, c.key, v);
              else if (v === undefined) delete row[c.key]; else row[c.key] = v;
              commit();
            });
          checks.push(ctl.check);
          td.append(ctl.input);
          tr.append(td);
        }
        tbl.append(tr);
      });
      const add = el("button", "mini add", f.addText || "＋ 新增一列");
      add.type = "button";
      add.onclick = () => {
        const r = f.blank ? f.blank(rows) : {};
        for (const c of cols) if (c.init !== undefined) setPath(r, String(c.key), c.init);
        if (keyed && keyed.init !== undefined) r.$key = keyed.init;
        freshRows.add(r);
        rows.push(r);
        commit();
        render();
        const inputs = box.querySelectorAll("tr:last-child input, tr:last-child select");
        if (inputs.length) inputs[0].focus();
      };
      // SheetTable 工具列（0.14.0）：新增一列、改 ID（作用在選取的那一列，一起改用到它的地方）
      const bar = el("div", "table-tools");
      if (!f.fixed) bar.append(add);
      let renameBtn = null;
      if (f.renameKind) {
        renameBtn = el("button", "mini", "改 ID…");
        renameBtn.type = "button";
        renameBtn.dataset.op = "rename";
        renameBtn.title = "先點選一列，改它的 ID，並一起改用到它的地方（敘述文字不會改）";
        renameBtn.disabled = !rows[picked];
        renameBtn.onclick = () => rows[picked] && renameEntry(f.renameKind, rows[picked]);
        bar.append(renameBtn);
      }
      box.replaceChildren(...(bar.childElementCount ? [tbl, bar] : [tbl]));
    }
    render();
    return { node: box, check: () => checks.map((c) => c()).find(Boolean) || null };
  }

  // 表格裡的子表單：按鈕顯示已填的項目，點開小視窗編輯同一列（obj）的其他欄位，改了立即寫回（onChange）
  function subSummary(c, obj) {
    if (c.summary) return c.summary(obj);
    const done = c.schema(obj).filter((f) => f.key && f.type !== "section").filter((f) => {
      const v = getPath(obj, f.key);
      return v !== undefined && v !== "" && !(Array.isArray(v) && !v.length);
    }).map((f) => f.short || f.label);
    return done.length ? done.join("、") : "（未設定）";
  }

  function subButton(c, obj, title, onChange) {
    const b = el("button", "mini sub-btn", subSummary(c, obj));
    b.type = "button";
    b.title = `${c.label}：點一下編輯`;
    b.onclick = () => openSub(c.label ? `${title}：${c.label}` : title, c.schema(obj), obj, () => {
      onChange();
      b.textContent = subSummary(c, obj);
    }, c.note, c.tabs, c.onClose);
    return b;
  }

  // tabs：每個 section 一個分頁（例如角色的詳細資料：基本、描述、能力值…），一次只顯示一頁
  function openSub(title, schema, obj, onChange, note, tabs = false, onClose = null) {
    const dlg = el("dialog", "sub" + (tabs ? " tabbed" : ""));
    const form = build(schema, obj, onChange, tabs ? "subtabs" : "sub");
    if (tabs) {
      const sets = [...form.node.querySelectorAll(":scope > fieldset")];
      const bar = el("div", "sub-tabs");
      const show = (i) => sets.forEach((fs, j) => {
        fs.hidden = i !== j;
        fs.classList.remove("folded");
        bar.children[j].classList.toggle("active", i === j);
      });
      sets.forEach((fs, i) => {
        const b = el("button", "chip", fs.querySelector("legend").firstChild.textContent);
        b.type = "button";
        b.dataset.tab = String(i);
        b.onclick = () => show(i);
        bar.append(b);
      });
      form.node.prepend(bar);
      show(0);
    }
    const done = el("button", "primary", "完成");
    done.type = "button";
    done.onclick = () => dlg.close();
    const btns = el("div", "btns");
    if (tabs && hooks.formTools) btns.append(...hooks.formTools(() => form.node, () => title));   // 人物的詳細資料：AI 補齊、潤飾
    btns.append(done);
    const h = el("h3", null, title);
    dlg.append(h);
    if (note && note.length > 24) h.append(" ", LB.info(note));   // 長的說明收進 ⓘ（同表單欄位的 longNote）
    else if (note) dlg.append(el("p", "small", note));
    dlg.append(form.node, btns);
    dlg.onclose = () => { dlg.remove(); onClose?.(); };
    root.append(dlg);
    dlg.showModal();
  }

  // 陣營之間的立場表（world.json 的 factions[].stances）：只列上半部，每一對寫在前面那個陣營；改成中立時兩邊都刪掉。
  // 陣營清單（ID、名稱）變了才重畫，避免在陣營表格打字時跳動；改值時重新讀取 work（表格可能已換掉清單）
  function stances(f, work, onChange) {
    const box = el("div", "stances");
    const list = () => (getPath(work, f.key) || []).filter((x) => x && typeof x === "object");
    const idOf = (x) => x.id || makeId(x.name);
    let sig = null;
    function render() {
      const fs = list();
      const ids = fs.map(idOf);
      const now = JSON.stringify(fs.map((x) => [idOf(x), x.name]));
      if (now === sig) return;
      sig = now;
      if (fs.length < 2) {
        box.replaceChildren(el("p", "small", "至少要有兩個陣營。"));
        return;
      }
      const tbl = el("table");
      const head = el("tr");
      head.append(el("th"), ...fs.slice(1).map((x, j) => el("th", null, x.name || ids[j + 1])));
      tbl.append(head);
      fs.slice(0, -1).forEach((a, i) => {
        const tr = el("tr");
        tr.append(el("th", null, a.name || ids[i]));
        for (let j = 1; j < fs.length; j++) {
          const td = el("td");
          if (j > i) {
            const sel = el("select");
            options(sel, ["中立", "盟友", "敵對"].map((v) => [v, v]), a.stances?.[ids[j]] ?? fs[j].stances?.[ids[i]] ?? "中立");
            const paint = () => { sel.className = { 盟友: "s-ally", 敵對: "s-enemy" }[sel.value] || ""; };
            paint();
            sel.dataset.pair = `${ids[i]}|${ids[j]}`;
            sel.onchange = () => {
              const cur = list();
              for (const [x, other] of [[cur[i], ids[j]], [cur[j], ids[i]]]) {
                if (!x.stances) continue;
                delete x.stances[other];
                if (!Object.keys(x.stances).length) delete x.stances;
              }
              if (sel.value !== "中立") (cur[i].stances ||= {})[ids[j]] = sel.value;
              paint();
              onChange();
            };
            td.append(sel);
          }
          tr.append(td);
        }
        tbl.append(tr);
      });
      box.replaceChildren(tbl);
    }
    render();
    return { node: box, check: () => null, refresh: render };
  }

  // 依 schema 產生整份表單。回傳 {node, errors()}：errors() 列出格式錯誤的欄位。
  // ns 區分折疊狀態（world、character、list.actions…）
  // 輸入框的三種寬度（0.13.0）：短（數字）、中（下拉、一行的值）、長（多行文字、清單）；欄位可以寫 size 指定
  function sizeOf(f) {
    if (f.size) return f.size;
    const t = f.type || "text";
    if (t === "int") return "s";
    if (["textarea", "lines", "csv"].includes(t)) return "l";
    if (t === "select") return "m";
    if (t === "text" || t === "value") return f.mono || f.expr || String(f.placeholder ?? "").length > 16 ? "l" : "m";
    return "";
  }
  // 標籤欄寬度：依同一區塊最長的標籤（中文一字約 13px、英數約 7px，有說明圖示再加一點），介於 64～LABEL_MAX。
  // 🎲、AI、條件、{…} 這些工具在標籤下方一行（0.14.0 FieldRow），不算進寬度；更長的標籤自動換行，
  // 欄位才不會因為一個長標籤整區被推到右邊（例如「季節」分頁）
  const LABEL_MAX = 150;
  const labelPx = (f) => [...String(f.label || "")].reduce((n, ch) => n + (ch.charCodeAt(0) > 255 ? 13.5 : 7.5), 0)
    + (f.note && f.note.length > 24 ? 20 : 0);
  const fitLabels = (group, widths) => {
    if (widths.length) group.style.setProperty("--lw", `${Math.round(Math.min(LABEL_MAX, Math.max(64, ...widths) + 10))}px`);
  };

  function build(schema, work, onChange, ns = "form") {
    const root = el("div", "form");
    const checks = [];
    const refreshers = [];
    const changed = () => { for (const r of refreshers) r(); onChange(); };
    let group = root;
    let widths = [];
    for (const f of schema) {
      if (f.type === "section") {
        fitLabels(group, widths);
        widths = [];
        group = el("fieldset");
        const lg = el("legend", null, f.label);
        if (f.note) lg.append(" ", LB.info(f.note));
        group.append(lg);
        root.append(group);
        LB.foldable(lg, `ws.${ns}.${f.label}`, group, !!f.folded);   // folded：預設收合（之後照瀏覽器記住的）
        continue;
      }
      const wide = f.type === "table" || f.type === "stances";
      const full = wide || f.type === "slots";   // 時段（0.15.0）：和表格一樣標籤在上、整列寬，左邊不留空
      if (!full) widths.push(labelPx(f));
      const row = el("div", "field" + (full ? " wide" : ""));
      row.dataset.fp = f.key;
      // FieldRow：標籤（＋ⓘ）一行，輔助工具（{…}、條件、AI、🎲）在標籤下方一行
      const head = el("div", "flabel");
      const label = el("label", null, f.label);
      const longNote = f.note && f.note.length > 24;
      if (longNote) label.append(" ", LB.info(f.note));
      head.append(label);
      let input = null;
      const kind = exprKind(f);
      const tools = el("div", "field-tools");
      if (kind && hooks.names) tools.append(hooks.names(() => input, kind));
      if (kind === "expr" && hooks.cond && !f.readonly && /(^|\.)(when|requires|fail_when|open)$/.test(f.key || "")) tools.append(hooks.cond(() => input));
      if (f.ai && hooks.ai && !f.readonly) tools.append(hooks.ai(() => input, f));
      if (f.key === "name" && hooks.dice && !f.readonly && (f.type || "text") === "text") tools.append(hooks.dice(() => input));
      if (tools.childElementCount) head.append(tools);
      row.append(head);
      if (wide) {
        const t = (f.type === "table" ? table : stances)(f, work, changed);
        checks.push(t.check);
        if (t.refresh) refreshers.push(t.refresh);
        row.append(t.node);
      } else {
        const c = control(f, getPath(work, f.key), (v) => { setPath(work, f.key, v); changed(); });
        c.input.name = f.key;
        const size = sizeOf(f);
        if (size) c.input.classList.add("w-" + size);
        input = c.input;
        checks.push(c.check);
        row.append(c.input);
        if (f.type === "textarea" && hooks.long && !f.readonly) {   // 長文字：旁邊的「⤢」在大視窗裡編輯
          row.classList.add("has-long");
          row.append(hooks.long(() => input, f.label, kind));
        }
      }
      if (f.note && !longNote) row.append(el("div", "small note", f.note));
      group.append(row);
    }
    fitLabels(group, widths);
    return { node: root, errors: () => checks.map((c) => c()).filter(Boolean) };
  }

  return { build, getPath, setPath, hooks };
})();


// 各種檔案的表單定義。ctx：{world: world.json 內容, locations: [[id, 名稱]], characters: [[id, 名稱]], worldCharacters}
// 清單項目的 id 都是選填：空白時遊戲從名稱產生（makeId），所以表單一律以名稱為主、ID 放在後面。
// 欄位格式見 forms.js。沒列出的欄位不會被表單更動，可以在「JSON」模式編輯。

const Editors = (() => {
  // 時段名稱（time_slots 每項是 [名稱, 天色] 或只有名稱）
  const slots = (ctx) => (ctx.world.calendar?.time_slots || []).map((s) => (Array.isArray(s) ? s[0] : s));
  const SKIES = ["深夜", "黎明", "早晨", "白天", "午後", "黃昏", "夜晚"];   // 和 game_scenario.SKIES 一致
  const monthsOf = (ctx) => (ctx.world.calendar?.months || []).filter((m) => m && typeof m === "object" && !Array.isArray(m));
  // 生日：有月份時選月＋填日（存成 [月, 日]），沒有月份時填一年中的第幾天
  const birthdayField = (ctx, extra) => ({ key: "birthday", type: "monthday", months: monthsOf(ctx), ...extra,
    ...(monthsOf(ctx).length ? {} : { title: "世界沒有設定月份，填一年中的第幾天" }) });
  // 人物的描述欄位在 sheet.desc，地點與物品的自訂欄位在 fields.location／fields.item
  const idOf = (x) => (x && (x.id || makeId(x.name))) || "";
  const fieldDefs = (ctx, kind) => ((kind === "character" ? ctx.world.sheet?.desc : ctx.world.fields?.[kind]) || [])
    .filter((f) => f && idOf(f));
  const sheetDefs = (ctx, group) => (ctx.world.sheet?.[group] || []).filter((sd) => sd && idOf(sd)).map((sd) => [idOf(sd), sd]);
  const modeOpts = (ctx) => (ctx.world.modes || []).filter((m) => m && idOf(m)).map((m) => [idOf(m), m.name || idOf(m)]);
  const factionOpts = (ctx) => (ctx.world.factions || []).filter((x) => x && idOf(x)).map((x) => [idOf(x), x.name || idOf(x)]);
  const idCol = { key: "id", label: "ID（選填）", width: "14%", title: "空白時從名稱產生；運算式、效果用 ID" };
  // 標籤型狀態的選項與初始值（人物沒寫時用世界的初始值，沒寫初始值時是第一個選項）
  const tagOpts = (sd) => (sd.options || []).map((o) => [o.name, o.name]);
  const tagInit = (sd) => sd.init ?? (sd.options || [])[0]?.name ?? "";
  // 戰鬥：會的招式（多選，可以直接新增招式）與戰敗時的下場
  const ON_DEFEAT = [["die", "死亡"], ["flee", "逃走"], ["captured", "被俘"]];
  const movesField = (ctx) => ({ key: "moves", label: "招式", type: "multi", options: ctx.moves || [],
    onAdd: newMove, addText: "＋新增招式", note: (ctx.moves || []).length ? "新增的招式存進「招式」分頁，傷害等細節到那裡設定" : "「招式」分頁還沒有招式；可以直接新增" });
  const combatFields = (ctx) => [movesField(ctx),
    { key: "on_defeat", label: "戰敗時", type: "select", options: ON_DEFEAT, dflt: "die",
      note: "劇情關鍵人物可以設成逃走或被俘，不會死" }];
  const combatText = (ctx, r) => { const names = Object.fromEntries(ctx.moves || []);
    const m = (r.moves || []).map((x) => names[x] || x).join("、");
    const d = r.on_defeat && r.on_defeat !== "die" ? `戰敗${Object.fromEntries(ON_DEFEAT)[r.on_defeat] || r.on_defeat}` : "";
    return [m, d].filter(Boolean).join("；") || "（無）"; };
  // 季節選項讀正在編輯的 world.json（還沒存檔的新季節也算），其他檔案讀世界的資料
  const seasonOpts = () => Object.keys((S.doc?.path === "world.json" && !S.doc.scenario ? S.doc.work : S.worldData)?.calendar?.seasons || {}).map((x) => [x, x]);
  const weatherOpts = () => {
    const c = S.worldData?.calendar || {};
    const all = [c.weather, ...Object.values(c.seasons || {}).map((x) => x?.weather), ...(c.months || []).map((m) => m?.weather)];
    return [...new Set(all.flatMap((w) => (w && typeof w === "object" ? Object.keys(w) : [])))].map((x) => [x, x]);
  };
  const weights = (key, label, note) => ({ key, label, type: "weights", addLabel: "天氣", namePlaceholder: "天氣", note });

  function customFields(ctx, kind, title) {
    const defs = fieldDefs(ctx, kind);
    const key = kind === "character" ? "desc" : "fields";
    const out = [{ type: "section", label: title,
      note: defs.length ? "欄位由世界設定的「" + (kind === "character" ? "人物卡欄位・描述" : kind === "location" ? "地點的自訂欄位" : "物品的自訂欄位") + "」定義。"
        : "世界設定還沒有定義這類欄位。" }];
    for (const f of defs) {
      out.push({ key: `${key}.${idOf(f)}`, label: f.name || idOf(f), type: f.multiline ? "textarea" : "text",
        rows: 4, note: f.ai === false ? "不會送給說書人" : "",
        ai: kind === "character" && f.ai !== false ? { kind: "character", pick: `desc.${idOf(f)}` } : undefined });
    }
    return out;
  }

  const fieldTable = (key, label) => ({
    key, label, type: "table",
    columns: [
      { key: "name", label: "名稱" },
      { ...idCol, width: "22%" },
      { key: "multiline", label: "多行", type: "bool", width: "50px" },
      { key: "ai", label: "給 AI", type: "bool", default: true, width: "50px", title: "取消勾選時不會送給說書人" },
    ],
  });

  // 分級：數值達到門檻時顯示的文字（例如好感 0「陌生」、15「友善」），由低到高
  const tiersTable = (key = "tiers") => ({
    key, label: "分級", short: "分級", type: "table", array: true,
    note: "數值達到門檻時畫面上顯示的文字（也是告訴說書人的說法），由低到高排列。",
    columns: [{ key: 0, label: "門檻（數值達到）", type: "int", width: "150px", init: 0 }, { key: 1, label: "名稱" }],
  });
  const selfNote = "效果路徑用 self. 代表帶著這個狀態的人，例如 self.status.傷勢；不能用 npc.。";
  // 子表單按鈕上的摘要：分級名稱、選項名稱等，不用點開也看得到
  const joinNames = (list, pick) => (Array.isArray(list) ? list.map(pick).filter(Boolean).join("・") : "");
  const has = (o) => o && typeof o === "object" && Object.keys(o).length > 0;
  const summaryOf = (parts) => parts.filter(Boolean).join("；") || "（未設定）";

  // 能力值、技能、關係值：一列一項；分級（和技能的成長）在「分級…」小視窗
  const statTable = (key, label) => ({
    key, label, type: "table", renameKind: { "sheet.attrs": "attr", "sheet.skills": "skill", "sheet.relation": "relation" }[key],
    columns: [
      { key: "name", label: "名稱", width: "14%" },
      idCol,
      { key: "min", label: "最小", type: "int", width: "70px", init: 0 },
      { key: "max", label: "最大", type: "int", width: "70px", init: 100 },
      { key: "init", label: "預設", type: "int", width: "70px", init: 0 },
      { key: "hidden", label: "隱藏", type: "bool", width: "44px", title: "不在畫面上顯示" },
      { key: "chronicle", label: "大事記", type: "bool", default: true, width: "50px", title: "分級變化寫進大事記（說書人長期記得）" },
      { key: "ai", label: "AI 調整", type: "aistep", width: "90px", title: "勾選後 AI 會依劇情增減（例如被幫助時好感上升）；數字是一回合最多增減多少，空白＝全距的 10%" },
      { key: "$more", label: key === "sheet.skills" ? "分級與成長" : "分級", type: "sub",
        summary: (r) => summaryOf([joinNames(r.tiers, (t) => Array.isArray(t) && t[1]), r.grow !== undefined && `成長 ${r.grow}`]),
        schema: () => [tiersTable(), ...(key === "sheet.skills" ? [{ key: "grow", label: "成長量", short: "成長", type: "value",
          note: "每次使用、修練時的成長量（v 是目前的技能值），例如 rand(1, 3) 或 max(1, 5 - v // 20)；空白＝1" }] : [])] },
    ],
  });

  // 標籤型狀態的選項：名稱、檢定修正、耗時倍率；持續時間與效果在「持續與效果…」小視窗
  const tagOptions = {
    key: "options", label: "選項", short: "選項", type: "table",
    note: "只能是其中一個（單選），第一個是平常的狀態：持續時間到了會回到第一個。條件寫 player.status.<狀態> == '<選項>'。",
    columns: [
      { key: "name", label: "選項名稱", width: "22%" },
      { key: "check_bonus", label: "檢定修正", type: "int", width: "80px", title: "主角所有檢定的加值，例如 -2" },
      { key: "adv", label: "優劣勢", type: "int", width: "70px", title: "1＝所有檢定優勢（擲兩次取高）、-1＝劣勢（取低）" },
      { key: "time_scale", label: "耗時倍率", type: "value", width: "80px", expr: false, title: "主角行動的耗時乘上這個數，例如 0.5、2" },
      { key: "$more", label: "持續與效果", type: "sub", note: selfNote, schema: () => [
        { key: "lasts.time", label: "持續（時段）", short: "持續", type: "value", note: "可以寫運算式，例如 rand(1, 3)；時間到回到第一個選項" },
        { key: "lasts.ticks", label: "持續（刻）", short: "持續", type: "value" },
        effectsTable("per_slot", "每個時段的效果", "每跨一個時段套用一次，例如 self.status.生命 寫 -5（中毒扣血）。"),
        effectsTable("on_expire", "時間到的效果", "持續時間到時套用（先回到第一個選項）。"),
        { key: "disables", label: "停用的行動", short: "停用行動", type: "csv", placeholder: "行動 ID，用逗號分隔，例如 破甲斬擊",
          note: "這些行動暫時不能用（列在「尚未解鎖」）" },
      ] },
    ],
  };

  // 狀態：數值狀態有上下限效果，標籤型狀態有選項；都在「更多…」小視窗
  const statusTable = () => ({
    key: "sheet.status", label: "狀態", type: "table", renameKind: "status",
    note: "數值狀態例如生命、體力；標籤型狀態例如「異常狀態：正常／中毒／灼傷」，在「分級與效果」裡列選項。",
    columns: [
      { key: "name", label: "名稱", width: "12%" },
      { ...idCol, width: "11%" },
      { key: "type", label: "類型", type: "select", options: [["tag", "標籤型"]], empty: "數值", width: "80px" },
      { key: "min", label: "最小", type: "int", width: "60px", init: 0 },
      { key: "max", label: "最大", type: "value", width: "80px", init: 100, title: "可以寫運算式，self 代表人物本身" },
      { key: "init", label: "預設", type: "value", width: "80px", init: 0, title: "標籤型狀態寫選項名稱", expr: false },
      { key: "hidden", label: "隱藏", type: "bool", width: "40px", title: "不在畫面上顯示" },
      { key: "chronicle", label: "大事記", type: "bool", width: "50px", title: "分級變化寫進大事記（預設不寫：狀態變化太頻繁）" },
      { key: "ai", label: "AI 調整", type: "aistep", width: "90px", title: "只有數值狀態可以開放（戰鬥中不調整）。勾選後 AI 會依劇情增減（例如被幫助時好感上升）；數字是一回合最多增減多少，空白＝全距的 10%" },
      { key: "$more", label: "分級與效果", type: "sub", note: selfNote,
        summary: (r) => (r.type === "tag" ? summaryOf([joinNames(r.options, (o) => o && o.name)])
          : summaryOf([joinNames(r.tiers, (t) => Array.isArray(t) && t[1]), has(r.on_min) && "下限效果", has(r.on_max) && "上限效果"])),
        schema: (row) => (row.type === "tag" ? [tagOptions] : [
        tiersTable(),
        effectsTable("on_min", "觸及下限的效果", "例如生命歸零：路徑 self.status.傷勢、值 瀕死（標籤型狀態直接寫選項名稱）。"),
        effectsTable("on_max", "觸及上限的效果"),
      ]) },
    ],
  });

  // world.json 分成四個分頁（ctx.part：world、rules、calendar、factions），每個 section 的 tab 決定放在哪一頁
  function world(ctx) {
    const out = [];
    let keep = true;
    for (const f of worldFields(ctx)) {
      if (f.type === "section") keep = !ctx.part || f.tab === ctx.part;
      if (keep) out.push(f);
    }
    return out;
  }

  // default_action_time／default_action_ticks 不放在表單（行動自己寫耗時；舊資料照樣讀得懂，JSON 模式可改）
  function worldFields(ctx) {
    return [
      { type: "section", label: "基本", tab: "world" },
      { key: "name", label: "世界名稱", optional: false },
      { key: "description", label: "簡介", type: "textarea", rows: 2, note: "顯示在劇本清單，不給說書人" },
      { key: "setting", label: "世界觀", type: "textarea", rows: 6, optional: false, note: "每回合都會給說書人", ai: { kind: "setting", pick: "setting" } },

      { type: "section", label: "說書人", tab: "world", note: "說書人（AI）寫故事的方式。劇本可以再覆寫；玩家也可以在遊戲裡換風格與視角（只影響那一局）。" },
      { key: "narration.preset", label: "預設風格", type: "select", options: () => S.styles || [], empty: "（自訂）",
        note: "選了之後，下面的「說書人口氣」與「額外的寫作規則」會顯示這個風格的內容；一修改這兩欄就變成自訂" },
      { key: "narration.style", label: "說書人口氣", type: "textarea", rows: 3, placeholder: "例如：冷靜克制，多寫環境聲音" },
      { key: "narration.view", label: "視角", type: "select", dflt: "limited",
        options: [["limited", "限知：只寫主角看得到、聽得到的"], ["omniscient", "全知：可以寫人物內心與遠處發生的事"]] },
      { key: "narration.backstage", label: "幕後場景", type: "bool", default: true,
        note: "全知時每 3 回合多寫一段主角不在場的場景，顯示在正文下方" },
      { key: "narration.person", label: "敘事人稱", type: "select", dflt: "third",
        options: [["third", "第三人稱：用名字稱呼主角"], ["second", "第二人稱：用「你」稱呼主角"], ["first", "第一人稱：主角用「我」自述"]] },
      { key: "narration.length.min", label: "每回合最少字數", type: "int", placeholder: 150 },
      { key: "narration.length.max", label: "每回合最多字數", type: "int", placeholder: 350 },
      { key: "narration.rules", label: "額外的寫作規則（每行一條）", type: "lines", rows: 3,
        note: "接在內建的寫作規則後面，例如「人物說話帶點古風」「不要描寫血腥細節」" },

      { type: "section", label: "敘事導演", tab: "world",
        note: "有 AI 說書人時，導演追蹤伏筆、在劇情平淡時安排事件或給說書人一張「劇情牌」（只是寫作指示，不改數值）。寫了權重的事件只由導演挑選。" },
      { key: "director.enabled", label: "啟用", type: "bool", default: true },
      { key: "director.pacing", label: "節奏", type: "select", dflt: "中",
        options: [["緩", "緩：比較少安排事件"], ["中", "中：偶爾安排事件"], ["快", "快：常常安排事件"]] },

      { type: "section", label: "曆法", tab: "calendar", note: "有月份時一年天數＝各月天數相加。" },
      { key: "calendar.era", label: "紀元名稱", placeholder: "例如：永寧" },
      { key: "calendar.months", label: "月份", type: "table",
        note: "天氣：這個月的天氣與權重（相對比例），每跨一個時段骰一次；空白時用季節或全年通用的權重。季節是選填的分組（從下方「季節與天氣」挑），說書人與畫面會顯示季節名稱。",
        // 季節放在天氣前面：天氣欄寬度不固定（佔掉剩下的空間），季節才不會被推到最右邊（0.14.0）
        columns: [{ key: "name", label: "月份名稱", width: "160px" },
          { key: "days", label: "天數", type: "int", width: "70px", init: 30 },
          { key: "season", label: "季節（選填）", type: "select", options: seasonOpts, empty: "（無）", width: "110px" },
          { key: "weather", label: "天氣", type: "weights", addLabel: "天氣", namePlaceholder: "天氣" }] },
      { key: "calendar.days_per_year", label: "一年天數（沒有月份時）", type: "int", placeholder: 360 },
      { key: "calendar.format", label: "時間顯示格式", placeholder: "{era}{year_cn}年{month}{day_cn}・{slot}{tick_text}", size: "l",
        note: "可用的項目（大括號照抄；沒有的項目會是空白）：\n・{era} 紀元名稱\n・{year} 年、{year_cn} 年（中文數字）\n・{month} 月份名稱、{month_no} 第幾月\n・{date} 日、{day_cn} 日（初五、廿三）\n・{day_of_year} 一年中的第幾天、{n} 故事的第幾天\n・{season} 季節、{weekday} 星期、{holiday} 假日名稱\n・{slot} 時段名稱\n・{tick} 第幾刻、{tick_cn} 中文數字、{tick_unit} 刻度單位、{tick_text}「三刻」（第 0 刻時空白）\n・{clock} 時刻「07:40」、{hour} 時、{minute} 分（時段要填開始時刻）\n例：{month}{day_cn}・{slot}{tick_text} →「三月初五・清晨三刻」" },

      { type: "section", label: "星期與假日", tab: "calendar", folded: !(ctx.world.calendar?.week || ctx.world.calendar?.holidays),
        note: "星期與假日都是選填。勾了「休息日」的星期、和放假的假日是休息日：人物照行程裡的「休息日行程」走（平日的時段不套用，沒寫的交給 AI 或待在平時的地點），地點可以用開放條件（例如 not time.rest）在休息日關門。運算式可用 time.weekday、time.holiday、time.rest。" },
      { key: "calendar.week", label: "星期", type: "table", note: "一週的每一天，從第一天排起；例如週一～週日，週六、週日勾休息日",
        columns: [{ key: "name", label: "名稱" }, { key: "rest", label: "休息日", type: "bool" }] },
      { key: "calendar.week_start", label: "開場是星期幾", type: "select", empty: "（第一天）", num: true,
        options: () => (ctx.world.calendar?.week || []).map((w, i) => [i, w?.name || `第 ${i + 1} 天`]),
        note: "劇本開場那天是「星期」表的哪一天" },
      { key: "calendar.holidays", label: "假日", type: "table",
        note: "每年固定的日子。放假＝休息日；說明會在當天告訴說書人與排行程的 AI（例如「街上掛滿燈飾，情侶相約」）。沒有月份的世界用 JSON 寫 day_of_year",
        columns: [{ key: "name", label: "名稱" }, { key: "month", label: "月", type: "int" }, { key: "date", label: "日", type: "int" },
          { key: "rest", label: "放假", type: "bool", default: true }, { key: "desc", label: "說明（給說書人與 AI）" }] },

      { type: "section", label: "時段與刻度", tab: "calendar", note: "時段是一天切成的段落（例如清晨、正午、黃昏、深夜）。開始時刻是選填的：每個時段都填了，遊戲就會顯示幾點幾分（24 小時制，用刻度換算），運算式也能用 time.hour、time.clock（例如 time.clock >= 800）。天色決定畫面上時段格子的顏色，由你決定哪個時段是凌晨、哪個是晚上；同一種天色可以給好幾個時段用（例如 24 個一小時的時段，0～4 時都選「深夜」）。每個時段可以再分成幾個刻度（0＝不分，例如每時段 60 刻、單位「分鐘」）。" },
      { key: "calendar.time_slots", label: "時段", type: "slots", skies: SKIES, optional: false },
      { key: "calendar.ticks", label: "每個時段的刻度數", type: "int", placeholder: 0, note: "0～999；例如 8，社交行動就能寫「耗時 2 刻」" },
      { key: "calendar.tick_unit", label: "刻度的單位", placeholder: "刻" },

      { type: "section", label: "季節與天氣", tab: "calendar", folded: true, note: "天氣依權重（相對比例）每跨一個時段骰一次。權重的優先順序：月份 → 季節 → 全年通用。天氣名稱就是權重裡寫的名字；只在特定地點出現的天氣（例如火山的「灼熱」）可在權重寫 0，再到地點設定固定天氣。季節需要月份；沒有月份的世界只用全年通用的權重。三者都沒寫時沒有天氣。" },
      { key: "calendar.seasons", label: "季節", type: "table",
        keyed: { label: "季節", width: "14%" },
        columns: [{ key: "desc", label: "說明（給說書人與畫面）", width: "34%" },
          { key: "weather", label: "天氣權重", type: "weights", addLabel: "天氣", namePlaceholder: "天氣" }] },
      weights("calendar.weather", "全年通用的天氣權重", "月份與季節都沒寫權重時使用（沒有月份的世界用這個）"),

      { type: "section", label: "擲骰", tab: "rules", note: "劇本與行動可以再覆寫。爆擊／大失敗可寫 max、min、none 或點數門檻（例如 >=19）。" },
      { key: "dice.default", label: "預設骰型", placeholder: "2d6" },
      { key: "dice.crit", label: "大成功", placeholder: "max" },
      { key: "dice.fumble", label: "大失敗", placeholder: "min" },
      { key: "dice.show_chance", label: "顯示行動成功率", type: "bool", default: true },

      { type: "section", label: "人物卡欄位", tab: "rules", note: "描述是給說書人的文字；狀態、能力值、技能每個人物都有一套；關係值存在任兩人之間、有方向。分級是畫面上顯示的文字（例如好感 15 以上「友善」），在每一列最右邊的按鈕裡設定。" },
      fieldTable("sheet.desc", "描述"),
      statusTable(),
      statTable("sheet.attrs", "能力值"),
      statTable("sheet.skills", "技能"),
      statTable("sheet.relation", "關係值"),

      { type: "section", label: "地點的自訂欄位", tab: "rules", note: "地點除了名稱、描述以外的文字欄位，例如「氣味」「危險程度」。" },
      fieldTable("fields.location", "地點欄位"),

      { type: "section", label: "物品的自訂欄位", tab: "rules", note: "物品除了名稱、描述以外的文字欄位，例如「價格說明」「來歷」。" },
      fieldTable("fields.item", "物品欄位"),

      { type: "section", label: "陣營", tab: "factions", note: "人物可以加入多個陣營，第一個是主要陣營（顯示用）。立場只要寫一邊，沒寫的是中立，同陣營一律是盟友。兩人的陣營之間有敵對沒盟友是敵對、有盟友沒敵對是盟友；兩者都有時照陣營清單的順序（主要陣營優先），並告訴說書人「立場矛盾」。運算式可用 npc.stance 判斷人物對主角的立場。" },
      { key: "factions", label: "陣營", type: "table", renameKind: "faction",
        columns: [{ key: "name", label: "名稱", width: "16%" }, idCol,
          { key: "desc", label: "說明（給說書人）" }] },
      { key: "factions", label: "陣營之間的立場", type: "stances" },

      { type: "section", label: "局面（模式）", tab: "rules", note: "持續好幾回合、只能做特定行動的情況，例如戰鬥、潛行、追逐、談判。行動的 mode 效果進入局面，局面中只出現寫了這個局面的行動（觀察、其他到處都能用）。退出行動一定成功；exit_when 成立（例如被發現）或對手全都離場時自動退出。偷竊、說服這類一次就結束的事是行動，不需要局面。" },
      { key: "modes", label: "局面", type: "table", renameKind: "mode",
        columns: [
          { key: "name", label: "名稱", width: "14%" },
          idCol,
          { key: "exit.name", label: "退出行動的名稱", width: "14%", init: "退出", title: "模式中一定會出現、一定成功的退出行動，例如「撤退」" },
          { key: "$exit", label: "退出的代價與效果", type: "sub", schema: () => [
            effectsTable("exit.cost", "代價", "退出時一定付出的代價，例如 player.status.體力 寫 -10。"),
            effectsTable("exit.effects", "效果"),
            { key: "exit.fact", label: "事實（給說書人）", short: "事實", type: "textarea", rows: 2, note: "例如「{player.name}狼狽地退出了戰鬥」" },
          ] },
          { key: "exit_when", label: "自動退出條件", width: "20%" },
          { key: "time", label: "耗時（時段）", type: "int", width: "70px" },
          { key: "ticks", label: "耗時（刻）", type: "int", width: "70px" },
        ] },

      { type: "section", label: "戰鬥", tab: "rules", folded: !ctx.world.combat,
        note: "有這一段才有戰鬥：spawn 生成敵人或進入戰鬥模式後，由程式結算招式、傷害與生死。招式與敵人在「招式」「敵人」分頁。" },
      { key: "combat.mode", label: "戰鬥模式", type: "select", options: modeOpts(ctx), empty: "（沒有戰鬥）",
        note: "用上方「局面（模式）」的哪一個當戰鬥" },
      { key: "combat.hp", label: "生命值", type: "select", empty: "（請選擇）",
        options: sheetDefs(ctx, "status").filter(([, sd]) => sd.type !== "tag").map(([id, sd]) => [id, sd.name || id]) },
      { key: "combat.initiative", label: "先攻", type: "value", placeholder: "例如 self.敏捷", note: "self 是出手的人；同一順位裡數值高的先出手" },
      { key: "combat.power", label: "戰力", type: "value", placeholder: "目前生命",
        note: "雙方戰力總和的比值決定位階差（碾壓、優勢、均衡、劣勢、絕望），交給說書人決定寫法" },
      { key: "combat.dying.status", label: "瀕死：狀態", type: "select", empty: "（沒有瀕死，生命歸零就戰敗）",
        options: sheetDefs(ctx, "status").filter(([, sd]) => sd.type === "tag").map(([id, sd]) => [id, sd.name || id]),
        note: "具名人物生命歸零時先進入瀕死（標籤型狀態的某個選項），持續時間到了或再受攻擊才戰敗；選項的「持續」決定能撐多久" },
      { key: "combat.dying.option", label: "瀕死：選項", placeholder: "例如 瀕死" },
      { key: "combat.enemy_actions", label: "敵方出手上限", type: "int", placeholder: 4,
        note: "每回合個別寫給說書人的敵方出手數；超過的照樣結算，事實合併成一句" },
      { key: "combat.tiers", label: "位階差門檻", type: "value", placeholder: "[3, 1.5, 0.67, 0.33]",
        note: "由大到小四個數：碾壓、優勢、均衡、劣勢的下限（再低是絕望）" },

      { type: "section", label: "交給 AI 的部分", tab: "rules", note: "說書人寫完每一回合後，回合後整理照劇情提議變化，程式檢查後才套用（畫面會列出來，撤回回合時一起還原）。" },
      { key: "ai.items", label: "物品換手上限", type: "int", placeholder: 10,
        note: "劇情寫到付錢、買賣、收下、交出、偷走時，AI 提議雙方物品的增減，一筆最多幾個；0＝不讓 AI 動物品。要向人物買東西，人物要有「身上的物品」" },
      { key: "ai.verdict", label: "其他行動由 AI 裁定", type: "bool", default: true,
        note: "玩家做了清單外的事（說服、欺騙、攀爬……）時，由 AI 依情境判斷成功、部分成功或失敗，說書人照結果寫；取消勾選＝不判定。AI 可依劇情調整的數值在「人物卡欄位」各表的「AI 調整」欄勾選" },
      { key: "ai.schedule", label: "AI 安排所有人物的行程", type: "bool", default: false,
        note: "每個遊戲日由 AI 替人物排一次行程（一天多一次 AI 呼叫），只排你沒手寫的時段，只能選開放中的地點。也可以只在個別人物的「行程」勾選；人物那邊的設定優先" },

      ...generateFields(ctx),
    ];
  }

  // AI 新增事物（world.json 的 generate）：只有開關；數量上限與新事物的數值由程式決定
  function generateFields(ctx) {
    return [
      { type: "section", label: "進階：AI 新增事物", tab: "world",
        note: "說書人寫到新登場的事物時，程式依這裡的開關建檔（只存在那一局的存檔，可以「另存為新世界」）。數量上限與數值由程式決定：人物用屬性的初始值、物品只用內建原型（雜物、線索、鑰匙）、地點的前往耗時沿用附近的路。" },
      { key: "generate.character", label: "允許 AI 新增人物", type: "bool", default: true },
      { key: "generate.item", label: "允許 AI 新增物品", type: "bool", default: true },
      { key: "generate.location", label: "允許 AI 新增地點", type: "bool", default: true, note: "新地點和主角所在的地點相連。" },
      { key: "generate.quest", label: "允許 AI 新增任務", type: "bool", default: false,
        note: "說書人寫到有人託付事情時建成委託：由委託人提出，沒有委託人時放到所在地點的任務板。沒有獎勵與期限。" },
    ];
  }

  const useFields = () => [
    effectsTable("use.effects", "使用效果"),
    { key: "use.fact", label: "事實（給說書人）", type: "textarea", rows: 2, tpl: true },
    { key: "use.consume", label: "用掉一個", type: "bool", default: true },
  ];

  // 人物身上的物品、收到東西時的反應
  const tradeFields = (ctx) => [
    { key: "inventory", label: "身上的物品", type: "counts", options: () => ctx.items,
      note: "運算式 npc.inv.<物品>；商人要賣的東西也寫在這裡（劇情裡買下時 AI 提議換手，程式檢查數量）；死亡時留在原地供搜刮" },
    { key: "on_give", label: "收到東西時", type: "table", note: "依序檢查，第一個符合的生效（with_item 是收到的物品）",
      columns: [{ key: "items", label: "只限這些物品", type: "sub", width: "22%",
        summary: (r) => (r.items || []).join("、") || "任何物品",
        schema: () => [{ key: "items", label: "物品", type: "multi", options: ctx.items }] },
        { key: "when", label: "條件", width: "22%" },
        { key: "$fx", label: "效果", type: "sub", width: "16%", summary: (r) => (has(r.effects) ? Object.keys(r.effects).join("、") : "（無）"),
          schema: () => [effectsTable("effects", "效果")] },
        { key: "fact", label: "事實（給說書人）", tpl: true }] },
  ];

  const summonField = { key: "summon", label: "安排出場", type: "summon",
    note: "玩家能不能從未登場角色把這個人叫來（不占回合）。有條件時 npc 是這個人物" };
  const summonText = (v) => (v === false ? "不能" : v && typeof v === "object" ? `有條件：${v.when}` : "可以");

  function character(ctx) {
    const locs = [...ctx.locations, ["away", "不在場（away）"]];
    const out = [
      { type: "section", label: "基本" },
      { key: "id", label: "ID", readonly: true, note: "等於檔名；要改請按上方的「改 ID」（用到它的地方一起改）" },
      { key: "name", label: "名稱", optional: false },
      { key: "gender", label: "性別" },
      { key: "age", label: "開場年齡", type: "int", note: "會隨遊戲中的年份增長" },
      birthdayField(ctx, { label: "生日", note: "用來在遊戲中增長年齡；沒寫時算新年第一天" }),
      { key: "brief", label: "一行簡介", note: "人物多時，不在場或超過上限的人物只給說書人這一行", ai: { kind: "character", pick: "brief" } },
      { key: "minor", label: "配角", type: "bool", note: "不能當主角；不在場時不告訴說書人，在場時只給簡介與描述" },
      { key: "factions", label: "陣營", type: "multi", ordered: true, options: factionOpts(ctx),
        note: factionOpts(ctx).length ? "第一個勾的是主要陣營" : "世界設定還沒有陣營" },
      summonField,
      ...customFields(ctx, "character", "描述"),
      { type: "section", label: "動機", folded: true,
        note: "人物想要什麼、隱瞞什麼、接下來會主動做什麼：讓說書人寫出主動的人物。空白的重要人物連續登場 2 回合後由 AI 補上（只存在那一局）。" },
      { key: "agenda.want", label: "想要", type: "textarea", rows: 2, placeholder: "例如：找回被龍奪走的家傳戰錘" },
      { key: "agenda.hide", label: "隱瞞", type: "textarea", rows: 2, placeholder: "例如：其實曾經背叛過王國騎士團" },
      { key: "agenda.next", label: "接下來會", type: "textarea", rows: 2, placeholder: "例如：打聽主角的來歷，試探能不能同行" },
    ];
    for (const [group, label] of [["status", "狀態"], ["attrs", "能力值"], ["skills", "技能"]]) {
      out.push({ type: "section", label, note: "空白表示使用世界的預設值（顯示為淡色）。" });
      for (const [id, sd] of sheetDefs(ctx, group)) {
        out.push(sd.type === "tag"
          ? { key: `${group}.${id}`, label: sd.name || id, type: "select", options: tagOpts(sd), dflt: tagInit(sd) }
          : { key: `${group}.${id}`, label: sd.name || id, type: "int", placeholder: sd.init ?? "" });
      }
    }
    out.push({ type: "section", label: "戰鬥", folded: !ctx.world.combat, note: "主角的招式在戰鬥模式中變成行動；同行者與敵人自動出招。" },
      ...combatFields(ctx));
    out.push({ type: "section", label: "身上的物品", folded: !(ctx.items || []).length,
      note: "劇情寫到買賣、付錢、交出、偷走時，回合後整理會照劇情調整雙方的物品（程式檢查真的有才套用）；死亡時留在原地。" }, ...tradeFields(ctx));
    const restOn = !!(ctx.world.calendar?.week || ctx.world.calendar?.holidays);
    out.push({ type: "section", label: "行程", note: "「平時」是平常所在的地點，也可以依時段另外指定。當主角或同行時行程不生效。"
        + "每個時段照這個順序決定：手寫的時段（休息日看「休息日行程」，平日的時段不套用）→ AI 排的行程（有勾選時）→ 平時。排到沒開放的地點就往下一個退。" },
      { key: "schedule", label: restOn ? "平日" : "所在地點", type: "table",
        keyed: { label: "時段", type: "select", options: [["default", "平時"], ...slots(ctx).map((s) => [s, s])],
          scalar: true, width: "11em", keep: ["rest", "ai"] },
        columns: [{ key: "$value", label: "地點", type: "select", options: locs, width: "15em" }] },
      ...(restOn ? [{ key: "schedule.rest", label: "休息日行程", type: "table",
        note: "週休與放假的假日。沒寫的時段交給 AI（有勾選時）或待在平時的地點；寫「平時」等於整天都照這裡",
        keyed: { label: "時段", type: "select", options: [["default", "平時"], ...slots(ctx).map((s) => [s, s])], scalar: true, width: "11em" },
        columns: [{ key: "$value", label: "地點", type: "select", options: locs, width: "15em" }] }] : []),
      { key: "schedule.ai", label: "由 AI 安排行程", type: "tri", yes: "是", no: "否",
        note: "每個遊戲日由 AI 排一次沒手寫的時段（依人物的簡介、動機與當天是不是休息日、假日）。不選＝照世界設定（規則 › 交給 AI 的部分）" });
    return out;
  }

  function location(ctx) {
    return [
      { type: "section", label: "基本" },
      { key: "id", label: "ID", readonly: true, note: "等於檔名；要改請按上方的「改 ID」（用到它的地方一起改）" },
      { key: "name", label: "名稱", optional: false },
      { key: "aliases", label: "別名", type: "csv", placeholder: "例如：酒館, 旅店",
        note: "玩家用這些說法也算是提到這個地點（判斷「要不要移動」時用）" },
      { key: "area", label: "區域", note: "例如：邊境荒野。目前只用於顯示與分組" },
      { key: "indoor", label: "室內／室外", type: "tri", yes: "室內", no: "室外" },
      { key: "desc", label: "描述", type: "textarea", rows: 4, ai: { kind: "location", pick: "desc" }, note: "避免寫特定時段的景象（例如「清晨霧最濃」），模型容易在其他時段照抄；特定時段的景象寫在下方「時段描述」" },
      { key: "open", label: "開放條件", type: "text", expr: true,
        note: "選填的運算式：不成立時，人物的行程與 AI 行程不會把人排到這裡（例如休息日不開：not time.rest；深夜不開：time.slot_name != '深夜'）。玩家能不能走進來由出口的條件決定" },
      { key: "slot_desc", label: "時段描述", type: "table",
        note: "這個時段改用這段描述（例如深夜的酒館），沒寫的時段用上方的描述",
        keyed: { label: "時段", type: "select", options: slots(ctx).map((s) => [s, s]), scalar: true, width: "18%" },
        columns: [{ key: "$value", label: "描述" }] },
      { key: "weather", label: "固定天氣", type: "select", options: weatherOpts, empty: "（照季節變化）",
        note: "火山、地底、結界等：主角在這裡時一律是這個天氣。選項來自世界設定的天氣權重" },
      ...customFields(ctx, "location", "自訂欄位"),
      { type: "section", label: "出口",
        note: "出口預設雙向（不繼承條件）；只想單向時勾「單向」。所有地點都沒有出口時，視為全部互通。耗時空白時用「前往」行動的耗時。" },
      { key: "exits", label: "可前往", type: "table",
        columns: [
          { key: "to", label: "前往", type: "select", options: ctx.locations.filter(([id]) => id !== ctx.self), width: "22%" },
          { key: "time", label: "耗時（時段）", type: "value", width: "72px", title: "可以寫運算式；空白時用「前往」行動的耗時" },
          { key: "ticks", label: "耗時（刻）", type: "value", width: "72px", title: "可以寫運算式" },
          { key: "desc", label: "途中描述" },
          { key: "when", label: "開放條件（運算式）", width: "26%" },
          { key: "oneway", label: "單向", type: "bool", width: "44px" },
        ] },
      { type: "section", label: "環境物", note: "地點裡看得到、可以點選的東西。寫了「撿起後變成」的物品才能撿；撿走後就從這裡消失。行動的 objects 可以限定只對某些環境物。" },
      { key: "objects", label: "環境物", type: "table",
        columns: [
          { key: "name", label: "名稱", width: "16%" },
          idCol,
          { key: "desc", label: "描述" },
          { key: "when", label: "出現條件（運算式）", width: "20%" },
          { key: "item", label: "撿起後變成（物品 ID）", width: "16%" },
        ] },
    ];
  }

  function scenario(ctx) {
    const chars = ctx.characters;
    const locs = ctx.locations;
    const slotOpts = slots(ctx).map((s, i) => [i, s]);
    // 有月份時用「月／日」（月份下拉），沒有月份時用「一年中的第幾天」
    const months = monthsOf(ctx);
    const date = months.length
      ? [{ key: "start.month", label: "月", type: "select", num: true, options: months.map((m, i) => [i + 1, m.name || `${i + 1} 月`]) },
        { key: "start.date", label: "日", type: "int" }]
      : [{ key: "start.day_of_year", label: "一年中的第幾天", type: "int" }];
    const all = [
      { type: "section", label: "基本", tab: "basic" },
      { key: "name", label: "劇本名稱", optional: false },
      { key: "description", label: "簡介", type: "textarea", rows: 2 },
      { key: "opening", label: "開場白", type: "textarea", rows: 8, optional: false, note: "可用 {player.name} 等寫法", ai: { kind: "opening", pick: "opening" } },

      { type: "section", label: "劇情骨架", tab: "skeleton",
        note: "整個故事的主要衝突、主角的目標與幕次。空白時，有 AI 說書人的話開局由 AI 規劃（只存在那一局）。幕次寫了結束條件就由程式判定，沒寫由 AI 判斷這一幕的目標是否達成。" },
      { key: "skeleton.conflict", label: "主要衝突", type: "textarea", rows: 2, placeholder: "例如：紅龍伊格尼斯盤據龍谷，王國懸賞屠龍者" },
      { key: "skeleton.goal", label: "主角的目標", type: "textarea", rows: 2, placeholder: "例如：集結夥伴，討伐紅龍，重振家族榮光" },
      { key: "skeleton.acts", label: "幕次（最多 6 幕）", type: "table",
        columns: [{ key: "goal", label: "這一幕的目標", width: "55%" },
          { key: "until", label: "結束條件（選填，運算式）", title: "成立時進入下一幕，例如 quests.集結勇士.status == 'done'" }] },
      { key: "skeleton.twists", label: "預定轉折", type: "table",
        note: "每個轉折是一條伏筆：先暗示「玩家看到的」，到了指定的幕才揭曉「真相」。人物、地點、陣營要用世界裡有的名稱。",
        columns: [{ key: "text", label: "玩家看到的（伏筆）", width: "34%" },
          { key: "truth", label: "真相（揭曉時）", width: "40%" },
          { key: "act", label: "第幾幕起揭曉", type: "int", width: "90px" }] },

      { type: "section", label: "出場人物", tab: "cast",
        note: "列出要出場的世界人物；整個清單留空時，世界的所有人物都出場。劇本專屬人物一律出場。"
          + "「只在這個劇本改」可以換掉人物的年齡、簡介、陣營、行程等（例如多年後的續章）；要改更多欄位時，在「劇本專屬行動」分頁第二排建立同 ID 的人物。" },
      { key: "cast", label: "出場", type: "table",
        columns: [{ key: "id", label: "人物", type: "select", options: ctx.worldCharacters, width: "30%" },
          { key: "override", label: "只在這個劇本改", type: "sub",
            note: "空白的欄位沿用世界的人物卡；填了就整個取代（例如陣營、行程）。",
            summary: (r) => { const k = Object.keys(r.override || {}); return k.length ? `改了 ${k.length} 項` : "（沿用人物卡）"; },
            schema: () => [
              { key: "override.age", label: "年齡", type: "int" },
              { key: "override.brief", label: "一行簡介" },
              { key: "override.minor", label: "配角", type: "tri", yes: "是配角", no: "不是配角" },
              { key: "override.gender", label: "性別" },
              { ...summonField, key: "override.summon" },
              { key: "override.factions", label: "陣營", type: "multi", ordered: true, options: factionOpts(ctx), note: "第一個勾的是主要陣營" },
              { key: "override.schedule", label: "行程", type: "table",
                keyed: { label: "時段", type: "select", options: [["default", "平時"], ...slots(ctx).map((s) => [s, s])], scalar: true, width: "40%" },
                columns: [{ key: "$value", label: "地點", type: "select", options: [...locs, ["away", "不在場（away）"]] }] },
            ] }],
        toRow: (item) => (typeof item === "string" ? { id: item }
          : (({ id, ...rest }) => (Object.keys(rest).length ? { id, override: rest } : { id }))(item)),
        fromRow: (row) => (row.override && Object.keys(row.override).length ? { id: row.id, ...row.override } : row.id) },

      { type: "section", label: "可選主角", tab: "cast", note: "開新局時選擇。起始地點、住處、物品、開場白都可以個別指定，空白時用下方「開局」的設定。" },
      { key: "playable", label: "主角", type: "table",
        columns: [
          { key: "id", label: "人物", type: "select", options: chars, width: "18%" },
          { key: "location", label: "起始地點", type: "select", options: locs, width: "16%" },
          { key: "home", label: "住處", type: "select", options: locs, width: "16%" },
          { key: "items", label: "物品", type: "counts", options: ctx.items, width: "24%" },
          { key: "opening", label: "專屬開場白", type: "textarea" },
        ] },

      { type: "section", label: "開局", tab: "start" },
      { key: "start.location", label: "起始地點", type: "select", options: locs },
      { key: "start.year", label: "年", type: "int" },
      ...date,
      { key: "start.day", label: "從第幾天開始計數", type: "int", placeholder: 1 },
      { key: "start.slot", label: "時段", type: "select", options: slotOpts, num: true },
      { key: "start.tick", label: "刻度", type: "int", placeholder: 0 },
      { key: "start.items", label: "起始物品", type: "counts", options: ctx.items },
      { key: "start.party", label: "開局即同行", type: "multi", options: chars, note: "這些人物開局就和主角同行" },

      { type: "section", label: "章節接續", tab: "continue",
        note: "這個劇本接在哪些劇本之後。上一章走到結局時會保存傳承，開新局時可以選擇帶入；帶入哪些由下方「繼承」決定。沒繼承的上一章旗標仍可用 legacy.flags.<名稱> 讀取。" },
      { key: "continues", label: "接在這些劇本之後", type: "multi", options: ctx.scenarios.filter(([id]) => id !== ctx.scenario),
        note: "都不勾表示這是獨立的劇本（或第一章）" },
      { type: "section", label: "繼承", tab: "continue", note: "上一章的主角和這一章相同時，開新局可以帶入這些。都不勾就不帶。" },
      { key: "inherit.attrs", label: "能力值", type: "multi", all: true, options: sheetDefs(ctx, "attrs").map(([id, sd]) => [id, sd.name || id]) },
      { key: "inherit.skills", label: "技能", type: "multi", all: true, options: sheetDefs(ctx, "skills").map(([id, sd]) => [id, sd.name || id]) },
      { key: "inherit.status", label: "狀態", type: "multi", all: true, options: sheetDefs(ctx, "status").map(([id, sd]) => [id, sd.name || id]) },
      { key: "inherit.items", label: "物品", type: "multi", all: true, options: ctx.items },
      { key: "inherit.rel", label: "人際關係", type: "multi", all: true, options: chars, note: "牽涉這些人的關係（誰對誰的好感、信任…）帶過來" },
      { key: "inherit.party", label: "同行者", type: "multi", all: true, options: chars, note: "上一章結束時的同行者；帶入時取代「開局即同行」" },
      { key: "inherit.flags", label: "旗標（前綴）", type: "csv", placeholder: "例如：月娘, 龍", note: "名稱以這些字開頭的旗標帶過來" },
    ];
    // ctx.part：basic、cast、start、continue（劇本分頁的子分頁）；沒有時是全部
    const out = [];
    let keep = true;
    for (const f of all) {
      if (f.type === "section") keep = !ctx.part || f.tab === ctx.part;
      if (keep) out.push(f);
    }
    return out;
  }

  // === 清單型檔案：一個檔案裡有很多筆（物品、行動、事件、世界書、關係、結局） ===

  const relDefs = (ctx) => sheetDefs(ctx, "relation");
  const effectsTable = (key, label, note) => ({
    key, label, type: "table",
    note: note || "效果路徑例如 npc.信任、player.status.生命、player.skills.劍術、inv.治療藥水、flags.相識、rel.甲.乙.tags、npc.factions、mode、weather。值：數字＝加減；=運算式＝直接設定；其他文字＝加上運算式的結果；true／false＝設定旗標。mode 的值寫 {\"enter\": \"模式ID\"} 或 \"exit\"；weather 寫 {\"set\": \"暴風雪\", \"until\": {\"day\": \"time.day + 1\", \"slot\": 0}}（until 沒寫時只到下一個時段）或 null（解除）。",
    keyed: { label: "效果路徑", width: "45%", mono: true, expr: true, exprCheck: false },
    columns: [{ key: "$value", label: "值", type: "value", exprCheck: false }],
  });
  const fx = (key, label, note) => {
    const t = effectsTable(key, label, note);
    t.keyed.scalar = true;
    return t;
  };

  function outcome(prefix, title, note) {
    return [
      { type: "section", label: title, note },
      fx(`${prefix}effects`, "效果"),
      { key: `${prefix}fact`, label: "裁定事實", type: "textarea", rows: 2, note: "給說書人的事實，可用 {player.name}、{npc.name}" },
      { key: `${prefix}chronicle`, label: "記入大事記", type: "bool" },
    ];
  }

  const items = {
    title: "物品", folder: "items.json",
    label: (it) => `${it.name || "（未命名）"}${it.hidden ? "（隱藏）" : ""}`,
    brief: (it) => [it.value && `價值 ${it.value}`, it.desc].filter(Boolean).join("・"),
    blank: () => ({ name: "新物品" }),
    item: (ctx) => [
      { type: "section", label: "物品" },
      { key: "name", label: "名稱", optional: false },
      { key: "id", label: "ID（選填）", placeholder: "空白時從名稱產生", note: "運算式用 inv.<ID> 讀取持有數量；同 ID 的劇本物品會取代世界物品" },
      { key: "desc", label: "描述", type: "textarea", rows: 2, ai: { kind: "item", pick: "desc" } },
      { key: "hidden", label: "不告訴說書人", type: "bool" },
      { key: "value", label: "價值", type: "int", note: "參考價值：說書人寫買賣時參考，程式不結算價格" },
      ...useFields(),
      ...customFields(ctx, "item", "自訂欄位"),
    ],
  };

  // 招式：命中檢定（沒寫一定命中）、傷害或治療、自動出招的條件與優先度
  const hitFields = (ctx) => [
    { key: "hit.dice", label: "骰型", placeholder: ctx.world.dice?.default || "2d6" },
    { key: "hit.bonus", label: "加值", type: "value", placeholder: "例如 self.力量 // 10" },
    { key: "hit.dc", label: "難度", type: "value", placeholder: "例如 9", note: "對抗檢定（下方填了對方）時留空" },
    { key: "hit.adv", label: "優勢／劣勢", type: "value", placeholder: "0" },
    { key: "hit.vs.bonus", label: "對抗：對方加值", type: "value", placeholder: "例如 foe.敏捷 // 10" },
    { key: "hit.vs.dice", label: "對抗：對方骰型", placeholder: "和出手方相同" },
  ];
  const hitText = (r) => { const h = r.hit; if (!h || typeof h !== "object") return "一定命中";
    return h.vs ? "對抗檢定" : `難度 ${h.dc ?? "?"}`; };
  const MOVE_TARGETS = [["foe", "敵方"], ["ally", "己方"], ["self", "自己"]];
  const moves = {
    title: "招式", folder: "moves.json",
    label: (m) => m.name || "（未命名）",
    brief: (m) => [m.damage && `傷害 ${m.damage}`, m.heal && `治療 ${m.heal}`].filter(Boolean).join("，") || m.desc,
    blank: () => ({ name: "新招式", damage: "roll('1d6')" }),
    item: (ctx) => [
      { type: "section", label: "招式" },
      { key: "name", label: "名稱", optional: false },
      { key: "id", label: "ID（選填）", placeholder: "空白時從名稱產生" },
      { key: "desc", label: "說明", type: "textarea", rows: 2 },
      { key: "target", label: "對象", type: "select", options: MOVE_TARGETS, dflt: "foe" },
      { key: "damage", label: "傷害", type: "value" },
      { key: "heal", label: "治療", type: "value" },
      { key: "when", label: "自動出招條件" },
      { key: "priority", label: "優先度", type: "int" },
      { type: "section", label: "命中", note: "整區留空表示一定命中" },
      ...hitFields(ctx),
    ],
  };

  // 敵人範本：一次性的雜兵，數值只寫和人物卡欄位預設不同的
  const enemies = {
    title: "敵人", folder: "enemies.json",
    label: (e) => e.name || "（未命名）",
    blank: () => ({ name: "新敵人", moves: [] }),
    item: (ctx) => [
      { type: "section", label: "敵人" },
      { key: "name", label: "名稱", optional: false },
      { key: "id", label: "ID（選填）", placeholder: "空白時從名稱產生" },
      { key: "brief", label: "一行簡介" },
      movesField(ctx),
      { key: "flee_at", label: "逃走門檻", type: "value" },
      { key: "factions", label: "陣營", type: "multi", ordered: true, options: factionOpts(ctx) },
      lootField(ctx),
    ],
  };
  // 雜兵倒下時留在原地的東西（主角用「搜刮」拿走）
  const lootField = (ctx) => ({ key: "loot", label: "掉落物", type: "table", note: "倒下時依機率留在原地，主角用「搜刮」拿走",
    columns: [{ key: "item", label: "物品", type: "select", options: () => ctx.items, width: "40%" },
      { key: "count", label: "數量", type: "value", title: "可以寫運算式，例如 roll('1d6')；沒寫是 1" },
      { key: "chance", label: "機率（0～1）", type: "value", expr: false, width: "90px", title: "沒寫是 1（一定掉）" }] });

  const actions = {
    title: "行動", folder: "actions.json",
    filters: [
      ["對人物", (a) => [a.target].flat().some((t) => ["npc", "absent", "any"].includes(t))],
      ["對物品", (a) => [a.target].flat().includes("item") || !!a.with_item],
      ["對環境物", (a) => [a.target].flat().includes("object")], ["對出口", (a) => [a.target].flat().includes("exit")],
      ["綁定技能", (a) => !!a.skill], ["有檢定", (a) => !!a.check], ["限定模式", (a) => !!a.modes?.length],
      ["停用的內建行動", (a) => !!a.disabled],
    ],
    label: (a) => `${a.name || "（未命名）"}`,
    blank: () => ({ name: "新行動", target: "npc", ticks: 1 }),
    item: (ctx) => [
      { type: "section", label: "行動", note: "同 ID 的劇本行動會取代世界行動。內建行動（觀察、前往、撿起、丟棄、等待、其他）不必寫；寫同名的行動可以只改其中幾個欄位，勾「停用」可以拿掉（「其他」不能停用）。" },
      { key: "name", label: "名稱", optional: false },
      { key: "id", label: "ID（選填）", placeholder: "空白時從名稱產生" },
      { key: "disabled", label: "停用", type: "bool", note: "只用來拿掉同名的內建行動" },
      { key: "hint", label: "說明（給意圖解析）", type: "textarea", rows: 2, note: "描述哪些玩家輸入屬於這個行動" },
      { key: "target", label: "對象", type: "multi", collapse: true,
        options: [["self", "自己"], ["here", "這裡"], ["npc", "在場人物"], ["absent", "不在場人物"], ["item", "背包物品"],
          ["object", "環境物"], ["exit", "出口"], ["skill", "技能（修練）"], ["any", "自己或在場人物"]],
        note: "玩家點了哪一類東西時，選單會出現這個行動。可以勾好幾種；都不勾等於「自己」" },
      { key: "items", label: "只對這些物品", type: "csv", note: "物品 ID，以逗號分隔；對象含「背包物品」時有效（物品本身就是對象，例如喝藥水）" },
      { key: "with_item", label: "搭配物品（組合互動）", type: "counts", options: ctx.items, min: 0,
        note: "拿物品對別的對象用（例如把火藥桶丟向巨龍）：持有其中任一件時才出現，玩家先選物品再選對象。數量是每次消耗幾個（0＝不消耗）。和「只對這些物品」不同：那是物品本身當對象。運算式用 with_item 讀玩家選的物品 ID" },
      { key: "objects", label: "只對這些環境物", type: "csv", note: "環境物 ID；對象含「環境物」時有效" },
      { key: "modes", label: "只在這些模式中", type: "multi", options: modeOpts(ctx), note: "都不勾表示只在平常（沒有模式）時出現" },
      { key: "for", label: "只有這些主角能用", type: "multi", options: ctx.characters, note: "都不勾表示所有主角；不符合時這個行動完全不出現" },
      { key: "where", label: "只能在這些地點", type: "multi", options: ctx.locations, note: "都不勾表示任何地點" },
      { key: "time", label: "耗時（時段）", type: "value", placeholder: ctx.world.default_action_time ?? 1, note: "可以寫運算式" },
      { key: "ticks", label: "耗時（刻）", type: "value", placeholder: ctx.world.default_action_ticks ?? 0, note: "和時段相加；兩個都空白時用世界預設" },
      { key: "requires", label: "可用條件", mono: true, placeholder: "例如 npc.好感 >= 15" },
      { key: "heavy", label: "重行動", type: "bool",
        note: "會改變狀態的行動（例如邀請同行、贈送）：玩家打字時要明確寫出動作，否則先問「要執行嗎？」，避免只是聊到就觸發" },
      { key: "words", label: "明確的動詞", type: "csv", placeholder: "例如：雇用, 招募",
        note: "重行動的玩家輸入要含這些詞之一才直接執行；沒寫時用行動名稱" },
      fx("cost", "代價（不論成敗）"),
      { type: "section", label: "綁定技能",
        note: "綁定後：技能不到最低值時不能用，檢定多加技能加值，用了技能會成長。「修練」（對象勾「技能」）不選技能，用玩家選的技能，填成長倍率即可。全部留空＝不綁定。" },
      { key: "skill.id", label: "技能", type: "select", options: sheetDefs(ctx, "skills").map(([id, sd]) => [id, sd.name || id]),
        empty: "（不指定；修練時是玩家選的技能）" },
      { key: "skill.min", label: "最低技能值", type: "int", placeholder: "0", note: "主角的技能不到這個值時，這個行動不出現" },
      { key: "skill.bonus", label: "檢定加值", type: "value", placeholder: "v // 20", note: "v 是主角的技能值；空白時是 v // 20" },
      { key: "skill.grow", label: "成長倍率", type: "value", placeholder: "1", note: "乘上技能本身的成長量；大成功 ×2、大失敗不成長" },
      { key: "skill.teach", label: "請教", type: "bool", note: "對象的這項技能要比主角高才能用" },
      { type: "section", label: "檢定", note: "不需要擲骰時留空，直接在下方「無檢定時的結果」寫效果。骰型留空時用世界預設。" },
      { key: "check.dice", label: "骰型", placeholder: ctx.world.dice?.default || "2d6" },
      { key: "check.bonus", label: "加值", type: "value", placeholder: "例如 player.魅力 // 20" },
      { key: "check.dc", label: "難度", type: "value", placeholder: "例如 9", note: "對抗檢定（下方填了對方）時留空" },
      { key: "check.adv", label: "優勢／劣勢", type: "value", placeholder: "例如 1 if player.status.隱身 == '隱身中' else 0",
        note: "大於 0＝優勢（擲兩次取高）、小於 0＝劣勢（取低）；主角標籤狀態的優劣勢會加進來" },
      { key: "check.vs.bonus", label: "對抗：對方加值", type: "value", placeholder: "例如 npc.根骨 // 20",
        note: "填了就是對抗檢定：對方也擲骰，對方的總和就是難度（平手算主角成功）" },
      { key: "check.vs.dice", label: "對抗：對方骰型", placeholder: "和主角相同" },
      { key: "check.vs.adv", label: "對抗：對方優劣勢", type: "value", placeholder: "0" },
      { key: "check.crit", label: "大成功規則", type: "value", placeholder: "沿用世界設定", expr: false },
      { key: "check.fumble", label: "大失敗規則", type: "value", placeholder: "沿用世界設定", expr: false },
      ...outcome("success.", "成功"),
      ...outcome("failure.", "失敗"),
      ...outcome("crit.", "大成功", "整區留空時沿用「成功」"),
      ...outcome("fumble.", "大失敗", "整區留空時沿用「失敗」"),
      ...outcome("", "無檢定時的結果", "沒有檢定的行動寫在這裡"),
    ],
  };

  const events = {
    title: "事件", folder: "events.json",
    filters: [
      ["每回合檢查", (e) => !e.check_on || e.check_on === "turn"], ["跨日時", (e) => e.check_on === "day"],
      ["進入地點時", (e) => e.check_on === "enter"], ["經過時段交界", (e) => e.check_on === "slot"],
      ["隨機（有機率）", (e) => e.chance !== undefined || e.kind === "random"], ["可重複", (e) => e.once === false],
    ],
    label: (e) => e.name || e.id || "（未命名）",
    blank: () => ({ name: "新事件", when: "false" }),
    item: (ctx) => [
      { type: "section", label: "觸發", note: "每回合裁定後依序檢查。劇本專屬事件與世界事件同 ID 時取代世界的（工坊會提醒）。" },
      { key: "name", label: "名稱", optional: false },
      { key: "id", label: "ID（選填）", placeholder: "空白時從名稱產生" },
      { key: "kind", label: "類型", type: "select", options: [["forced", "必定觸發（forced）"], ["random", "隨機（random，需要機率）"]], empty: "依有沒有機率判斷" },
      { key: "check_on", label: "檢查時機", type: "select", options: [["turn", "每回合"], ["day", "跨日時"], ["enter", "進入地點時"], ["slot", "經過時段交界時"]], dflt: "turn",
        note: "「經過時段交界時」可以搭配條件 '午時（正午）' in time.crossed，連續跳過好幾個時段也不會漏掉" },
      { key: "at", label: "只在這些地點", type: "multi", options: ctx.locations },
      { key: "when", label: "條件", mono: true, optional: false, placeholder: "例如 npcs.莉莉絲.信任 >= 45" },
      { key: "chance", label: "機率（%）", type: "value", note: "可以寫運算式" },
      { key: "once", label: "只觸發一次", type: "bool", default: true },
      { key: "weight", label: "導演權重", type: "int", placeholder: "不由導演挑選",
        note: "寫了就不會自己觸發，改由敘事導演在劇情平淡時挑選（條件成立的才是候選，權重越高越常被挑）" },
      { key: "cooldown", label: "冷卻天數", type: "int", note: "可重複事件觸發後隔幾天才能再觸發" },
      { key: "npc", label: "事件中的 npc", type: "select", options: ctx.characters },
      { type: "section", label: "結果" },
      fx("effects", "效果"),
      { key: "fact", label: "事實", type: "textarea", rows: 3 },
      { key: "chronicle", label: "記入大事記", type: "bool", default: true, note: "跨日這類例行事件應取消" },
      { key: "interrupt", label: "打斷長時間的行動", type: "bool", default: true, note: "等待、休息這類跨好幾個時段的行動遇到這個事件（有事實時）就停下來" },
      { key: "hint", label: "劇情建議提示", type: "textarea", rows: 2, ai: { kind: "hint", pick: "hint" },
        note: "玩家看不到；說書人會暗示這個方向（不說破），劇情建議也會引導玩家朝這個事件前進" },
    ],
  };

  const keywords = {
    title: "關鍵字", folder: "keywords.json",
    label: (e) => (e.type === "secret" ? "🔒 " : "") + (e.name || "（未命名）"),
    brief: (e) => (Array.isArray(e.keys) && e.keys.length ? e.keys.join("、") : e.always ? "一律送出" : e.content),
    blank: () => ({ name: "新條目", keys: [], content: "" }),
    item: (ctx) => [
      { type: "section", label: "條目" },
      { key: "name", label: "名稱", optional: false, note: "秘密解鎖時，大事記寫「得知了『名稱』」" },
      { key: "id", label: "ID（選填）", placeholder: "空白時從名稱產生", note: "秘密解鎖時的旗標是 flags.revealed_<ID>" },
      { key: "type", label: "類型", type: "select", options: [["secret", "秘密"]], empty: "一般關鍵字" },
      { key: "keys", label: "關鍵字", type: "csv", note: "以逗號分隔；出現任一個就觸發" },
      { key: "exclude", label: "排除詞", type: "csv", note: "比對前先拿掉，例如寫景的「殘煙裊裊」" },
      { key: "scan", label: "掃描範圍", type: "select", options: [["all", "玩家輸入與最近的敘事"], ["input", "只掃玩家輸入"]], dflt: "all" },
      { key: "when", label: "條件", mono: true },
      { key: "always", label: "不看關鍵字，只看條件", type: "bool" },
      { key: "content", label: "內容", type: "textarea", rows: 5, optional: false },
      { type: "section", label: "秘密", note: "只有類型是「秘密」時有作用。解鎖前說書人完全看不到內容；解鎖後永久生效並設旗標 flags.revealed_<ID>。" },
      { key: "about", label: "講的是誰", type: "select", options: ctx.characters, note: "這個人當主角時，秘密一開始就算已知" },
      { key: "reveal.keys", label: "解鎖關鍵字", type: "csv", note: "只掃玩家輸入" },
      { key: "reveal.exclude", label: "解鎖排除詞", type: "csv" },
      { key: "reveal.when", label: "解鎖條件", mono: true, note: "只寫條件不寫關鍵字時，條件成立就自動解鎖" },
      { key: "reveal_text", label: "解鎖時的事實", type: "textarea", rows: 2 },
    ],
  };

  const relations = {
    title: "人際關係", folder: "relations.json",
    label: (r) => `${nameOf(r.from)} → ${nameOf(r.to)}`,
    blank: () => ({ from: "*", to: "$player" }),
    item: (ctx) => {
      const who = [["*", "任何人（*）"], ["$player", "主角（$player）"], ...ctx.characters];
      const out = [
        { type: "section", label: "關係", note: "有方向：甲對乙、乙對甲各一筆。多筆符合時越具體的越優先；沒寫的數值用世界預設。" },
        { key: "from", label: "誰", type: "select", options: who, required: true },
        { key: "to", label: "對誰", type: "select", options: who, required: true },
        { key: "tags", label: "標籤", type: "csv", note: "例如：舊識，師徒" },
        { type: "section", label: "初始數值", note: "空白表示用世界預設值。" },
      ];
      for (const [id, sd] of relDefs(ctx)) out.push({ key: `stats.${id}`, label: sd.name || id, type: "int", placeholder: sd.init ?? "" });
      return out;
    },
  };

  const endings = {
    title: "結局", listKey: "endings",
    label: (e) => `${e.name || e.id || "（未命名）"}`,
    blank: () => ({ name: "新結局", kind: "normal", when: "false", text: "" }),
    item: (ctx) => [
      { type: "section", label: "結局", note: "每回合結束時依序檢查，第一個成立的結局生效。走到結局時會保存傳承，接續的章節可以帶入。" },
      { key: "name", label: "名稱", optional: false },
      { key: "id", label: "ID（選填）", placeholder: "空白時從名稱產生", note: "下一章用 legacy.ending == '<ID>' 判斷上一章的結局" },
      { key: "kind", label: "類型", type: "select", options: [["good", "圓滿"], ["normal", "一般"], ["bad", "遺憾"]], required: true },
      { key: "for", label: "只適用這些主角", type: "multi", options: ctx.characters, note: "都不勾表示所有主角" },
      { key: "when", label: "條件", mono: true, optional: false },
      { key: "text", label: "結局方向（給說書人）", type: "textarea", rows: 4, optional: false, tpl: true },
    ],
  };


  // 任務：階段寫「類型＋對象」，由程式判定
  const STAGE_TYPES = [["reach", "到達地點"], ["talk", "和人交談"], ["deliver", "交付物品"], ["defeat", "擊敗敵人"],
    ["relation", "關係達到"], ["time", "到某個時段"], ["custom", "自訂條件"]];
  const stageFields = (ctx, row) => {
    const t = row.type || "custom";
    const npc = { key: "npc", label: "人物", type: "select", options: ctx.characters };
    const f = {
      reach: [{ key: "location", label: "地點", type: "select", options: ctx.locations }],
      talk: [npc],
      deliver: [{ key: "item", label: "物品", type: "select", options: () => ctx.items }, npc, { key: "count", label: "數量", type: "int", placeholder: 1 }],
      defeat: [{ key: "enemy", label: "敵人（ID）", note: "敵人範本的 ID；或改填下面的人物" }, { key: "count", label: "數量", type: "int", placeholder: 1 },
        { ...npc, label: "或：具名人物" }],
      relation: [npc, { key: "stat", label: "關係值", type: "select", options: sheetDefs(ctx, "relation").map(([id, sd]) => [id, sd.name || id]) },
        { key: "tier", label: "分級", note: "達到這個分級；或改填下面的數值" }, { key: "value", label: "或：數值達到", type: "value", expr: false }],
      time: [{ key: "slot", label: "時段", type: "select", options: slots(ctx).map((s) => [s, s]) }],
      custom: [{ key: "when", label: "條件", mono: true, expr: true }],
    }[t] || [];
    return [...f, fx("effects", "完成這個階段時的效果"), { key: "fact", label: "完成時的事實", type: "textarea", rows: 2, tpl: true }];
  };
  const quests = {
    title: "任務", folder: "quests.json",
    filters: [["委託", (q) => q.start === false && !!(q.giver || q.board)], ["隱藏", (q) => !!q.hidden], ["開局就進行", (q) => q.start === undefined || q.start === true]],
    label: (q) => `${q.name || "（未命名）"}${q.start === false && (q.giver || q.board) ? "（委託）" : ""}`,
    blank: () => ({ name: "新任務", stages: [{ type: "custom", when: "false", text: "" }] }),
    item: (ctx) => [
      { type: "section", label: "任務", note: "進度由程式依階段判定，說書人只拿到結果。運算式用 quests.<ID>.status（pending／active／done／failed）與 .stage；效果 quests.<ID> 寫 start、next、done、fail。" },
      { key: "name", label: "名稱", optional: false },
      { key: "id", label: "ID（選填）", placeholder: "空白時從名稱產生" },
      { key: "desc", label: "說明（玩家看得到）", type: "textarea", rows: 2 },
      { key: "giver", label: "委託人", type: "select", options: ctx.characters, empty: "（無）" },
      { key: "start", label: "什麼時候接下", type: "value", placeholder: "沒寫＝開局就進行中",
        note: "true＝開局就進行中；運算式＝條件成立時接下；false＝委託：玩家在委託人面前或任務板接下（也可以用效果 quests.<ID>: start 接下）" },
      { key: "board", label: "布告欄", type: "select", options: [...ctx.locations, ...(ctx.objects || [])], empty: "（無）",
        note: "start 是 false 時，玩家在這個地點（或點這個環境物的「查看委託」）也能接下" },
      { key: "hidden", label: "接下之前玩家看不到", type: "bool" },
      { key: "stages", label: "階段", type: "table", optional: false,
        columns: [{ key: "type", label: "類型", type: "select", options: STAGE_TYPES, width: "18%", init: "custom" },
          { key: "$target", label: "對象與條件", type: "sub", width: "26%",
            summary: (r) => summaryOf([r.location, r.npc, r.item, r.enemy, r.slot, r.when, r.stat && `${r.stat}${r.tier ? "≥" + r.tier : r.value !== undefined ? "≥" + r.value : ""}`]),
            schema: (r) => stageFields(ctx, r) },
          { key: "text", label: "目標說明（沒寫時程式產生）" }] },
      { type: "section", label: "期限與失敗" },
      { key: "deadline.time", label: "期限（時段，從接下起算）", type: "int" },
      { key: "deadline.ticks", label: "期限（刻）", type: "int" },
      { key: "fail_when", label: "失敗條件", mono: true, expr: true, placeholder: "例如 not npcs.巴林.alive" },
      { type: "section", label: "結果" },
      fx("effects", "完成時的效果（獎勵）"),
      { key: "fact", label: "完成時的事實", type: "textarea", rows: 2, tpl: true },
      fx("fail_effects", "失敗時的效果"),
      { key: "fail_fact", label: "失敗時的事實", type: "textarea", rows: 2, tpl: true },
    ],
  };

  let names = {};
  const nameOf = (id) => names[id] || id;
  const setNames = (ctx) => {
    names = Object.fromEntries(ctx.characters.map(([id, n]) => [id, n.replace(/（.*）$/, "")]));
    names["*"] = "任何人";
    names.$player = "主角";
  };

  return { world, character, location, scenario, lists: { items, moves, enemies, actions, events, keywords, quests, relations, endings }, setNames };
})();


// 工坊：左側是世界的檔案樹，右側編輯選取的檔案（表單或 JSON），下方顯示驗證結果。
// 修改後約 1 秒自動存檔（切換檔案、離開工坊、關閉視窗時立即存）；驗證有錯仍照存，檔案樹標紅點，開新局時才擋下。
// 撤銷／重做以「一次存檔」為單位，每個檔案在這次開啟工坊期間各自記錄。

const { api, el } = LB;

const S = {
  worlds: [],       // /api/workshop/worlds
  world: null,      // 目前的世界 id
  worldData: null,  // 目前世界的 world.json（表單需要它的欄位與數值定義）
  doc: null,        // 編輯中的檔案：{world, path, kind, list, part, tab, scenario, title, work, saved, savedMeta, entity, sel}
  tab: "world",     // 上方分頁（TABS 的 id）
  mode: "form",     // form | json
  form: null,
  items: [],        // 劇本表單的物品選項 [[id, 名稱]]
  moves: [],        // 人物與敵人的招式選項 [[id, 名稱]]
  validation: null,
  hist: new Map(),  // 「世界/檔案#種類」→ {stack: [JSON 文字…], pos}；stack[0] 是這次開啟工坊後第一次打開時的內容
};

const enc = encodeURIComponent;
const curWorld = () => S.worlds.find((w) => w.id === S.world);
const saver = LB.saver(1000);

// === 運算式輔助：可用名稱、自動完成、即時檢查；長文字的大視窗 ===
// 名稱清單（/api/workshop/names）在進入編輯某個世界時讀一次。kind：expr＝整格是運算式；tpl＝文字裡的 {運算式}

const ExprHelp = (() => {
  let names = [];
  const checked = new Map();   // 「kind|原始碼」→ 錯誤訊息（"" 表示沒問題），避免重複詢問伺服器
  let pop = null;              // 自動完成選單 {box, input, kind, list, at, from}

  async function load(world) {
    names = await api(`/api/workshop/names?world=${enc(world)}`).catch(() => []);
  }

  // 游標前正在打的名稱；tpl 只在還沒關上的 { 裡面才算
  function tokenAt(input, kind) {
    const before = input.value.slice(0, input.selectionStart ?? input.value.length);
    if (kind === "tpl" && before.lastIndexOf("{") <= before.lastIndexOf("}")) return null;
    const m = before.match(/[\p{L}\p{N}_.]*$/u);
    return { text: m[0], from: before.length - m[0].length };
  }

  function candidates(tok) {
    if (!tok) return [];
    const low = tok.toLowerCase();
    const starts = names.filter((n) => n.name.toLowerCase().startsWith(low) && n.name !== tok);
    const rest = names.filter((n) => !starts.includes(n) && n.name !== tok
      && (n.name.toLowerCase().includes(low) || n.desc.includes(tok)));
    return [...starts, ...rest].slice(0, 10);
  }

  function close() {
    if (pop) pop.box.remove();
    pop = null;
  }

  function insert(input, from, to, text) {
    const v = input.value;
    input.value = v.slice(0, from) + text + v.slice(to);
    const caret = from + text.length;
    input.focus();
    input.setSelectionRange(caret, caret);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }

  // 函式插入到左括號為止；以「.」結尾的名稱（flags.）留給玩家接著打
  const insertText = (n) => (n.group === "函式" ? n.name.replace(/\(.*$/, "(") : n.name);

  function accept(i) {
    const { input, list, from } = pop;
    const n = list[i];
    close();
    insert(input, from, input.selectionStart, insertText(n));
  }

  function show(input, kind) {
    const tok = tokenAt(input, kind);
    const list = tok ? candidates(tok.text) : [];
    if (!list.length) return close();
    if (!pop || pop.input !== input) {
      close();
      const box = el("div", "ac-pop");
      box.addEventListener("mousedown", (e) => e.preventDefault());   // 點選項時輸入框不要失去焦點
      document.body.append(box);
      pop = { box, input, kind };
    }
    Object.assign(pop, { list, at: 0, from: tok.from });
    draw();
    const r = input.getBoundingClientRect();
    Object.assign(pop.box.style, { left: `${Math.round(r.left)}px`, top: `${Math.round(r.bottom + 2)}px`,
      minWidth: `${Math.round(Math.min(Math.max(r.width, 260), 480))}px` });
  }

  function draw() {
    pop.box.replaceChildren(...pop.list.map((n, i) => {
      const row = el("div", "ac-item" + (i === pop.at ? " active" : ""));
      row.append(el("span", "mono", n.name), el("span", "small", n.desc));
      row.onclick = () => accept(i);
      return row;
    }));
  }

  function onKey(e) {
    if (!pop || pop.input !== e.target) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      pop.at = (pop.at + (e.key === "ArrowDown" ? 1 : pop.list.length - 1)) % pop.list.length;
      draw();
    } else if (e.key === "Enter" || e.key === "Tab") {
      accept(pop.at);
    } else if (e.key === "Escape") {
      close();
      e.stopPropagation();
    } else {
      return;
    }
    e.preventDefault();
  }

  // 即時檢查：停止打字半秒後問伺服器；有錯時輸入框標紅，訊息放在輸入框下方（滑過也看得到）
  async function check(input, kind) {
    const src = input.value.trim();
    let err = "";
    // value 欄位也可以是數字、true/false 或 JSON（例如天氣效果）：不是運算式就不檢查
    const literal = kind === "expr" && /^(-?\d+(\.\d+)?|true|false|null|[[{].*)$/s.test(src);
    if (src && !literal && (kind === "expr" || src.includes("{"))) {
      const key = `${kind}|${src}`;
      if (!checked.has(key)) {
        const r = await api(`/api/workshop/check_expr?src=${enc(src)}${kind === "tpl" ? "&template=1" : ""}`).catch(() => ({ error: "" }));
        checked.set(key, r.error);
      }
      err = checked.get(key);
    }
    if (input.value.trim() !== src) return;   // 檢查期間又改了：等下一次
    input.classList.toggle("expr-bad", !!err);
    input.title = err;
    let msg = input.nextElementSibling;
    if (!msg || !msg.classList.contains("expr-msg")) {
      if (!err || !input.parentNode) return;
      msg = el("div", "expr-msg");
      input.after(msg);
    }
    msg.textContent = err;
    msg.hidden = !err;
  }

  function attach(input, kind, checking = true) {
    input.spellcheck = false;
    input.setAttribute("autocomplete", "off");
    let timer = null;
    input.addEventListener("input", () => {
      show(input, kind);
      if (!checking) return;
      clearTimeout(timer);
      timer = setTimeout(() => check(input, kind), 500);
    });
    input.addEventListener("keydown", onKey);
    input.addEventListener("blur", () => { if (pop && pop.input === input) close(); });
    if (checking && input.value.trim()) setTimeout(() => check(input, kind), 0);   // 打開表單時檢查既有的內容
  }

  // 欄位名稱旁的「{…}」：列出可用的名稱（可搜尋），點一下插入到游標位置（tpl 自動加上大括號）
  function namesButton(getInput, kind) {
    const b = el("button", "mini names-btn", "{…}");
    b.type = "button";
    const sample = names.filter((n) => n.group === "主角").slice(2, 4).map((n) => n.name);
    b.title = kind === "tpl" ? `文字裡可以用 {運算式} 插入數值，例如 {player.name}。點一下看可用的名稱`
      : `可以寫運算式，例如 ${sample.join("、") || "player.name"}。點一下看可用的名稱`;
    b.onclick = (e) => { e.preventDefault(); openPanel(b, getInput(), kind); };
    return b;
  }

  function openPanel(anchor, input, kind) {
    const dlg = $("#dlg-names");
    const filter = $("#names-filter");
    const list = $("#names-list");
    const caret = input ? [input.selectionStart ?? input.value.length, input.selectionEnd ?? input.value.length] : null;
    $("#names-kind").textContent = kind === "tpl" ? "點一下名稱插入成 {名稱}。" : "點一下名稱插入到游標位置。";
    const draw = () => {
      const q = filter.value.trim().toLowerCase();
      const groups = new Map();
      for (const n of names) {
        if (q && !n.name.toLowerCase().includes(q) && !n.desc.includes(filter.value.trim())) continue;
        if (!groups.has(n.group)) groups.set(n.group, []);
        groups.get(n.group).push(n);
      }
      list.replaceChildren(...[...groups].map(([g, ns]) => {
        const box = el("div", "ngroup");
        box.append(el("h4", null, g));
        for (const n of ns) {
          const row = el("button", "nitem");
          row.type = "button";
          row.append(el("span", "mono", n.name), el("span", "small", n.desc));
          row.onclick = () => {
            dlg.close();
            if (!input) return;
            const text = kind === "tpl" ? `{${insertText(n)}}` : insertText(n);
            insert(input, caret[0], caret[1], text);
          };
          box.append(row);
        }
        return box;
      }));
      if (!groups.size) list.append(el("p", "small", "（沒有符合的名稱）"));
    };
    filter.value = "";
    filter.oninput = draw;
    draw();
    dlg.showModal();
    filter.focus();
  }

  // 長文字的「⤢」：在大視窗裡編輯，確定後寫回原本的欄位
  function longButton(getInput, title, kind) {
    const b = el("button", "mini long-btn", "⤢");
    b.type = "button";
    b.title = "在大視窗裡編輯";
    b.onclick = () => {
      const input = getInput();
      const dlg = $("#dlg-long");
      const ta = $("#long-text");
      $("#long-title").textContent = title;
      ta.value = input.value;
      dlg.returnValue = "";
      dlg.onclose = () => {
        if (dlg.returnValue === "ok" && ta.value !== input.value) {
          input.value = ta.value;
          input.dispatchEvent(new Event("input", { bubbles: true }));
        }
      };
      dlg.showModal();
      ta.focus();
    };
    return b;
  }

  return { load, attach, namesButton, longButton, close };
})();
Forms.hooks.expr = ExprHelp.attach;
Forms.hooks.names = ExprHelp.namesButton;
Forms.hooks.long = ExprHelp.longButton;

// === AI 輔助：欄位旁的「AI」按鈕。結果先放在預覽框（AI 草稿），按「套用」才寫進欄位（走一般的修改與撤銷） ===
// 欄位定義寫 ai: {kind, pick}：kind 是生成器的類別（/api/generate），pick 是回應裡要用的欄位（desc.<id> 取描述欄位）

const AIHelp = (() => {
  const el = LB.el;
  let target = null;   // {input, f}

  function scenarioId() {
    const w = curWorld();
    const sid = S.doc?.scenario || w?.scenarios[0]?.id;
    return sid ? `${S.world}.${sid}` : "";
  }

  // 給 AI 的參考：這個人物、地點、事件目前已經寫的文字（名稱、簡介、描述）
  function context() {
    const d = S.doc?.work;
    if (!d || typeof d !== "object") return "";
    const pick = (Array.isArray(d) ? d[S.doc.sel] : d) || {};
    const parts = [];
    for (const k of ["name", "brief", "desc", "text", "fact", "when"]) {
      const v = pick[k];
      if (typeof v === "string" && v.trim()) parts.push(`${k}：${v.trim()}`);
      else if (v && typeof v === "object") for (const [x, t] of Object.entries(v)) if (typeof t === "string" && t.trim()) parts.push(`${x}：${t.trim()}`);
    }
    return parts.join("\n").slice(0, 1200);
  }

  function pickValue(fields, pick) {
    const v = Forms.getPath(fields, pick);
    if (Array.isArray(v)) return v.join("、");
    return v == null ? "" : String(v);
  }

  function button(getInput, f) {
    const b = el("button", "mini ai-btn", "AI");
    b.type = "button";
    b.title = "請 AI 寫一份草稿（先預覽，按「套用」才寫進來，可以撤銷）";
    b.onclick = () => open(getInput(), f);
    return b;
  }

  function open(input, f) {
    if (!input) return;
    target = { input, f };
    $("#ai-title").textContent = `AI 草稿：${f.label}`;
    $("#ai-idea").value = "";
    $("#ai-preview").value = "";
    $("#ai-note").textContent = scenarioId() ? "可以先寫一句想法，按「產生」。" : "這個世界還沒有劇本：先新增一個劇本才能使用 AI。";
    $("#ai-apply").disabled = true;
    $("#ai-go").disabled = !scenarioId();
    $("#dlg-ai").showModal();
    $("#ai-idea").focus();
  }

  async function go() {
    const { f } = target;
    $("#ai-go").disabled = true;
    $("#ai-note").textContent = "AI 正在寫…（要等模型就緒）";
    try {
      const r = await api("/api/generate", { kind: f.ai.kind, scenario: scenarioId(), idea: $("#ai-idea").value.trim(), context: context() });
      const v = pickValue(r.fields, f.ai.pick);
      $("#ai-preview").value = v;
      $("#ai-apply").disabled = !v;
      $("#ai-note").textContent = v ? "這是 AI 草稿，可以先在框裡修改再套用。" + (r.notes?.length ? `（${r.notes.join("；")}）` : "")
        : "AI 的回應裡沒有這個欄位，再試一次或換個想法。";
    } catch (e) {
      $("#ai-note").textContent = e.message;
    } finally {
      $("#ai-go").disabled = false;
    }
  }

  function apply() {
    const { input } = target;
    input.value = $("#ai-preview").value;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    $("#dlg-ai").close();
  }

  function bind() {
    $("#ai-go").onclick = go;
    $("#ai-apply").onclick = apply;
    $("#ai-close").onclick = () => $("#dlg-ai").close();
    $("#ai-idea").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); go(); } });
  }

  return { button, bind, scenarioId };
})();
Forms.hooks.ai = AIHelp.button;

// === AI 補齊空白、潤飾、亂數名稱（0.13.0）：都先預覽，勾選後才寫進欄位（觸發一般的修改，存檔時記成一步撤銷） ===

const AITools = (() => {
  const el = LB.el;
  let rows = [];        // 預覽的每一條：{input, after（輸入框）, check}
  const SKIP = /(^|\.)(id|when|requires|fail_when|until|exit_when)$/;   // ID 與運算式不交給 AI

  // 表單裡可以填的欄位（不含表格裡的格子）：{input, key, label, kind}
  function fieldsOf(form) {
    const out = [];
    for (const row of form.querySelectorAll(".field[data-fp]")) {
      if (row.parentElement.closest(".field")) continue;   // 表格、子表單裡的格子
      const input = row.querySelector(":scope > input, :scope > textarea, :scope > select");
      if (!input || !input.name || input.disabled || input.readOnly || input.type === "checkbox") continue;
      if (SKIP.test(input.name) || input.classList.contains("mono")) continue;
      const label = row.querySelector(":scope > .flabel > label")?.firstChild?.textContent?.trim() || input.name;
      const kind = input.tagName === "TEXTAREA" ? "long" : input.tagName === "SELECT" ? "choice" : input.type === "number" ? "int" : "text";
      out.push({ input, key: input.name, label, kind });
    }
    // 表格裡的文字格子（0.14.1）：季節說明、陣營說明這類。標籤寫成「表格・那一列・欄位」，key 是格子的欄位路徑
    for (const td of form.querySelectorAll(".table td[data-fp]")) {
      if (td.closest(".table").closest(".field")?.parentElement?.closest(".table")) continue;   // 表格裡的表格（子表單）不算
      const input = td.querySelector(":scope > input[type=text], :scope > input:not([type]), :scope > textarea");
      const fp = td.dataset.fp;
      if (!input || input.disabled || input.readOnly || input.classList.contains("mono")) continue;
      if (SKIP.test(fp) || /\.\$key$/.test(fp) || /(^|\.)name$/.test(fp)) continue;   // 名稱、ID、鍵、運算式不交給 AI
      const field = td.closest(".field[data-fp]");
      const tr = td.closest("tr");
      const ths = [...td.closest("table").querySelectorAll("tr:first-child th")];
      const col = ths[[...tr.children].indexOf(td)]?.textContent.trim() || fp.split(".").pop();
      const rowName = tr.querySelector('td[data-fp$=".name"] input, td[data-fp$=".$key"] input')?.value.trim()
        || `第 ${Number(fp.split(".").slice(-2, -1)[0]) + 1 || "?"} 列`;
      const table = field?.querySelector(":scope > .flabel > label")?.firstChild?.textContent?.trim() || "";
      out.push({ input, key: fp, label: [table, rowName, col].filter(Boolean).join("・"), kind: input.tagName === "TEXTAREA" ? "long" : "text" });
    }
    return out;
  }

  // 參考範圍：同一份清單裡同一個欄位的數值，夾在世界設定的上下限之內
  function rangeFor(key) {
    const d = S.doc;
    const pool = d?.kind === "list" && Array.isArray(d.work) ? d.work : [];
    const vals = pool.map((x) => Forms.getPath(x?.data ?? x, key)).filter((v) => typeof v === "number");
    let lo = vals.length ? Math.min(...vals) : undefined, hi = vals.length ? Math.max(...vals) : undefined;
    const m = /^(attrs|skills|status)\.(.+)$/.exec(key);
    const sd = m && (S.worldData?.sheet?.[m[1]] || []).find((x) => x && (x.id || makeId(x.name)) === m[2]);
    if (sd && typeof sd.min === "number") lo = lo === undefined ? sd.min : Math.max(lo, sd.min);
    if (sd && typeof sd.max === "number") hi = hi === undefined ? sd.max : Math.min(hi, sd.max);
    return { min: lo, max: hi };
  }

  // 給 AI 的參考：這個表單已經寫好的文字
  const contextOf = (fields) => fields.filter((x) => x.input.value.trim() && x.kind !== "choice")
    .map((x) => `${x.label}：${x.input.value.trim()}`).join("\n").slice(0, 1500);

  function show(title, note) {
    $("#assist-title").textContent = title;
    $("#assist-note").textContent = note;
    $("#assist-list").replaceChildren();
    $("#assist-apply").disabled = true;
    rows = [];
    $("#dlg-assist").showModal();
  }

  function list(items) {   // items：[{input, label, before, after, reason}]
    rows = items.map((x) => {
      const box = el("div", "assist-row");
      const check = el("input");
      check.type = "checkbox";
      check.checked = true;
      const head = el("label", "assist-head");
      head.append(check, el("b", null, x.label));
      if (x.reason) head.append(el("small", null, "　" + x.reason));
      box.append(head);
      if (x.before) box.append(el("div", "small assist-before", x.before));
      let after;
      if (x.input.tagName === "SELECT") {
        after = x.input.cloneNode(true);
        after.removeAttribute("name");
        after.value = x.after;
      } else {
        after = el(x.input.tagName === "TEXTAREA" || String(x.after).length > 40 ? "textarea" : "input");
        if (after.tagName === "TEXTAREA") after.rows = Math.min(6, Math.max(2, Math.ceil(String(x.after).length / 50)));
        after.value = x.after;
      }
      after.className = "assist-after";
      box.append(after);
      $("#assist-list").append(box);
      return { input: x.input, after, check };
    });
    $("#assist-apply").disabled = !rows.length;
    $("#assist-all").checked = true;
  }

  async function run(op, getForm, getTitle) {
    const form = getForm();
    const fields = form ? fieldsOf(form) : [];
    const title = getTitle();
    const sid = AIHelp.scenarioId();
    if (op === "fill") {
      const blank = fields.filter((x) => x.input.value === "");
      show(`AI 補齊空白：${title}`, "");
      if (!blank.length) return ($("#assist-note").textContent = "這個表單沒有可以補的空白欄位（ID、運算式不交給 AI；角色表請在人物的「詳細」裡使用）。");
      if (!sid) return ($("#assist-note").textContent = "這個世界還沒有劇本：先新增一個劇本才能使用 AI。");
      const spec = blank.map((x) => {
        const f = { key: x.key, label: x.label, type: x.kind };
        if (x.kind === "choice") f.options = [...x.input.options].filter((o) => o.value !== "").map((o) => [o.value, o.textContent]);
        if (x.kind === "int") Object.assign(f, rangeFor(x.key), x.input.placeholder ? { hint: `預設 ${x.input.placeholder}` } : {});
        return f;
      }).filter((f) => f.type !== "choice" || f.options.length);
      $("#assist-note").textContent = `AI 正在補 ${spec.length} 個欄位…（要等模型就緒）`;
      try {
        const r = await api("/api/assist", { op: "fill", scenario: sid, kind: title, fields: spec, context: contextOf(fields) });
        const items = blank.filter((x) => r.values[x.key] !== undefined).map((x) => ({ input: x.input, label: x.label, after: String(r.values[x.key]) }));
        list(items);
        $("#assist-note").textContent = items.length ? "勾選要套用的欄位（可以先在框裡修改）。" + (r.notes?.length ? `（${r.notes.join("；")}）` : "")
          : "AI 沒有補上任何欄位，再試一次。";
      } catch (e) {
        $("#assist-note").textContent = e.message;
      }
    } else {
      const texts = fields.filter((x) => (x.kind === "text" || x.kind === "long") && x.input.value.trim().length >= 2);
      show(`AI 潤飾：${title}`, "");
      if (!texts.length) return ($("#assist-note").textContent = "這個表單沒有可以潤飾的文字。");
      if (!sid) return ($("#assist-note").textContent = "這個世界還沒有劇本：先新增一個劇本才能使用 AI。");
      $("#assist-note").textContent = `AI 正在檢查 ${texts.length} 段文字…（要等模型就緒）`;
      try {
        const body = Object.fromEntries(texts.map((x) => [x.key, { label: x.label, text: x.input.value }]));
        const r = await api("/api/assist", { op: "polish", scenario: sid, kind: title, texts: body });
        const by = Object.fromEntries(texts.map((x) => [x.key, x]));
        list(r.fixes.filter((f) => by[f.key]).map((f) => ({ input: by[f.key].input, label: f.label, before: f.before, after: f.after, reason: f.reason })));
        $("#assist-note").textContent = rows.length ? "上面淡色是原文，框裡是建議的寫法；勾選要套用的。" : "沒有需要修改的地方。";
      } catch (e) {
        $("#assist-note").textContent = e.message;
      }
    }
  }

  function apply() {
    for (const r of rows) {
      if (!r.check.checked || r.after.value === r.input.value) continue;
      r.input.value = r.after.value;
      r.input.dispatchEvent(new Event("input", { bubbles: true }));
      r.input.dispatchEvent(new Event("change", { bubbles: true }));
    }
    $("#dlg-assist").close();
  }

  // 子視窗（人物的詳細資料）用的兩個按鈕
  function tools(getForm, getTitle) {
    return [["fill", "AI 補齊空白"], ["polish", "AI 潤飾"]].map(([op, label]) => {
      const b = el("button", "ai-tool", label);
      b.type = "button";
      b.dataset.op = op;
      b.onclick = () => run(op, getForm, getTitle);
      return b;
    });
  }

  // 名稱欄位旁的骰子：依世界風格給 5 個名稱，點一個寫進欄位
  function dice(getInput) {
    const b = el("button", "mini dice-btn", "🎲");
    b.type = "button";
    b.title = "請 AI 依世界風格想 5 個名稱";
    b.onclick = async () => {
      const input = getInput();
      const row = input?.closest(".field");
      if (!row) return;
      row.querySelector(".dice-list")?.remove();
      const box = el("div", "dice-list small", "AI 正在想名稱…");
      row.append(box);
      const sid = AIHelp.scenarioId();
      if (!sid) { box.textContent = "這個世界還沒有劇本：先新增一個劇本才能使用 AI。"; return; }
      const form = row.closest(".form");
      try {
        const r = await api("/api/assist", { op: "names", scenario: sid, kind: $("#doc-title").textContent || "", n: 5,
          context: form ? contextOf(fieldsOf(form)) : "" });
        box.replaceChildren(...r.names.map((n) => {
          const c = el("button", "chip", n);
          c.type = "button";
          c.onclick = () => { input.value = n; input.dispatchEvent(new Event("input", { bubbles: true })); box.remove(); };
          return c;
        }), Object.assign(el("button", "mini", "✕"), { type: "button", title: "關閉", onclick: () => box.remove() }));
      } catch (e) {
        box.textContent = e.message;
      }
    };
    return b;
  }

  // 目前編輯區的表單：清單是右邊那一筆的表單，其他是整份表單（角色表沒有，請在「詳細」裡用）
  const docForm = () => $("#doc-body .itemform > .form") || $("#doc-body > .form");

  // 沒有能用 JSON 的 AI 時按鈕停用並說明原因（無 AI、手動拋接、模型還沒載入）；最多 5 秒查一次
  let checked = 0, why = "";
  async function refresh() {
    if (Date.now() - checked > 5000) {
      checked = Date.now();
      try {
        const e = (await api("/api/current")).engine || {};
        why = e.state !== "ready" ? `AI 還沒就緒：${e.message || e.state}`
          : e.source === "manual" ? "手動拋接不能使用工坊的 AI 輔助（需要本機模型或連線 API）" : "";
      } catch (err) {
        why = err.message;
      }
    }
    root.classList.toggle("no-ai", !!why);
    for (const b of root.querySelectorAll(".ai-tool")) {
      b.disabled = !!why;
      b.title = why || b.dataset.title || (b.dataset.title = b.title);
    }
  }

  function bind() {
    $("#btn-ai-fill").onclick = () => run("fill", docForm, () => $("#doc-title").textContent);
    $("#btn-ai-polish").onclick = () => run("polish", docForm, () => $("#doc-title").textContent);
    $("#assist-apply").onclick = apply;
    $("#assist-close").onclick = () => $("#dlg-assist").close();
    $("#assist-all").onchange = () => { for (const r of rows) r.check.checked = $("#assist-all").checked; };
  }

  return { bind, tools, dice, fieldsOf, refresh };
})();
Forms.hooks.formTools = AITools.tools;
Forms.hooks.dice = AITools.dice;

// === 條件產生器：常用的條件用下拉組合，轉成運算式；看得懂的運算式可以切回下拉，看不懂的維持文字 ===

const CondHelp = (() => {
  const el = LB.el;
  const TYPES = [["rel", "關係達到分級"], ["flag", "旗標成立"], ["noflag", "旗標不成立"], ["item", "持有物品"],
    ["slot", "時段是"], ["rest", "今天是休息日"], ["norest", "今天不是休息日"], ["quest", "任務狀態"], ["stage", "任務進行到第幾階段"]];
  const QSTATUS = [["active", "進行中"], ["done", "已完成"], ["failed", "失敗"], ["pending", "還沒接下"]];
  let input = null;
  let rows = [];

  const ident = (s) => /^[\p{L}_][\p{L}\p{N}_]*$/u.test(s);
  const relDefs = () => (S.worldData?.sheet?.relation || []).filter((x) => x && (x.id || x.name));
  const relId = (x) => x.id || x.name;
  const tiersOf = (stat) => (relDefs().find((x) => relId(x) === stat)?.tiers || []).filter((t) => Array.isArray(t));
  const slotsOf = () => (S.worldData?.calendar?.time_slots || []).map((s) => (Array.isArray(s) ? s[0] : s));

  // 一條條件 → 運算式
  function toExpr(r) {
    switch (r.type) {
      case "rel": { const t = tiersOf(r.stat).find((x) => x[1] === r.tier); return `npcs.${r.npc}.${r.stat} >= ${t ? t[0] : 0}`; }
      case "flag": return `flags.${r.flag}`;
      case "noflag": return `not flags.${r.flag}`;
      case "item": return `inv.${r.item} >= ${r.count || 1}`;
      case "slot": return `time.slot_name == '${r.slot}'`;
      case "rest": return "time.rest";
      case "norest": return "not time.rest";
      case "quest": return `quests.${r.quest}.status == '${r.status}'`;
      case "stage": return `quests.${r.quest}.stage >= ${r.count || 0}`;
    }
    return "";
  }

  // 運算式 → 條件列（全部用同一個「且」或「或」連接、每一條都是上面的句型時才看得懂）；看不懂時回傳 null
  function parse(src) {
    const s = src.trim();
    if (!s) return { join: "and", rows: [] };
    const hasAnd = / and /.test(s), hasOr = / or /.test(s);
    if ((hasAnd && hasOr) || /[()]/.test(s)) return null;
    const join = hasOr ? "or" : "and";
    const out = [];
    for (const part of s.split(join === "or" ? / or / : / and /)) {
      const p = part.trim();
      let m;
      if ((m = p.match(/^npcs\.([\p{L}\p{N}_]+)\.([\p{L}\p{N}_]+) >= (-?\d+(?:\.\d+)?)$/u))) {
        const t = tiersOf(m[2]).find((x) => String(x[0]) === m[3]);
        if (!t) return null;
        out.push({ type: "rel", npc: m[1], stat: m[2], tier: t[1] });
      } else if ((m = p.match(/^not flags\.([\p{L}\p{N}_]+)$/u))) out.push({ type: "noflag", flag: m[1] });
      else if ((m = p.match(/^flags\.([\p{L}\p{N}_]+)$/u))) out.push({ type: "flag", flag: m[1] });
      else if ((m = p.match(/^inv\.([\p{L}\p{N}_]+) >= (\d+)$/u))) out.push({ type: "item", item: m[1], count: Number(m[2]) });
      else if (p === "time.rest") out.push({ type: "rest" });
      else if (p === "not time.rest") out.push({ type: "norest" });
      else if ((m = p.match(/^time\.slot_name == '([^']+)'$/u))) out.push({ type: "slot", slot: m[1] });
      else if ((m = p.match(/^quests\.([\p{L}\p{N}_]+)\.status == '(\w+)'$/u))) out.push({ type: "quest", quest: m[1], status: m[2] });
      else if ((m = p.match(/^quests\.([\p{L}\p{N}_]+)\.stage >= (\d+)$/u))) out.push({ type: "stage", quest: m[1], count: Number(m[2]) });
      else return null;
    }
    return { join, rows: out };
  }

  function select(opts, value, onChange, empty) {
    const s = el("select");
    for (const [v, t] of [...(empty ? [["", empty]] : []), ...opts]) {
      const o = el("option", null, t);
      o.value = v;
      o.selected = String(v) === String(value ?? "");
      s.append(o);
    }
    if (value && !opts.some(([v]) => String(v) === String(value))) {
      const o = el("option", null, `${value}（不存在）`);
      o.value = value;
      o.selected = true;
      s.append(o);
    }
    s.onchange = () => { onChange(s.value); draw(); };
    return s;
  }

  function textBox(value, onInput, placeholder) {
    const i = el("input");
    i.value = value ?? "";
    i.placeholder = placeholder;
    i.oninput = () => { onInput(i.value.trim()); preview(); };
    return i;
  }

  function numBox(value, onInput) {
    const i = el("input");
    i.type = "number";
    i.min = 0;
    i.value = value ?? "";
    i.style.width = "70px";
    i.oninput = () => { onInput(Number(i.value) || 0); preview(); };
    return i;
  }

  function rowNode(r, i) {
    const line = el("div", "cond-row");
    line.append(select(TYPES, r.type, (v) => { rows[i] = { type: v }; }));
    const chars = S.condCtx?.characters || [];
    const items = S.items || [];
    const quests = S.quests || [];
    if (r.type === "rel") {
      const stats = relDefs().map((x) => [relId(x), x.name || relId(x)]);
      if (!r.stat && stats.length) r.stat = stats[0][0];
      line.append(select(chars, r.npc, (v) => { r.npc = v; }, "（人物）"), el("span", null, "對主角的"),
        select(stats, r.stat, (v) => { r.stat = v; r.tier = ""; }),
        el("span", null, "達到"), select(tiersOf(r.stat).map((t) => [t[1], `${t[1]}（${t[0]}）`]), r.tier, (v) => { r.tier = v; }, "（分級）"));
    } else if (r.type === "flag" || r.type === "noflag") {
      line.append(textBox(r.flag, (v) => { r.flag = v; }, "旗標名稱，例如 巨龍已討伐"));
    } else if (r.type === "item") {
      line.append(select(items, r.item, (v) => { r.item = v; }, "（物品）"), el("span", null, "至少"), numBox(r.count ?? 1, (v) => { r.count = v; }), el("span", null, "個"));
    } else if (r.type === "slot") {
      line.append(select(slotsOf().map((x) => [x, x]), r.slot, (v) => { r.slot = v; }, "（時段）"));
    } else if (r.type === "quest") {
      line.append(select(quests, r.quest, (v) => { r.quest = v; }, "（任務）"), el("span", null, "是"),
        select(QSTATUS, r.status || "active", (v) => { r.status = v; }));
      r.status = r.status || "active";
    } else if (r.type === "stage") {
      line.append(select(quests, r.quest, (v) => { r.quest = v; }, "（任務）"), el("span", null, "進行到第"),
        numBox(r.count ?? 1, (v) => { r.count = v; }), el("span", null, "階段以後（從 0 起算）"));
    }
    const del = el("button", "mini del", "✕");
    del.type = "button";
    del.onclick = () => { rows.splice(i, 1); draw(); };
    line.append(del);
    return line;
  }

  function complete(r) {
    return { rel: r.npc && r.stat && r.tier, flag: r.flag && ident(r.flag), noflag: r.flag && ident(r.flag), item: r.item,
      slot: r.slot, rest: true, norest: true, quest: r.quest && r.status, stage: r.quest }[r.type];
  }

  function result() {
    const join = $("#cond-join").value === "or" ? " or " : " and ";
    return rows.filter(complete).map(toExpr).join(join);
  }

  function preview() {
    const bad = rows.filter((r) => !complete(r)).length;
    $("#cond-preview").textContent = (result() || "（還沒有條件）") + (bad ? `　（${bad} 條沒填完，不會加進去）` : "");
  }

  function draw() {
    $("#cond-rows").replaceChildren(...rows.map(rowNode));
    preview();
  }

  function button(getInput) {
    const b = el("button", "mini cond-btn", "條件…");
    b.type = "button";
    b.title = "用下拉選單組合常用的條件（好感分級、旗標、物品、時段、休息日、任務），自動轉成運算式";
    b.onclick = () => open(getInput());
    return b;
  }

  function open(inp) {
    if (!inp) return;
    input = inp;
    const p = parse(inp.value);
    $("#cond-unknown").hidden = !!p;
    $("#cond-editor").hidden = !p;
    $("#cond-ok").disabled = !p;
    if (p) {
      rows = p.rows;
      $("#cond-join").value = p.join;
      if (!rows.length) rows.push({ type: "rel" });
      draw();
    }
    $("#dlg-cond").showModal();
  }

  function bind() {
    $("#cond-add").onclick = () => { rows.push({ type: "flag" }); draw(); };
    $("#cond-join").onchange = preview;
    $("#cond-ok").onclick = () => {
      input.value = result();
      input.dispatchEvent(new Event("input", { bubbles: true }));
      $("#dlg-cond").close();
    };
    $("#cond-close").onclick = () => $("#dlg-cond").close();
  }

  return { button, bind, parse, toExpr };
})();
Forms.hooks.cond = CondHelp.button;

// === 檔案樹 ===

async function loadWorlds(selectWorld) {
  S.worlds = await api("/api/workshop/worlds");
  if (!S.styles) {   // 說書人的預設風格 [[鍵, 名稱]]，全文 {鍵: {text, rules}} 給預覽（0.14.1）
    const r = await api("/api/workshop/styles");
    S.styles = r.styles;
    S.styleTexts = r.texts || {};
  }
  const want = selectWorld || S.world;
  if (want !== S.world) {
    S.world = want;
    S.worldData = want ? (await api(`/api/workshop/file?world=${enc(want)}&path=world.json`)).data : null;
  }
  renderTree();
}

// 樹狀節點的識別：同一個檔案可能有兩個節點（劇本設定、結局都在 scenario.json），因此用「路徑#種類」
const docKey = (d) => `${d.path}#${d.part || d.list || d.kind}`;
// 撤銷／重做以檔案為單位：同一個檔案的不同分頁（世界設定、規則…；劇本設定、結局）共用一份紀錄
const histKey = (d) => `${d.world}/${d.path}`;

// 上方分頁。single：整頁就是一個檔案（世界設定的四頁是 world.json 的不同段落）；其他分頁左邊有清單
// 分頁分成四組（0.13.0）：世界、內容、玩法、劇本；組與組之間只用分隔線（0.13.1 拿掉組名）
const TAB_GROUPS = [["world", "世界"], ["content", "內容"], ["play", "玩法"], ["scenario", "劇本"]];
const TABS = [
  { id: "world", group: "world", label: "世界設定", single: { path: "world.json", kind: "world", part: "world" } },
  { id: "rules", group: "world", label: "規則", single: { path: "world.json", kind: "world", part: "rules" } },
  { id: "calendar", group: "world", label: "季節", single: { path: "world.json", kind: "world", part: "calendar" } },
  { id: "factions", group: "world", label: "陣營", single: { path: "world.json", kind: "world", part: "factions" } },
  { id: "characters", group: "content", label: "角色" },
  { id: "locations", group: "content", label: "地點" },
  { id: "items", group: "content", label: "物品", single: { path: "items.json", kind: "list", list: "items" } },
  { id: "moves", group: "content", label: "招式", single: { path: "moves.json", kind: "list", list: "moves" } },
  { id: "enemies", group: "content", label: "敵人", single: { path: "enemies.json", kind: "list", list: "enemies" } },
  { id: "actions", group: "play", label: "行動", single: { path: "actions.json", kind: "list", list: "actions" } },
  { id: "events", group: "play", label: "事件", single: { path: "events.json", kind: "list", list: "events" } },
  { id: "keywords", group: "play", label: "關鍵字", single: { path: "keywords.json", kind: "list", list: "keywords" } },
  { id: "quests", group: "play", label: "任務", title: "所有劇本共用的任務；只屬於某個劇本的任務在「劇本」分頁的「劇本任務」",
    single: { path: "quests.json", kind: "list", list: "quests" } },
  { id: "scenarios", group: "scenario", label: "劇本" },
];
// world.json 的哪些段落（表單的 section）在哪個分頁；驗證錯誤也依欄位路徑標到分頁上
const WORLD_PART_OF = (fp) => /^calendar\b/.test(fp) ? "calendar" : /^factions\b/.test(fp) ? "factions"
  : /^(dice|sheet|fields|modes|combat|ai)\b/.test(fp) ? "rules" : "world";

// 檔案（與驗證錯誤的欄位路徑）屬於哪個分頁
function tabOf(file, fp = "") {
  if (file === "world.json") return WORLD_PART_OF(fp);
  if (file.startsWith("scn_")) return "scenarios";
  if (file.startsWith("chr_")) return "characters";
  if (file.startsWith("loc_")) return "locations";
  return file.replace(/\.json$/, "");
}

function renderTabs() {
  const bad = invalidTabs();
  $("#tabs").replaceChildren(...TAB_GROUPS.map(([gid]) => {
    const box = el("span", "tab-group");
    box.dataset.group = gid;
    for (const t of TABS.filter((x) => x.group === gid)) {
      const b = el("button", "tab" + (t.id === S.tab ? " active" : "") + (bad.has(t.id) ? " invalid" : ""), t.label);
      b.type = "button";
      b.dataset.tab = t.id;
      if (t.title) b.title = t.title;
      b.onclick = () => showTab(t.id);
      box.append(b);
    }
    return box;
  }));
}

// 切換分頁：單一檔案的分頁直接打開；有清單的分頁打開清單的第一項（或維持目前打開的那一項）
async function showTab(id) {
  const t = TABS.find((x) => x.id === id) || TABS[0];
  S.tab = t.id;
  $("#side").hidden = !!t.single && t.single.kind !== "list";   // 清單檔（物品、行動…）的清單也在左側欄（0.14.1）
  renderTabs();
  renderTree();
  if (t.single) {
    if (!S.doc || docKey(S.doc) !== docKey(t.single)) await openDoc({ ...t.single, title: t.label, tab: t.id });
  } else if (!S.doc || S.doc.tab !== t.id) {
    const first = $("#tree .litem");
    if (first) first.click(); else { S.doc = null; render(); }
  }
}

function renderTree() {
  const w = curWorld();
  const box = $("#tree");
  $("#world-title").textContent = w ? w.name : "";
  if (!w) {
    box.replaceChildren(el("p", "small", "（沒有世界）"));
    return;
  }
  // 左邊清單只列目前分頁的項目（清單面板）。檔名由後端（tree）提供；新增時的檔名是「前綴＋ID」：chr_、loc_
  if (S.tab === "characters") box.replaceChildren(entityPanel(w, "character"));
  else if (S.tab === "locations") box.replaceChildren(entityPanel(w, "location"));
  else if (S.tab === "scenarios") box.replaceChildren(scenarioPanel(w));
  else if (S.listSide && S.doc?.tab === S.tab && S.doc.kind === "list") box.replaceChildren(S.listSide);   // 清單檔：renderList 畫的面板
  else box.replaceChildren();
  markActive();
  markInvalid();
}

// 角色、地點的清單面板：一筆是一個 chr_／loc_ 檔。刪除、改 ID 都會先預覽用到它的地方
function entityPanel(w, kind) {
  const isChar = kind === "character";
  const list = isChar ? w.characters : w.locations;
  const what = isChar ? "人物" : "地點";
  const P = listShell("tree-panel");
  const cur = () => list.find((e) => S.doc && e.path === S.doc.path);
  const need = (fn) => () => { const e = cur(); if (e) fn(e); else LB.alert(`先在清單選一個${what}`); };
  P.mk("＋ 新增", `新增${what}（之後改名不會改 ID）`, () => createEntity(kind, {}), "add").dataset.add = isChar ? "chr_" : "loc_";
  if (isChar) P.mk("＋ 配角", "新增配角（不能當主角；不在場時不告訴說書人）", () => createEntity(kind, {}, true), "add-minor");
  P.mk("複製", `複製選取的${what}`, need((e) => copyEntity(kind, e)), "copy");
  // 上下移（0.15.0 地點也可以）：連接圖固定在最上面，不參與排序
  P.mk("↑", isChar ? "上移（開新局與遊戲中照這個順序）" : "上移（遊戲中的地點清單照這個順序）", need((e) => moveEntity(w, kind, e, -1)), "up");
  P.mk("↓", "下移", need((e) => moveEntity(w, kind, e, 1)), "down");
  P.mk("刪除", `刪除選取的${what}（刪除前選擇怎麼處理用到它的地方）`, need(() => remove()), "del");
  P.mk("改 ID…", "改 ID，並一起改用到它的地方（敘述文字不會改）", need(() => renameId()), "rename");
  if (isChar) {
    P.mk("從人物卡匯入…", "把 data\\cards 裡的人物卡（遊戲中「匯出人物卡」存的）另存成這個世界的人物", importCard, "card").id = "btn-from-card";
    P.mk("AI 生成人物…", "寫一句想法，請 AI 寫一張完整的人物卡（數值照這個世界已有人物的範圍，先預覽再新增）", aiCharacter, "ai-card", "ai-btn");
    P.mk("匯出人物卡", "把選取的人物存成 data\\cards 的人物卡（其他世界可以「從人物卡匯入」，遊戲可以當自創主角）", need(exportCharacterCard), "export-card");
  } else {
    P.mk("AI 生成一組地點…", "寫一句概念，請 AI 產生 2～6 個彼此相連的地點（先預覽，確定後才建檔）", aiLocations, "ai", "ai-btn");
  }
  const rows = [];
  if (!isChar) {   // 地點：清單最上面是連接圖
    const m = litem("🗺 連接圖", "全部地點與出口", false);
    m.dataset.path = "workshop_layout.json";
    m.dataset.key = docKey({ path: "workshop_layout.json", kind: "map" });
    m.dataset.fixed = "1";
    m.onclick = () => openDoc({ path: "workshop_layout.json", kind: "map", title: "連接圖", tab: S.tab });
    rows.push(m);
  }
  for (const e of list) {
    const b = litem(e.name, [isChar && e.minor && "配角", e.brief].filter(Boolean).join("・"), false);
    b.dataset.path = e.path;
    b.dataset.key = docKey({ path: e.path, kind });
    b.dataset.q = `${e.name} ${e.brief || ""} ${e.id}`.toLowerCase();
    b.onclick = () => openDoc({ path: e.path, kind, title: e.name, tab: S.tab });
    rows.push(b);
  }
  P.ul.replaceChildren(...rows);
  if (!list.length) P.ul.append(el("p", "small", `（還沒有${what}，按「＋ 新增」）`));
  const filter = (v) => {
    const q = (v || "").trim().toLowerCase();
    let shown = 0;
    for (const b of P.ul.querySelectorAll(".litem[data-q]")) { b.hidden = !!q && !b.dataset.q.includes(q); shown += !b.hidden; }
    P.count.textContent = q ? `顯示 ${shown}／${list.length} 個` : `共 ${list.length} 個${what}` + (isChar ? "（劇本專屬人物在「劇本」分頁）" : "");
  };
  P.search(S.q?.[kind], (v) => { (S.q ||= {})[kind] = v; filter(v); }, "搜尋名稱或簡介…");
  filter(S.q?.[kind]);
  return P.side;
}

// 複製人物或地點：問新名稱（ID 從名稱產生），複製所有欄位
async function copyEntity(kind, e) {
  await saver.flush();
  const name = ((await LB.prompt(`複製「${e.name}」，新的名稱：`, `${e.name}2`, { title: "複製" })) || "").trim();
  if (!name) return;
  if (!makeId(name)) return LB.alert(`「${name}」裡沒有可以當 ID 的文字（只能用中英文、數字）`);
  try {
    const src = await api(`/api/workshop/file?world=${enc(S.world)}&path=${enc(e.path)}`);
    const r = await api("/api/workshop/create", { world: S.world, kind, name, scenario: null });
    const data = { ...(src.data && typeof src.data === "object" ? src.data : {}), name };
    delete data.id;
    const r2 = await api("/api/workshop/file", { world: S.world, path: r.path, data });
    await loadWorlds();
    showValidation(r2.validation || r.validation);
    await openDoc({ path: r.path, kind, title: name, tab: S.tab });
  } catch (err) {
    LB.alert(err.message);
  }
}

// 人物、地點的順序存在 world.json 的 order.characters／order.locations。
// 連按時依序執行，每次都讀最新的清單（不然後一次會拿還沒更新的順序來換，前一次的移動就不見了）
let moving = Promise.resolve();
function moveEntity(w, kind, e, dir) {
  moving = moving.then(() => moveEntityNow(kind, e, dir));
  return moving;
}

async function moveEntityNow(kind, e, dir) {
  const key = kind === "character" ? "characters" : "locations";
  const w = curWorld();
  if (!w) return;
  const ids = w[key].map((x) => x.id);
  const i = ids.indexOf(e.id), j = i + dir;
  if (i < 0 || j < 0 || j >= ids.length) return;
  [ids[i], ids[j]] = [ids[j], ids[i]];
  await saver.flush();
  try {
    const r = await api("/api/workshop/order", { world: S.world, kind: key, ids });
    await loadWorlds();
    showValidation(r.validation);
  } catch (err) {
    LB.alert(err.message);
  }
}

// 「AI 生成一組地點」：概念 → /api/generate（locations）→ 預覽 → 建檔（出口在這一組之間是雙向的）
async function aiLocations() {
  const sid = AIHelp.scenarioId();
  if (!sid) return LB.alert("這個世界還沒有劇本：先新增一個劇本才能使用 AI");
  const idea = ((await LB.prompt("一句概念（例如：被沙暴掩埋的古城，地面上是市集，地底是墓穴）：", "", { title: "AI 生成一組地點" })) || "").trim();
  if (!idea) return;
  await saver.flush();
  flash("AI 正在產生地點…");
  let r;
  try {
    r = await api("/api/generate", { kind: "locations", scenario: sid, idea });
  } catch (e) {
    return LB.alert(e.message);
  }
  const list = r.fields.locations || [];
  if (!list.length) return LB.alert("AI 的回應裡沒有地點，再試一次或換個說法");
  const text = list.map((l) => `・${l.name}${l.indoor ? "（室內）" : ""}：${l.desc}\n　出口：${(l.exits || []).join("、") || "（無）"}`).join("\n");
  if (!(await LB.confirm(`AI 草稿：\n\n${text}\n\n建立這些地點嗎？（之後可以個別修改或刪除）`, { title: "AI 生成一組地點", ok: "建立" }))) return;
  try {
    const res = await api("/api/workshop/create_locations", { world: S.world, locations: list });
    await loadWorlds();
    showValidation(res.validation);
    flash(`已建立 ${res.paths.length} 個地點`);
  } catch (e) {
    LB.alert(e.message);
  }
}

// 「AI 生成人物」（0.14.0）：一句話 → /api/generate（card）→ 預覽 → 新增人物並寫入整張人物卡
async function aiCharacter() {
  const sid = AIHelp.scenarioId();
  if (!sid) return LB.alert("這個世界還沒有劇本：先新增一個劇本才能使用 AI");
  await saver.flush();
  const dlg = $("#dlg-ai-card"), note = $("#aic-note"), view = $("#aic-preview"), ok = $("#aic-ok");
  let fields = null;
  const made = [];   // 這次打開對話框以來生成過的名字：再生成時請 AI 避開（0.14.1）
  note.textContent = "";
  view.hidden = true;
  ok.disabled = true;
  $("#aic-close").onclick = () => dlg.close();
  $("#aic-go").onclick = async () => {
    note.textContent = "AI 正在寫人物卡…（要等模型就緒）";
    ok.disabled = true;
    try {
      const r = await api("/api/generate", { kind: "card", scenario: sid, idea: $("#aic-idea").value.trim(), avoid: made });
      fields = r.fields;
      if (fields.name) made.push(fields.name);
      view.replaceChildren(...cardPreview(fields));
      view.hidden = false;
      ok.disabled = false;
      note.textContent = r.notes?.length ? `已略過不合格式的部分：${r.notes.join("；")}` : "新增後可以在人物表單裡修改。";
    } catch (e) {
      note.textContent = e.message;
    }
  };
  ok.onclick = async () => {
    if (!fields) return;
    try {
      const r = await api("/api/workshop/create", { world: S.world, kind: "character", name: fields.name, scenario: null });
      const r2 = await api("/api/workshop/file", { world: S.world, path: r.path, data: fields });
      dlg.close();
      await loadWorlds();
      showValidation(r2.validation || r.validation);
      await openDoc({ path: r.path, kind: "character", title: fields.name, tab: S.tab });
    } catch (e) {
      note.textContent = e.message;
    }
  };
  dlg.showModal();
  $("#aic-idea").focus();
}

// 人物卡草稿的唯讀預覽（AI 生成人物、AI 生成世界共用）
function cardPreview(f) {
  const line = (k, v) => { const p = el("div", "small"); p.append(el("b", null, `${k}：`), String(v)); return p; };
  const out = [el("div", "aiw-title", [f.name, f.gender, f.age && `${f.age} 歲`].filter(Boolean).join("・"))];
  if (f.brief) out.push(line("簡介", f.brief));
  for (const [k, v] of Object.entries(f.desc || {})) out.push(line(k, v));
  const ag = f.agenda || {};
  for (const [k, label] of [["want", "想要"], ["hide", "隱瞞"], ["next", "接下來"]]) if (ag[k]) out.push(line(label, ag[k]));
  if (f.factions?.length) out.push(line("陣營", f.factions.join("、")));
  const stats = { ...(f.attrs || {}), ...(f.skills || {}) };
  if (Object.keys(stats).length) out.push(line("數值", Object.entries(stats).map(([k, v]) => `${k} ${v}`).join("、")));
  return out;
}

// 匯出人物卡（0.14.0）：工坊的人物 → data\cards（遊戲的自創主角、其他世界的「從人物卡匯入」都讀得到）
async function exportCharacterCard(e) {
  await saver.flush();
  try {
    const r = await api("/api/workshop/export_card", { world: S.world, path: e.path });
    flash(`已匯出人物卡：${r.path}`);
  } catch (err) {
    LB.alert(err.message);
  }
}

// 「AI 生成世界」（0.14.0）：一句話 → /api/ai_world（草稿）→ 修改、勾選 → /api/workshop/ai_world 建立
function aiWorld() {
  const dlg = $("#dlg-ai-world"), note = $("#aiw-note"), box = $("#aiw-draft"), ok = $("#aiw-ok");
  let draft = null, read = null;
  note.textContent = "規則與人物卡欄位沿用最接近的範本；要等模型就緒，約需一兩分鐘。";
  box.hidden = true;
  ok.disabled = true;
  $("#aiw-close").onclick = () => dlg.close();
  $("#aiw-go").onclick = async () => {
    const idea = $("#aiw-idea").value.trim();
    if (!idea) return ($("#aiw-idea").focus(), (note.textContent = "請先寫一句話描述想要的世界"));
    note.textContent = "AI 正在設計世界（兩個步驟：世界觀與地點 → 人物）…";
    ok.disabled = true;
    $("#aiw-go").disabled = true;
    try {
      draft = await api("/api/ai_world", { idea });
      read = fillWorldDraft(box, draft);
      box.hidden = false;
      ok.disabled = false;
      note.textContent = draft.notes?.length ? `已略過不合格式的部分：${draft.notes.join("；")}` : "可以修改文字、取消勾選不要的地點或人物，再按「建立世界」。";
    } catch (e) {
      note.textContent = e.message;
    } finally {
      $("#aiw-go").disabled = false;
    }
  };
  ok.onclick = async () => {
    const d = read?.();
    if (!d) return;
    if (!d.locations.length || !d.characters.length) return (note.textContent = "至少要留一個地點和一位人物");
    try {
      const r = await api("/api/workshop/ai_world", { draft: d });
      dlg.close();
      await editWorld(r.world);
    } catch (e) {
      note.textContent = e.message;
    }
  };
  dlg.showModal();
  $("#aiw-idea").focus();
}

// 世界草稿的編輯畫面；回傳讀取目前內容的函式
function fillWorldDraft(box, d) {
  const field = (label, value, area = 0) => {
    const w = el("label", "aiw-field");
    const input = el(area ? "textarea" : "input");
    if (area) input.rows = area;
    input.value = value || "";
    w.append(el("span", "small", label), input);
    return [w, input];
  };
  const [fn, name] = field("世界名稱", d.name);
  const [fd, desc] = field("一句話介紹", d.description);
  const [fs, setting] = field("世界觀", d.setting, 6);
  const [fy, style] = field("文風", d.style);
  const [fo, opening] = field("序章開場白", d.opening, 4);
  const pick = (title, list, render) => {
    const sec = el("div", "aiw-sec");
    sec.append(el("div", "aiw-title", title));
    const rows = list.map((x, i) => {
      const row = el("label", "aiw-row");
      const check = el("input");
      check.type = "checkbox";
      check.checked = true;
      row.append(check, ...render(x, i));
      sec.append(row);
      return { x, check };
    });
    return [sec, rows];
  };
  const [ls, locs] = pick("地點（第一個是開場的地方）", d.locations || [], (l) => {
    const v = el("div");
    v.append(el("b", null, l.name + (l.indoor ? "（室內）" : "")), el("span", "small", `　${l.desc}　→ ${(l.exits || []).join("、") || "（無出口）"}`));
    return [v];
  });
  const [cs, chars] = pick("人物（第一位勾選的是主角）", d.characters || [], (c) => { const v = el("div", "aiw-card"); v.append(...cardPreview(c)); return [v]; });
  box.replaceChildren(el("p", "small", `範本：${d.template_name}（規則、曆法、人物卡欄位）`), fn, fd, fs, fy, fo, ls, cs);
  return () => ({ ...d, name: name.value.trim(), description: desc.value.trim(), setting: setting.value.trim(),
    style: style.value.trim(), opening: opening.value.trim(),
    locations: locs.filter((r) => r.check.checked).map((r) => r.x), characters: chars.filter((r) => r.check.checked).map((r) => r.x) });
}

// === 劇本分頁：左邊是劇本清單，編輯區上方是子分頁 ===
const SCN_SUBS = [["basic", "基本與開場白"], ["skeleton", "劇情骨架"], ["cast", "出場與主角"], ["start", "開局"], ["endings", "結局"],
  ["relations", "人際關係"], ["local", "劇本專屬行動"], ["events", "劇本專屬事件"], ["quests", "劇本任務"], ["continue", "章節接續"]];

// 子分頁對應的檔案（劇本專屬預設打開劇本行動，其他專屬檔案在第二排選）
function scnDoc(s, sub) {
  const f = s.files;
  const spec = { endings: { path: s.path, kind: "list", list: "endings" },
    relations: { path: f.relations, kind: "list", list: "relations" },
    events: { path: f.events, kind: "list", list: "events" },
    quests: { path: f.quests, kind: "list", list: "quests", title: "劇本任務" },
    local: { path: f.actions, kind: "list", list: "actions", title: "劇本行動" } }[sub]
    || { path: s.path, kind: "scenario", part: sub };
  return { title: Object.fromEntries(SCN_SUBS)[sub], ...spec, scenario: s.id, tab: "scenarios", sub };
}

function openScenario(sid, sub) {
  const s = curWorld().scenarios.find((x) => x.id === sid);
  if (!s) return;
  S.scnSub = sub || S.scnSub || "basic";
  return openDoc(scnDoc(s, S.scnSub));
}

// 劇本的清單面板：一筆是一個劇本（劇本檔＋它的專屬檔案），右邊用子分頁編輯
function scenarioPanel(w) {
  const P = listShell("tree-panel");
  const cur = () => w.scenarios.find((s) => s.id === S.doc?.scenario);
  const need = (fn) => () => { const s = cur(); if (s) fn(s); else LB.alert("先在清單選一個劇本"); };
  P.mk("＋ 新增", "新增劇本（可以從空白範本開始，或複製現有的劇本）", () => newScenario(), "add").dataset.add = "scenario";
  P.mk("複製", "複製選取的劇本（含專屬檔案）", need((s) => newScenario(s.id)), "copy");
  P.mk("↑", "上移（開新局的劇本清單照這個順序）", need((s) => moveScenario(w, s, -1)), "up");
  P.mk("↓", "下移", need((s) => moveScenario(w, s, 1)), "down");
  P.mk("刪除", "刪除選取的劇本與它的專屬檔案", need((s) => deleteScenario(s)), "del");
  P.ul.replaceChildren(...w.scenarios.map((s) => {
    const n = s.characters.length + s.locations.length;
    const b = litem(s.name, n ? `專屬人物 ${s.characters.length}、地點 ${s.locations.length}` : "", false);
    b.dataset.path = s.path;
    b.dataset.scen = s.id;
    b.dataset.key = docKey(scnDoc(s, "basic"));
    b.dataset.q = `${s.name} ${s.id}`.toLowerCase();
    b.onclick = () => openScenario(s.id);
    return b;
  }));
  if (!w.scenarios.length) P.ul.append(el("p", "small", "（還沒有劇本，按「＋ 新增」）"));
  const filter = (v) => {
    const q = (v || "").trim().toLowerCase();
    let shown = 0;
    for (const b of P.ul.querySelectorAll(".litem")) { b.hidden = !!q && !b.dataset.q.includes(q); shown += !b.hidden; }
    P.count.textContent = q ? `顯示 ${shown}／${w.scenarios.length} 個` : `共 ${w.scenarios.length} 個劇本`;
  };
  P.search(S.q?.scenario, (v) => { (S.q ||= {}).scenario = v; filter(v); }, "搜尋劇本…");
  filter(S.q?.scenario);
  return P.side;
}

async function moveScenario(w, s, dir) {
  const ids = w.scenarios.map((x) => x.id);
  const i = ids.indexOf(s.id), j = i + dir;
  if (i < 0 || j < 0 || j >= ids.length) return;
  [ids[i], ids[j]] = [ids[j], ids[i]];
  await saver.flush();
  try {
    const r = await api("/api/workshop/order", { world: S.world, kind: "scenarios", ids });
    await loadWorlds();
    showValidation(r.validation);
  } catch (e) {
    LB.alert(e.message);
  }
}

// 驗證錯誤屬於劇本的哪個子分頁
function scnSubOf(e, sid) {
  if (e.file === `scn_${sid}.json`) {
    const top = (e.path || "").split(".")[0];
    return { endings: "endings", cast: "cast", playable: "cast", start: "start", continues: "continue", inherit: "continue" }[top] || "basic";
  }
  if (!e.file?.startsWith(`scn_${sid}__`)) return null;
  return { [`scn_${sid}__relations.json`]: "relations", [`scn_${sid}__events.json`]: "events",
    [`scn_${sid}__quests.json`]: "quests" }[e.file] || "local";
}

function renderSubtabs(d) {
  const nav = $("#subtabs");
  const s = d.tab === "scenarios" && d.scenario ? curWorld().scenarios.find((x) => x.id === d.scenario) : null;
  nav.hidden = !s;
  if (!s) return nav.replaceChildren();
  const bad = new Set((S.validation?.errors || []).map((e) => scnSubOf(e, s.id)).filter(Boolean));
  const row = el("div", "subrow");
  for (const [id, label] of SCN_SUBS) {
    const b = el("button", "subtab" + (id === d.sub ? " active" : "") + (bad.has(id) ? " invalid" : ""), label);
    b.type = "button";
    b.dataset.sub = id;
    b.onclick = () => openScenario(s.id, id);
    row.append(b);
  }
  nav.replaceChildren(row);
  if (d.sub !== "local") return;
  // 劇本專屬：第二排選要改的檔案（同 ID 取代世界的）
  const row2 = el("div", "subrow2");
  const chip = (label, spec) => {
    const b = el("button", "chip" + (docKey(spec) === docKey(d) ? " active" : ""), label);
    b.type = "button";
    b.dataset.key = docKey(spec);
    b.onclick = () => openDoc({ ...spec, scenario: s.id, tab: "scenarios", sub: "local" });
    row2.append(b);
  };
  row2.append(el("span", "small", "同 ID 時取代世界的："));
  chip("行動", { path: s.files.actions, kind: "list", list: "actions", title: "劇本行動" });
  chip("物品", { path: s.files.items, kind: "list", list: "items", title: "劇本物品" });
  chip("招式", { path: s.files.moves, kind: "list", list: "moves", title: "劇本招式" });
  chip("敵人", { path: s.files.enemies, kind: "list", list: "enemies", title: "劇本敵人" });
  chip("關鍵字", { path: s.files.keywords, kind: "list", list: "keywords", title: "劇本關鍵字" });
  for (const [kind, folder, what] of [["character", "characters", "人物"], ["location", "locations", "地點"]]) {
    row2.append(el("span", "sep", "｜"));
    for (const e of s[folder]) chip(e.name, { path: e.path, kind, title: e.name });
    const add = el("button", "mini add", `＋${what}`);
    add.type = "button";
    add.dataset.add = `scn_${s.id}__${kind === "character" ? "chr_" : "loc_"}`;
    add.onclick = () => createEntity(kind, { scenario: s.id, sub: "local" });
    row2.append(add);
  }
  nav.append(row2);
}

async function deleteScenario(s) {
  await saver.flush();
  if (!(await LB.confirm(`刪除劇本「${s.name}」與它的所有專屬檔案（結局、人際關係、劇本專屬事件、專屬人物與地點…）？\n\n進入編輯這個世界時已自動備份，需要時可以從備份找回。`, { ok: "刪除", danger: true }))) return;
  try {
    const r = await api("/api/workshop/delete_scenario", { world: S.world, id: s.id });
    for (const k of [...S.hist.keys()]) if (k.startsWith(`${S.world}/scn_${s.id}.`) || k.startsWith(`${S.world}/scn_${s.id}__`)) S.hist.delete(k);
    S.doc = null;
    await loadWorlds();
    showValidation(r.validation);
    await showTab("scenarios");
    if (r.continued_by.length) LB.alert(`這些劇本原本接在「${s.name}」之後，請到它們的「章節接續」修改：\n` + r.continued_by.join("\n"));
  } catch (e) {
    LB.alert(e.message);
  }
}

function markActive() {
  const key = S.doc ? docKey(S.doc) : null;
  for (const b of root.querySelectorAll("#tree .litem[data-key]")) {   // 清單檔的項目（data-i）由 renderList 自己標
    b.classList.toggle("active", b.dataset.key === key || (!!b.dataset.scen && b.dataset.scen === S.doc?.scenario));
  }
  markInvalid();
}

// 有驗證錯誤的分頁（分頁名稱旁標紅點）
function invalidTabs() {
  return new Set((S.validation ? S.validation.errors : []).filter((e) => e.file).map((e) => tabOf(e.file, e.field_path || e.path || "")));
}

// 有驗證錯誤的檔案在檔案樹標紅點（劇本檔的結局錯誤標在「結局」節點）
function markInvalid() {
  const bad = new Set();
  for (const e of S.validation ? S.validation.errors : []) {
    if (!e.file) continue;
    const list = e.path.startsWith("endings") ? "endings" : null;
    bad.add(list ? `${e.file}#${list}` : e.file);
  }
  const errs = S.validation ? S.validation.errors : [];
  for (const b of root.querySelectorAll("#tree .litem[data-key]")) {
    if (b.dataset.scen) {   // 劇本：劇本檔或任何專屬檔案有錯
      b.classList.toggle("invalid", errs.some((e) => scnSubOf(e, b.dataset.scen)));
      continue;
    }
    const list = b.dataset.key.endsWith("#endings");
    b.classList.toggle("invalid", bad.has(list ? b.dataset.key : b.dataset.path));
  }
  if (S.doc) renderSubtabs(S.doc);
  const tabs = invalidTabs();
  for (const b of root.querySelectorAll("#tabs .tab")) b.classList.toggle("invalid", tabs.has(b.dataset.tab));
}

// === 表單需要的參考資料 ===

function context(doc) {
  const w = curWorld();
  const scen = doc.scenario ? w.scenarios.find((s) => s.id === doc.scenario) : null;
  const pairs = (list) => list.map((e) => [e.id, e.name === e.id ? e.name : `${e.name}（${e.id}）`]);
  const merge = (a, b) => [...new Map([...pairs(a), ...pairs(b)]).entries()];
  // 劇本中的人物：有 cast 時只列出場的世界人物（加上專屬人物）；表單打開時還沒讀 cast，因此先列全部
  return {
    world: S.worldData || {},
    part: doc.part || "",
    locations: merge(w.locations, scen ? scen.locations : []),
    characters: merge(w.characters, scen ? scen.characters : []),
    worldCharacters: pairs(w.characters),
    scenarios: w.scenarios.map((s) => [s.id, s.name === s.id ? s.name : `${s.name}（${s.id}）`]),
    scenario: doc.scenario || "",
    items: S.items,
    moves: S.moves,
    // 環境物（布告欄用）：「名稱（地點）」
    objects: [...w.locations, ...(scen ? scen.locations : [])].flatMap((l) => (l.objects || []).map(([id, name]) => [id, `${name}（${l.name}）`])),
    self: entityId(doc.path),
  };
}

// 物品、招式的選項：世界的加上劇本專屬的（同 ID 時劇本的優先）
async function loadItems(doc, what = "items") {
  const scen = curWorld().scenarios.find((s) => s.id === doc.scenario);
  const map = new Map();
  for (const path of [`${what}.json`, ...(scen ? [scen.files[what]] : [])]) {
    const r = await api(`/api/workshop/file?world=${enc(S.world)}&path=${enc(path)}`);
    for (const it of r.exists && Array.isArray(r.data) ? r.data : []) {
      const id = it && typeof it === "object" ? it.id || makeId(it.name) : "";
      if (id) map.set(id, it.name && it.name !== id ? `${it.name}（${id}）` : id);
    }
  }
  return [...map.entries()];
}

// 角色或敵人表單的「＋新增招式」：問名稱，加進世界（或這個劇本）的招式清單，回傳 [id, 名稱]
async function newMove() {
  const name = ((await LB.prompt("新招式的名稱（傷害等細節之後到「招式」分頁設定）：", "", { title: "新增招式" })) || "").trim();
  if (!name) return null;
  const id = makeId(name);
  if (S.moves.some(([x]) => x === id)) { LB.alert(`已經有招式「${name}」`); return null; }
  const scen = curWorld().scenarios.find((s) => s.id === S.doc?.scenario);
  const path = scen && S.doc?.path?.startsWith("scn_") ? scen.files.moves : "moves.json";
  const r = await api(`/api/workshop/file?world=${enc(S.world)}&path=${enc(path)}`);
  const list = r.exists && Array.isArray(r.data) ? r.data : [];
  list.push({ name, damage: "roll('1d6')" });
  await api("/api/workshop/file", { world: S.world, path, data: list });
  S.moves.push([id, name]);
  return [id, name];
}

// === 開檔、自動存檔、撤銷／重做 ===

const metaOf = (w) => JSON.stringify([w?.name, w?.minor, w?.brief, w?.area]);   // 改了會影響左邊清單（名稱、配角、摘要）

// 連續開檔（例如切分頁時自動打開第一項，同時又點了別項）：只有最後一次生效，前面的讀完就放棄
let openSeq = 0;

async function openDoc(doc) {
  const seq = ++openSeq;
  await saver.flush();
  doc.world = S.world;
  const r = await api(`/api/workshop/file?world=${enc(S.world)}&path=${enc(doc.path)}`);
  if (doc.kind === "map") {   // 連接圖：位置檔可以還沒有；另外讀所有地點（畫圖用，不在 work 裡）
    const ls = curWorld().locations;
    const rs = ls.length ? await api(`/api/workshop/files?world=${enc(S.world)}&paths=${enc(ls.map((e) => e.path).join(","))}`) : [];
    doc.locs = rs.map((x, i) => ({ ...(x.data && typeof x.data === "object" ? x.data : {}), id: ls[i].id, name: ls[i].name, path: ls[i].path }));
    if (!r.exists) Object.assign(r, { exists: true, data: {} });
  }
  if (seq !== openSeq) return;
  const listDef = doc.kind === "list" ? Editors.lists[doc.list] : null;
  if (!r.exists && !(listDef && !listDef.listKey)) {
    LB.alert("檔案不存在：" + doc.path);
    await loadWorlds();
    return;
  }
  const data = r.exists ? r.data : [];   // 還沒有這個清單檔：從空清單開始，第一次修改時才建立
  doc.sel = 0;
  doc.entity = entityId(doc.path) !== null;
  if (doc.entity && typeof data === "object" && data) data.id = entityId(doc.path);
  const items = doc.kind === "map" ? [] : await loadItems(doc);
  const moves = doc.kind === "character" || (doc.kind === "list" && doc.list === "enemies") ? await loadItems(doc, "moves") : [];
  const quests = doc.kind === "map" ? [] : await loadItems(doc, "quests");
  if (seq !== openSeq) return;
  S.items = items;
  S.moves = moves;
  S.quests = quests;
  S.condCtx = context(doc);
  const text = JSON.stringify(data);
  doc.saved = text;
  doc.savedMeta = metaOf(data);
  doc.work = data;
  const h = S.hist.get(histKey(doc));
  if (!h || h.stack[h.pos] !== text) S.hist.set(histKey(doc), { stack: [text], pos: 0 });   // 工坊外改過檔案：重新記錄
  S.doc = doc;
  $("#doc-msg").textContent = "";
  render();
  markActive();
}

function renderTitle(d) {
  const scen = d.scenario ? curWorld().scenarios.find((s) => s.id === d.scenario) : null;
  $("#doc-title").textContent = (scen ? scen.name + "・" : "") + d.title;
}

function render() {
  const d = S.doc;
  $("#empty").hidden = !!d;
  $("#editor").hidden = !d;
  if (!d) return;
  renderTitle(d);
  renderSubtabs(d);
  $("#doc-path").textContent = `${S.world}/${d.path}` + (d.list === "endings" ? "（endings）" : "");
  // 角色、地點分頁的刪除與改 ID 在左邊的清單面板；劇本專屬人物與地點（子分頁的按鈕打開）用上方的按鈕
  const inPanel = ["characters", "locations"].includes(d.tab);
  $("#btn-delete").hidden = !d.entity || inPanel;
  $("#btn-rename").hidden = !d.entity || inPanel;
  // 連接圖只有位置：不提供 JSON 模式
  $("#btn-json").hidden = d.kind === "map";
  for (const id of ["#btn-ai-fill", "#btn-ai-polish"]) $(id).hidden = S.mode === "json" || d.kind === "map";
  AITools.refresh();
  if ($("#btn-json").hidden) S.mode = "form";
  $("#btn-json").classList.toggle("active", S.mode === "json");
  const body = $("#doc-body");
  if (S.mode === "json") {
    const ta = el("textarea", "mono json");
    ta.value = JSON.stringify(d.work, null, 2);
    ta.spellcheck = false;
    ta.oninput = () => {
      try {
        d.work = JSON.parse(ta.value);
        ta.classList.remove("bad");
        $("#doc-error").hidden = true;
        touched();
      } catch (e) {
        ta.classList.add("bad");
        showError("JSON 格式錯誤（修正前不會存檔）：" + e.message);
      }
    };
    S.form = { errors: () => (ta.classList.contains("bad") ? ["JSON 格式錯誤"] : []) };
    body.replaceChildren(ta);
    if (d.kind === "list" && !d.scenario) {   // 清單檔在左側欄的清單：JSON 模式編輯的是整份清單
      S.listSide = null;
      $("#tree").replaceChildren(el("p", "small json-note", "JSON 模式：右邊是整份清單。切回表單就會看到清單。"));
    }
  } else if (d.kind === "list") {
    renderList(d, body);
  } else if (d.kind === "map") {
    renderMap(d, body);
  } else {
    S.form = Forms.build(Editors[d.kind](context(d)), d.work, touched, d.kind);
    body.replaceChildren(S.form.node);
    presetPreview(S.form.node);
  }
  $("#doc-error").hidden = true;
  markFields();
  updateButtons();
}

// 說書人的預設風格（0.15.0）：選了預設風格，「說書人口氣」與「額外的寫作規則」直接顯示那個風格的文字與規則
// （原本自訂的內容接在後面；檔案仍只存 preset 鍵和自訂的部分，只是畫面上合在一起顯示）。創作者一修改這兩欄，
// 下拉選單就變成「（自訂）」：兩欄顯示的全文寫進 style／rules，並清掉 preset（不然同樣的內容會送兩次）
function presetPreview(form) {
  const row = form.querySelector('.field[data-fp="narration.preset"]');
  const sel = row?.querySelector("select");
  const style = form.querySelector('[name="narration.style"]');
  const rules = form.querySelector('[name="narration.rules"]');
  if (!sel || !style || !rules) return;
  const fire = (input) => { for (const t of ["input", "change"]) input.dispatchEvent(new Event(t, { bubbles: true })); };
  const stored = () => {
    const n = S.doc?.work?.narration || {};
    return { text: String(n.style || "").trim(), rules: (Array.isArray(n.rules) ? n.rules : []).map(String) };
  };
  // 照目前的下拉選單顯示兩欄（不觸發事件，所以不會寫進檔案）
  const show = () => {
    const t = (S.styleTexts || {})[sel.value];
    const own = stored();
    style.value = t ? [t.text, own.text].filter(Boolean).join("\n") : own.text;
    rules.value = (t ? [...t.rules, ...own.rules] : own.rules).join("\n");
  };
  let busy = false;
  sel.addEventListener("change", () => {
    if (busy) return;
    if (sel.value) return show();
    // 改回「（自訂）」：畫面上的全文就是自訂的內容
    busy = true;
    fire(style);
    fire(rules);
    busy = false;
  });
  const edited = () => {
    if (busy || !sel.value) return;
    busy = true;
    sel.value = "";
    fire(sel);
    fire(style);
    fire(rules);
    busy = false;
  };
  style.addEventListener("input", edited);
  rules.addEventListener("input", edited);
  show();
}

// 表單每次修改：約 1 秒後存檔（存檔時記成一步撤銷）
function touched() {
  const d = S.doc;
  if (!d) return;
  saver.later(histKey(d), (opts) => saveDoc(d, opts));
  updateButtons();
}

function commit(d) {
  const h = S.hist.get(histKey(d));
  if (!h) return;   // 撤銷紀錄已經重設（改 ID、刪除後重新讀取）：這份舊的不再記
  const text = JSON.stringify(d.work);
  if (text === h.stack[h.pos]) return;
  h.stack.splice(h.pos + 1);
  h.stack.push(text);
  if (h.stack.length > 200) h.stack.splice(1, 1);   // 最多記 200 步；開啟時的內容一律保留
  h.pos = h.stack.length - 1;
}

// 同一個檔案的存檔依序執行：上一次還沒回來時又存（例如撤銷後立刻重做），若同時送出，後一次會拿還沒更新的
// d.saved 比對而以為不用存，檔案就停在前一次的內容。關閉視窗時（keepalive）不排隊，立即送出
function saveDoc(d, opts = {}) {
  if (opts.keepalive) return saveDocNow(d, opts);
  const run = (d.saving || Promise.resolve()).then(() => saveDocNow(d, opts));
  d.saving = run.catch(() => {});
  return run;
}

async function saveDocNow(d, opts = {}) {
  commit(d);
  const text = JSON.stringify(d.work);
  if (text !== d.saved) {
    const data = JSON.parse(text);
    try {
      const r = await api("/api/workshop/file", { world: d.world, path: d.path, data }, { keepalive: !!opts.keepalive });
      d.saved = text;
      if (d.world === S.world && r) {
        if (d.kind === "world") S.worldData = data;
        showValidation(r.validation);
        if (d.entity && metaOf(data) !== d.savedMeta) {
          d.savedMeta = metaOf(data);
          if (data.name) d.title = data.name;
          if (d === S.doc) renderTitle(d);
          await loadWorlds();
        }
      }
      if (d === S.doc) flash("已自動儲存");
    } catch (e) {
      if (d === S.doc) showError("無法存檔：" + e.message);
    }
  }
  if (d === S.doc) updateButtons();
}

// 角色表存檔：逐一寫入內容有變的人物檔；名稱或配角變了就重讀檔案樹（劇本表單的人物選項要更新）。
// 回傳最後一次寫檔的結果（含驗證），沒有檔案要寫時回傳 null
// 撤銷（-1）／重做（+1）：先把還沒存的修改記成一步
async function step(n) {
  const d = S.doc;
  if (!d) return;
  await saver.flush();
  commit(d);
  const h = S.hist.get(histKey(d));
  const to = h.pos + n;
  if (to < 0 || to >= h.stack.length || d !== S.doc) return;
  h.pos = to;
  d.work = JSON.parse(h.stack[to]);
  render();
  await saveDoc(d);
}

// 還原到這次開啟工坊後第一次打開時的內容；記成新的一步，仍可撤銷
async function revertToOpen() {
  const d = S.doc;
  if (!d) return;
  await saver.flush();
  const h = S.hist.get(histKey(d));
  if (JSON.stringify(d.work) === h.stack[0] || !(await LB.confirm("還原到這次開啟時的內容？（之後仍可撤銷）", { ok: "還原" }))) return;
  d.work = JSON.parse(h.stack[0]);
  render();
  await saveDoc(d);
}

function updateButtons() {
  const d = S.doc;
  if (!d) return;
  const h = S.hist.get(histKey(d));
  const cur = JSON.stringify(d.work);
  $("#dirty").hidden = cur === d.saved;
  $("#btn-undo").disabled = h.pos === 0 && cur === h.stack[0];
  $("#btn-redo").disabled = cur !== h.stack[h.pos] || h.pos >= h.stack.length - 1;
  $("#btn-revert").disabled = cur === h.stack[0];
}

function showError(msg) {
  $("#doc-error").textContent = msg;
  $("#doc-error").hidden = false;
}

function flash(msg) {
  $("#doc-msg").textContent = msg;
  clearTimeout(flash.t);
  flash.t = setTimeout(() => { $("#doc-msg").textContent = ""; }, 3000);
}

// === 驗證錯誤標在表單上 ===

// 這個檔案的錯誤（劇本檔的結局錯誤歸「結局」節點，其他歸「劇本設定」）
function docErrors(d) {
  const endings = d.kind === "list" && d.list === "endings";
  return (S.validation?.errors || []).filter((e) => e.file === d.path
    && (endings ? e.path.startsWith("endings") : !(d.kind === "scenario" && e.path.startsWith("endings"))));
}

// 欄位位置 fp（例如 exits.1.when）對應到表單元素的 data-fp：完全相同 → 它底下的元素 → 最接近的上層（表格列、整個欄位）
function markField(box, fp, msg) {
  if (!box || !fp) return;
  const all = [...box.querySelectorAll("[data-fp]")];
  let hit = all.filter((x) => x.dataset.fp === fp);
  if (!hit.length) hit = all.filter((x) => x.dataset.fp.startsWith(fp + "."));
  if (!hit.length) hit = all.filter((x) => fp.startsWith(x.dataset.fp + ".")).sort((a, b) => b.dataset.fp.length - a.dataset.fp.length).slice(0, 1);
  for (const x of hit) {
    x.classList.add("invalid");
    x.title = msg;
  }
}

function markFields() {
  const d = S.doc;
  if (!d) return;
  const errs = docErrors(d);
  const issues = $("#doc-issues");
  issues.replaceChildren(...errs.map((e) => el("li", null, e.msg + (e.effect === "skip" ? "（遊玩時停用這一項，其餘照常）"
    : e.effect === "fatal" ? "（修好之前劇本不能開始）" : ""))));
  issues.hidden = !errs.length;
  const body = $("#doc-body");
  for (const x of body.querySelectorAll(".invalid")) {
    x.classList.remove("invalid");
    x.removeAttribute("title");
  }
  if (S.mode === "json") return;
  if (d.kind !== "list") {
    for (const e of errs) markField(body, [e.path, e.field_path].filter(Boolean).join("."), e.msg);
    return;
  }
  for (const e of errs) {
    const i = Number(d.list === "endings" ? e.path.split(".")[1] : e.path);
    const li = body.querySelector(`.litem[data-i="${i}"]`);
    if (!li) continue;
    li.classList.add("invalid");
    li.title = e.msg;
    if (i === d.sel) markField(body.querySelector(".itemform"), e.field_path, e.msg);
  }
}

// === 清單編輯器：左邊一筆一行，右邊是選取那一筆的表單 ===

// === 地點連接圖 ===
// 每個世界地點一個方塊，出口畫成線：實線雙向、箭頭單向、虛線有開放條件。沒存位置的地點自動排版（力導向）；
// 拖曳後所有地點的位置存進 workshop_layout.json 的 locations（遊戲不讀），點一下（沒拖動）打開那個地點

const MAP_SVG = "http://www.w3.org/2000/svg";
const svgEl = (tag, attrs = {}) => {
  const n = document.createElementNS(MAP_SVG, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  return n;
};

function mapEdges(locs) {
  const ids = new Set(locs.map((l) => l.id));
  const out = new Map();   // 雙向：無序的一對只畫一條；單向：有方向
  for (const l of locs) {
    for (const ex of Array.isArray(l.exits) ? l.exits : []) {
      if (!ex || !ids.has(ex.to) || ex.to === l.id) continue;
      const key = ex.oneway ? `${l.id}>${ex.to}` : [l.id, ex.to].sort().join("|");
      const prev = out.get(key);
      out.set(key, { a: l.id, b: ex.to, oneway: !!ex.oneway, cond: !!ex.when || !!prev?.cond });
    }
  }
  // 兩邊都寫了單向（各自往對方）就等於雙向
  for (const [key, e] of [...out]) {
    if (e.oneway && out.has(`${e.b}>${e.a}`)) {
      out.delete(key);
      out.delete(`${e.b}>${e.a}`);
      out.set([e.a, e.b].sort().join("|"), { ...e, oneway: false });
    }
  }
  return [...out.values()];
}

function renderMap(d, body) {
  const locs = d.locs;
  const edges = mapEdges(locs);
  const saved = d.work.locations && typeof d.work.locations === "object" ? d.work.locations : {};
  const pos = {};
  for (const l of locs) if (Array.isArray(saved[l.id]) && saved[l.id].length === 2) pos[l.id] = [...saved[l.id]];
  autoLayout(locs.map((l) => l.id), edges, pos);

  const bar = el("div", "sheet-bar");
  const add = el("button", "primary", "＋ 新增地點");
  add.type = "button";
  add.onclick = () => createEntity("location", {});
  const relayout = el("button", null, "重新自動排版");
  relayout.type = "button";
  relayout.onclick = () => { delete d.work.locations; touched(); render(); };
  bar.append(add, relayout, el("span", "small map-legend", "━ 雙向　→ 單向　┅ 有條件"),
    LB.info("拖曳地點調整位置（只影響這張圖）；點一下打開那個地點。實線是雙向通道，箭頭是單向，虛線要符合開放條件才能通行。"));

  const svg = svgEl("svg", { class: "locmap" });
  const defs = svgEl("defs");
  const marker = svgEl("marker", { id: "arrow", viewBox: "0 0 10 10", refX: "10", refY: "5", markerWidth: "8", markerHeight: "8", orient: "auto-start-reverse" });
  marker.append(svgEl("path", { d: "M 0 0 L 10 5 L 0 10 z", class: "arrowhead" }));
  defs.append(marker);
  svg.append(defs);
  const size = Object.fromEntries(locs.map((l) => [l.id, [Math.max(60, [...l.name].length * 15 + 24), 30]]));
  const lines = edges.map((e) => {
    const line = svgEl("line", { class: "edge" + (e.cond ? " cond" : "") });
    if (e.oneway) line.setAttribute("marker-end", "url(#arrow)");
    svg.append(line);
    return [e, line];
  });
  const nodes = {};
  for (const l of locs) {
    const [w, h] = size[l.id];
    const g = svgEl("g", { class: "mnode", "data-id": l.id });
    g.append(svgEl("rect", { x: -w / 2, y: -h / 2, width: w, height: h, rx: 6 }));
    const t = svgEl("text", { "text-anchor": "middle", "dominant-baseline": "central" });
    t.textContent = l.name;
    g.append(t);
    svg.append(g);
    nodes[l.id] = g;
  }
  // 線畫到方塊的邊緣（不是中心），單向的箭頭才看得到
  const edgePoint = (from, to, id) => {
    const [w, h] = size[id];
    const dx = to[0] - from[0], dy = to[1] - from[1];
    const s = Math.min(dx ? (w / 2 + 3) / Math.abs(dx) : Infinity, dy ? (h / 2 + 3) / Math.abs(dy) : Infinity, 1);
    return [from[0] + dx * s, from[1] + dy * s];
  };
  const place = () => {
    for (const [id, g] of Object.entries(nodes)) g.setAttribute("transform", `translate(${pos[id][0]},${pos[id][1]})`);
    for (const [e, line] of lines) {
      const [x1, y1] = edgePoint(pos[e.a], pos[e.b], e.a);
      const [x2, y2] = edgePoint(pos[e.b], pos[e.a], e.b);
      Object.entries({ x1, y1, x2, y2 }).forEach(([k, v]) => line.setAttribute(k, v.toFixed(1)));
    }
  };
  const fit = () => {
    const xs = locs.map((l) => pos[l.id][0]), ys = locs.map((l) => pos[l.id][1]);
    const pad = 90;
    const [x0, y0] = [Math.min(...xs, 0) - pad, Math.min(...ys, 0) - pad];
    const [x1, y1] = [Math.max(...xs, 400) + pad, Math.max(...ys, 300) + pad];
    svg.setAttribute("viewBox", `${x0} ${y0} ${x1 - x0} ${y1 - y0}`);
  };
  place();
  fit();

  let drag = null;
  svg.addEventListener("pointerdown", (ev) => {
    const g = ev.target.closest(".mnode");
    if (!g) return;
    const m = svg.getScreenCTM().inverse();
    const p = new DOMPoint(ev.clientX, ev.clientY).matrixTransform(m);
    drag = { id: g.dataset.id, m, dx: pos[g.dataset.id][0] - p.x, dy: pos[g.dataset.id][1] - p.y, moved: false, x: ev.clientX, y: ev.clientY };
    g.setPointerCapture(ev.pointerId);
    g.classList.add("dragging");
  });
  svg.addEventListener("pointermove", (ev) => {
    if (!drag) return;
    if (Math.hypot(ev.clientX - drag.x, ev.clientY - drag.y) > 3) drag.moved = true;
    if (!drag.moved) return;
    const p = new DOMPoint(ev.clientX, ev.clientY).matrixTransform(drag.m);
    pos[drag.id] = [Math.round(p.x + drag.dx), Math.round(p.y + drag.dy)];
    place();
  });
  const end = () => {
    if (!drag) return;
    const { id, moved } = drag;
    nodes[id].classList.remove("dragging");
    drag = null;
    if (moved) {   // 存下所有地點目前的位置（自動排的也一起存，之後就不會再變）
      d.work.locations = Object.fromEntries(locs.map((l) => [l.id, pos[l.id]]));
      touched();
      fit();
    } else {
      const l = locs.find((x) => x.id === id);
      openDoc({ path: l.path, kind: "location", title: l.name, tab: "locations" });
    }
  };
  svg.addEventListener("pointerup", end);
  svg.addEventListener("pointercancel", end);

  S.form = { errors: () => [] };
  const wrap = el("div", "map-wrap");
  wrap.append(svg);
  body.replaceChildren(bar, locs.length ? wrap : el("p", "small", "（還沒有地點：按「＋ 新增地點」）"));
}

// 用表格編輯的清單（物品、關鍵字）：檔案是陣列，包成 {list: […]} 給表格
// === 清單面板（ListPanel，0.14.0）===
// 左邊：工具列（新增、複製、上下移、刪除、改 ID…）、搜尋框、清單（名稱＋一行摘要）、筆數；右邊是選取那一筆的表單。
// 一份清單檔（物品、招式、敵人、行動、事件、關鍵字、任務、結局…）由 renderList 放在內容區左側；
// 一筆一檔（角色、地點、劇本）由 renderTree 放在左邊欄。兩者外觀與操作相同。
function listShell(cls = "") {
  const side = el("div", "lpanel" + (cls ? " " + cls : ""));
  const tools = el("div", "tools");
  const find = el("div", "lfind");
  const ul = el("div", "itemlist");
  const count = el("div", "small lcount");
  const mk = (text, title, fn, op, extra = "") => {
    const b = el("button", "mini" + (extra ? " " + extra : ""), text);
    b.type = "button";
    b.title = title;
    b.onclick = fn;
    if (op) b.dataset.op = op;
    tools.append(b);
    return b;
  };
  const search = (value, onInput, placeholder = "搜尋名稱或內容…") => {
    const q = el("input", "lsearch");
    q.type = "search";
    q.placeholder = placeholder;
    q.value = value || "";
    q.oninput = () => onInput(q.value);
    find.append(q);
    return q;
  };
  side.append(tools, find, ul, count);
  return { side, tools, find, ul, count, mk, search };
}

// 清單的一列：名稱＋淡色摘要（一行）
function litem(label, brief, active) {
  const b = el("button", "litem" + (active ? " active" : ""));
  b.type = "button";
  b.append(el("span", "lname", label));
  if (brief) b.append(el("small", "lbrief", brief));
  return b;
}

function setLitem(b, label, brief) {
  b.querySelector(".lname").textContent = label;
  let sm = b.querySelector(".lbrief");
  if (brief && !sm) b.append(sm = el("small", "lbrief"));
  if (sm) { if (brief) sm.textContent = brief; else sm.remove(); }
}

// 一筆資料的摘要：清單定義的 brief，否則取簡介、描述、提示、內容的開頭
const clip = (t, n = 28) => { const s = String(t ?? "").replace(/\s+/g, " ").trim(); return s.length > n ? s.slice(0, n) + "…" : s; };
function briefOf(def, item) {
  if (!item || typeof item !== "object") return "";
  if (def.brief) return clip(def.brief(item));
  return clip(item.brief || item.desc || item.hint || item.content || item.text || "");
}

function renderList(d, body) {
  const def = Editors.lists[d.list];
  const ctx = context(d);
  Editors.setNames(ctx);
  const arr = () => (def.listKey ? d.work[def.listKey] || [] : d.work);
  // 頂層分頁（物品、招式、敵人、行動、事件、關鍵字、任務）的清單放在左側欄，和角色、地點、劇本一樣（0.14.1）；
  // 劇本子分頁裡的清單（結局、人際關係、劇本任務…）是第二層，仍放在內容區左邊
  const top = !d.scenario;
  const wrap = el("div", "listedit" + (top ? " side-list" : ""));
  const P = listShell(top ? "items tree-panel" : "items");
  const ul = P.ul;
  const pane = el("div", "itemform");
  let itemForm = null;
  const guard = () => {
    const errs = itemForm ? itemForm.errors() : [];
    if (errs.length) showError("先修正這一筆的格式錯誤：\n" + errs.join("\n"));
    return !errs.length;
  };
  const change = (fn) => { if (!guard()) return; fn(); draw(); touched(); };
  P.mk("＋ 新增", "新增一筆", () => change(() => {
    if (def.listKey && !d.work[def.listKey]) d.work[def.listKey] = [];
    const a = arr();
    const item = def.blank();
    if (item.name) {   // 避免名稱（也就是產生出來的 ID）重複
      let n = item.name;
      for (let i = 2; a.some((x) => x && x.name === n); i++) n = `${item.name}${i}`;
      item.name = n;
    }
    freshRows.add(item);
    a.push(item);
    d.sel = a.length - 1;
  }), "add");
  P.mk("複製", "複製選取的這一筆", () => change(() => {
    const a = arr();
    if (!a[d.sel]) return;
    const copy = structuredClone(a[d.sel]);
    delete copy.id;
    if (copy.name) copy.name += "（複製）";
    freshRows.add(copy);
    a.splice(d.sel + 1, 0, copy);
    d.sel += 1;
  }), "copy");
  P.mk("↑", "上移（順序會影響檢查順序）", () => change(() => {
    const a = arr();
    if (d.sel > 0) { [a[d.sel - 1], a[d.sel]] = [a[d.sel], a[d.sel - 1]]; d.sel -= 1; }
  }), "up");
  P.mk("↓", "下移", () => change(() => {
    const a = arr();
    if (d.sel < a.length - 1) { [a[d.sel + 1], a[d.sel]] = [a[d.sel], a[d.sel + 1]]; d.sel += 1; }
  }), "down");
  P.mk("刪除", d.list === "items" ? "刪除選取的物品（刪除前選擇怎麼處理用到它的地方）" : "刪除選取的這一筆（可以撤銷）", () => {
    const a = arr();
    if (!a[d.sel]) return;
    if (d.list === "items" && deleteItem(a[d.sel])) return;   // 有名稱的物品：先選擇怎麼處理引用，刪好後重新讀取
    a.splice(d.sel, 1);
    if (def.listKey && !a.length) delete d.work[def.listKey];
    d.sel = Math.max(0, Math.min(d.sel, a.length - 1));
    itemForm = null;
    draw();
    touched();
  }, "del");
  if (LIST_KIND[d.list]) {
    P.mk("改 ID…", "改選取這一筆的 ID，並一起改用到它的地方（敘述文字不會改）", () => {
      const a = arr();
      if (a[d.sel] && guard()) renameEntry(LIST_KIND[d.list], a[d.sel]);
    }, "rename");
  }

  function draw() {
    const a = arr();
    ul.replaceChildren(...a.map((item, i) => {
      const b = litem(def.label(item || {}), briefOf(def, item), i === d.sel);
      b.dataset.i = i;
      b.onclick = () => { if (i !== d.sel && guard()) { d.sel = i; draw(); } };
      return b;
    }));
    if (!a.length) ul.append(el("p", "small", "（還沒有任何一筆，按「＋ 新增」）"));
    const text = (d.q || "").trim().toLowerCase();
    const pred = def.filters && d.f ? def.filters[Number(d.f)]?.[1] : null;
    let shown = 0;
    for (const b of ul.querySelectorAll(".litem")) {
      const item = a[Number(b.dataset.i)];
      const ok = (!text || JSON.stringify(item ?? "").toLowerCase().includes(text)) && (!pred || (item && pred(item)));
      b.hidden = !ok;
      shown += ok;
    }
    P.count.textContent = text || pred ? `顯示 ${shown}／${a.length} 筆` : `共 ${a.length} 筆`;
    if (a[d.sel] && typeof a[d.sel] === "object") {
      const item = a[d.sel];
      const schema = def.item(ctx);
      // 沒寫 id 的項目改名稱時先固定原本的 ID（同表格的 origName；這次新增或複製的項目不固定）
      const orig = !item.id && !freshRows.has(item) && schema.some((f) => f.key === "id" && !f.readonly) ? item.name : null;
      itemForm = Forms.build(schema, item, () => {
        if (orig && !item.id && item.name !== orig && makeId(orig)) {
          item.id = makeId(orig);
          const inp = pane.querySelector('input[name="id"]');
          if (inp) inp.value = item.id;
        }
        const cur = ul.querySelector(".litem.active");
        if (cur) setLitem(cur, def.label(a[d.sel]), briefOf(def, a[d.sel]));
        touched();
      }, "list." + d.list);
      pane.replaceChildren(itemForm.node);
    } else {
      itemForm = null;
      pane.replaceChildren(el("p", "small", a.length ? "這一筆不是物件，請在 JSON 模式修改。" : ""));
    }
    $("#doc-error").hidden = true;
    markFields();
  }
  // 搜尋（名稱與內容）與篩選（清單定義的 filters）：只影響左邊顯示哪幾筆
  P.search(d.q, (v) => { d.q = v; draw(); });
  if (def.filters) {
    const fsel = el("select", "lfilter");
    fsel.append(el("option", null, "全部"), ...def.filters.map(([label], i) => Object.assign(el("option", null, label), { value: String(i) })));
    fsel.options[0].value = "";
    fsel.value = d.f ?? "";
    fsel.onchange = () => { d.f = fsel.value; draw(); };
    P.find.append(fsel);
  }
  if (top) {
    S.listSide = P.side;
    $("#tree").replaceChildren(P.side);
    wrap.append(pane);
  } else {
    wrap.append(P.side, pane);
  }
  body.replaceChildren(wrap);
  S.form = { errors: () => (itemForm ? itemForm.errors() : []) };
  draw();
}

// === 新建世界與劇本 ===

function askNew(kind, copyFrom = "") {
  const w = curWorld();
  const dlg = $("#dlg-new");
  const isWorld = kind === "world";
  S.newKind = kind;
  $("#new-title").textContent = isWorld ? (copyFrom.startsWith("tpl:") ? "從範本新增世界" : copyFrom ? "複製世界" : "新建世界")
    : `在「${w.name}」新建劇本`;
  $("#new-id").value = "";
  $("#new-name").value = "";
  const src = isWorld ? S.worlds : w.scenarios;
  // 世界的起點：空白、範本（值是 tpl:<範本 ID>，空白世界本身也是範本所以不重複列）、複製現有世界
  const tpls = isWorld ? (S.templates || []).filter((t) => t.id !== "空白世界") : [];
  $("#new-from").replaceChildren(...[["", isWorld ? "空白世界（最小範本）" : "空白劇本（最小範本）"],
    ...tpls.map((t) => ["tpl:" + t.id, `範本「${t.name}」（${t.characters} 位人物、${t.locations} 個地點、${t.scenarios} 個劇本）`]),
    ...src.map((x) => [x.id, `複製「${x.name}」`])].map(([v, t]) => {
    const o = el("option", null, t);
    o.value = v;
    o.selected = v === copyFrom;
    return o;
  }));
  let auto = "";   // 自動填入的名稱：使用者沒改過時，換起點會跟著換
  const fill = () => {
    const v = $("#new-from").value;
    const t = v.startsWith("tpl:") ? tpls.find((x) => "tpl:" + x.id === v) : null;
    $("#new-desc").textContent = t ? t.description + "（名稱已被使用時會自動改名）" : "";
    $("#new-desc").hidden = !t;
    const name = t ? t.name : v ? `${src.find((x) => x.id === v)?.name || v}的副本` : "";
    if ($("#new-name").value === auto) {
      $("#new-name").value = auto = name;
      $("#new-name").dispatchEvent(new Event("input"));
    }
  };
  $("#new-from").onchange = fill;
  fill();
  $("#new-error").hidden = true;
  return new Promise((resolve) => {
    dlg.onclose = () => resolve(dlg.returnValue === "ok"
      ? { id: $("#new-id").value.trim(), name: $("#new-name").value.trim(), copy_from: $("#new-from").value || null } : null);
    dlg.returnValue = "";
    dlg.showModal();
    $("#new-name").focus();
  });
}

async function newWorld(copyFrom = "") {
  await saver.flush();
  const v = await askNew("world", copyFrom);
  if (!v) return;
  try {
    const tpl = v.copy_from?.startsWith("tpl:") ? v.copy_from.slice(4) : "";
    const r = await api("/api/workshop/new_world", tpl ? { ...v, copy_from: null, template: tpl } : v);
    await editWorld(r.world);
  } catch (e) {
    LB.alert(e.message);
  }
}

// === 工坊首頁：世界管理 ===

function homeMsg(text, ...extra) {
  const m = $("#home-msg");
  m.hidden = !text;
  m.replaceChildren(text, ...extra);
}

function homeButton(label, cls, onclick, title = "") {
  const b = el("button", cls, label);
  b.type = "button";
  b.onclick = onclick;
  if (title) b.title = title;
  return b;
}

// 工坊首頁：主選單固定在左邊，右邊是世界清單（主選單的「自訂工坊」也回到這裡）
async function showHome() {
  await saver.flush();
  S.view = "home";
  S.doc = null;
  Nav.dock(true);
  $("#home").hidden = false;
  $("#ws-top").hidden = true;
  $("#frame").hidden = true;
  $("#validation").hidden = true;
  await fillHome();
}

async function fillHome() {
  const h = await api("/api/workshop/home");
  S.templates = h.templates || [];
  S.worlds = await api("/api/workshop/worlds");   // 複製世界的對話框要用
  $("#home-worlds").replaceChildren(...(h.worlds.length ? h.worlds.map(worldRow)
    : [el("p", "small", "（還沒有世界：按「＋ 新增世界」從空白範本開始，或匯入別人分享的世界）")]));
  $("#home-trash").hidden = !h.trash.length;
  $("#trash-count").textContent = `（${h.trash.length}）`;
  $("#trash-list").replaceChildren(...h.trash.map((t) => {
    const row = el("div", "trow");
    const info = el("div", "info");
    info.append(el("b", null, t.name), el("span", "small", `　刪除於 ${t.deleted}`));
    row.dataset.entry = t.entry;
    row.append(info,
      homeButton("還原", null, () => homeAct("restore_world", { entry: t.entry }, `已還原「${t.name}」。`)),
      homeButton("永久刪除", "del", async () => {
        if (await LB.confirm(`永久刪除「${t.name}」？刪除後就救不回來了。`, { ok: "永久刪除", danger: true })) homeAct("purge_trash", { entry: t.entry }, "");
      }));
    return row;
  }));
}

function worldRow(w) {
  const row = el("div", "wcard");
  row.dataset.id = w.id;
  const info = el("div", "info");
  info.append(el("div", "title", w.name));
  if (w.description) info.append(el("div", "small clamp", w.description));
  info.append(el("div", "small meta",
    `劇本 ${w.scenarios.length}${w.scenarios.length ? `（${w.scenarios.join("、")}）` : ""}・人物 ${w.characters}・地點 ${w.locations}・最後修改 ${w.modified}`));
  const btns = el("div", "wbtns");
  btns.append(
    homeButton("編輯", "primary", () => editWorld(w.id).catch((e) => LB.alert(e.message))),
    homeButton("重新命名", null, () => renameWorld(w)),
    homeButton("複製", null, () => newWorld(w.id)),
    homeButton("匯出", null, () => exportWorld(w), "打包成 zip 放到 data\\exports，可以分享給別人匯入"),
    homeButton("匯出世界卡", null, () => exportWorld(w, "card"), "存成單一檔案 <名稱>.lorebox.json 放到 data\\exports，可以分享給別人匯入"),
    homeButton("備份", null, () => api("/api/workshop/open_backups", { world: w.id }).catch((e) => LB.alert(e.message)),
      "開啟這個世界的自動備份資料夾（data\\backups）"),
    homeButton("刪除", "del", () => deleteWorld(w)));
  row.append(info, btns);
  return row;
}

async function homeAct(name, body, msg) {
  try {
    const r = await api(`/api/workshop/${name}`, body);
    await fillHome();
    homeMsg(msg);
    return r;
  } catch (e) {
    LB.alert(e.message);
    return null;
  }
}

async function renameWorld(w) {
  const name = ((await LB.prompt(`「${w.name}」的新名稱（只改顯示的名稱，存檔不受影響）：`, w.name, { title: "重新命名" })) || "").trim();
  if (name && name !== w.name) homeAct("rename_world", { world: w.id, name }, `已改名為「${name}」。`);
}

async function exportWorld(w, format = "zip") {
  const r = await homeAct("export_world", { world: w.id, format }, "");
  if (r) {
    homeMsg(`已匯出「${w.name}」：${r.path}　`,
      homeButton("開啟資料夾", "link", () => api("/api/open_exports", {}).catch((e) => LB.alert(e.message))));
  }
}

async function deleteWorld(w) {
  if (!(await LB.confirm(`把「${w.name}」移到回收桶？\n\n之後可以從回收桶還原。還原前，這個世界的存檔與傳承都無法讀取。`, { ok: "移到回收桶", danger: true }))) return;
  homeAct("delete_world", { world: w.id }, `已把「${w.name}」移到回收桶。`);
}

async function importWorld() {
  let path = "";
  homeMsg("請在跳出的視窗選擇世界的 zip 檔或世界卡 .lorebox.json（視窗可能在瀏覽器後面）…");
  try {
    path = (await api("/api/workshop/pick_zip", {})).path;
  } catch (e) {   // 無法開啟選擇檔案的視窗：改成手動輸入路徑
    path = ((await LB.prompt(`${e.message}\n\n請輸入 zip 檔或世界卡的完整路徑：`, "", { title: "匯入世界" })) || "").trim();
  }
  homeMsg("");
  if (!path) return;
  const r = await homeAct("import_world", { path }, "");
  if (r) {
    homeMsg(`已匯入「${r.name}」。` + (r.skipped.length ? `略過了 ${r.skipped.length} 個不認得的檔案：${r.skipped.join("、")}` : ""));
  }
}

// 進入編輯某個世界：通知伺服器（之後第一次修改前先備份），顯示檔案樹與驗證
async function editWorld(id) {
  await api("/api/workshop/open_world", { world: id });
  S.doc = null;
  S.world = null;   // 重新讀 world.json（離開編輯後可能改過，例如重新命名）
  await loadWorlds(id);
  await ExprHelp.load(id);
  S.view = "edit";
  Nav.dock(false);   // 全畫面編輯：主選單收到左上角的「☰」
  homeMsg("");
  $("#home").hidden = true;
  $("#ws-top").hidden = false;
  $("#frame").hidden = false;
  $("#validation").hidden = false;
  S.mode = "form";
  await showTab("world");
  await validate();
}

async function newScenario(copyFrom = "") {
  await saver.flush();
  const v = await askNew("scenario", copyFrom);
  if (!v) return;
  try {
    const r = await api("/api/workshop/new_scenario", { world: S.world, ...v });
    await loadWorlds();
    showValidation(r.validation);
    S.tab = "scenarios";
    renderTabs();
    renderTree();
    await openScenario(r.path, "basic");
  } catch (e) {
    LB.alert(e.message);
  }
}

// === 新增、刪除 ===

// 人物、地點檔名裡的 ID：chr_<id>.json、scn_<劇本>__loc_<id>.json；其他檔案回傳 null
function entityId(path) {
  const m = /(?:^|__)(?:chr|loc)_([^/]+)\.json$/.exec(path);
  return m ? m[1] : null;
}

// ID 規則和後端相同：識別字（中英文、數字、底線，不以數字開頭），運算式可以直接寫 npcs.<ID>
const isId = (s) => /^[\p{L}_][\p{L}\p{N}\p{M}_]*$/u.test(s);
// 從名稱產生 ID（和後端 game_scenario.make_id 相同）：全形轉半形、去掉符號、數字開頭補底線
function makeId(name) {
  let s = String(name || "").normalize("NFKC").replace(/[^\p{L}\p{N}\p{M}_]/gu, "");
  if (/^\p{N}/u.test(s)) s = "_" + s;
  return isId(s) ? s : "";
}

// 新增人物或地點：只要名稱，ID 從名稱產生（之後改名不會改 ID）；配角建立後立即勾上「配角」
async function createEntity(kind, extra, minor = false) {
  await saver.flush();
  const what = kind === "character" ? (minor ? "配角" : "人物") : "地點";
  const name = ((await LB.prompt(`新${what}的名稱：`, "", { title: `新增${what}` })) || "").trim();
  if (!name) return;
  if (!makeId(name)) return LB.alert(`「${name}」裡沒有可以當 ID 的文字（只能用中英文、數字）`);
  try {
    const r = await api("/api/workshop/create", { world: S.world, kind, name, scenario: extra.scenario || null });
    await loadWorlds();
    showValidation(r.validation);
    await openDoc({ path: r.path, kind, title: name, tab: S.tab, ...extra });
    if (minor) {
      S.doc.work.minor = true;
      render();
      await saveDoc(S.doc);
    }
  } catch (e) {
    LB.alert(e.message);
  }
}

async function remove() {
  const d = S.doc;
  if (!d?.entity) return;
  await saver.flush();
  const r = await Refs.remove(d.path, d.title);
  if (!r) return;
  S.hist.delete(histKey(d));
  S.doc = null;
  await loadWorlds();
  render();
  showValidation(r.validation);
}

// 從人物卡匯入：選一張 data\cards 的人物卡 → 另存成 chr_<ID>.json，重讀角色表
async function importCard() {
  await saver.flush();
  const { cards } = await api("/api/cards");
  if (!cards.length) return LB.alert("data\\cards 裡沒有人物卡：在遊戲中打開主角的人物卡，按「匯出人物卡」存一張");
  const sel = $("#card-pick");
  sel.replaceChildren(...cards.map((c) => { const o = el("option", "", `${c.name}${c.brief ? "：" + c.brief : ""}（${c.world || "?"}）`); o.value = c.file; return o; }));
  $("#card-result").textContent = "";
  $("#card-close").onclick = () => $("#dlg-card").close();
  $("#card-ok").onclick = async () => {
    try {
      const r = await api("/api/workshop/create_from_card", { world: S.world, file: sel.value });
      $("#dlg-card").close();
      await loadWorlds();
      showValidation(r.validation);
      if (!r.notes?.length) await openDoc({ path: r.path, kind: "character", title: r.path.replace(/^chr_|\.json$/g, ""), tab: S.tab });
      if (r.notes?.length) LB.alert(`已新增人物（${r.path}）。\n` + r.notes.join("\n"));
    } catch (e) {
      $("#card-result").textContent = e.message;
    }
  };
  $("#dlg-card").showModal();
}

// 表格清單的檔案 → 改 ID 的種類（ws_refs.KINDS）
const LIST_KIND = { items: "item", moves: "move", enemies: "enemy", actions: "action", events: "event", keywords: "keyword",
  quests: "quest", endings: "ending" };

// 表格每一列的「改 ID」（0.13.1 起所有清單；物品從 0.12.0）：先存檔，改好後重新讀取這份檔案
async function renameEntry(kind, row) {
  const d = S.doc;
  const id = row.id || makeId(row.name);
  if (!id) return LB.alert("這一列還沒有名稱或 ID");
  const seq = openSeq;
  await saver.flush();
  const r = await Refs.rename(null, row.name || id, { kind, id });
  if (!r) return;
  S.hist.delete(histKey(d));
  await reopen(d, seq);
  showValidation(r.validation);
}

// 改 ID、刪除之後重新讀取世界與這份檔案。讀世界的期間使用者切到別的分頁或檔案時不重開，
// 免得晚回來的舊檔案蓋掉新分頁的內容
// seq：操作開始時的 openSeq（對話框開著的期間也可能切換）
async function reopen(d, seq, patch = {}) {
  const here = () => seq === openSeq && S.view === "edit" && S.world === d.world && S.tab === d.tab;
  if (!here()) return;   // 已經回到首頁或換了世界
  await loadWorlds();
  // 讀世界的期間世界被刪除（另一個分頁、測試的清理）時不重開
  if (here() && S.worlds.some((w) => w.id === d.world)) await openDoc({ ...d, ...patch, work: null });
}

// 物品表格的 ✕（0.12.0）：有名稱或 ID 的物品先存檔，再選擇怎麼處理用到它的地方；刪好後重新讀取這份清單。
// 回傳 false（還沒有名稱的空白列）時表格直接刪掉那一列
function deleteItem(row) {
  const d = S.doc;
  const id = row.id || makeId(row.name);
  if (!id) return false;
  const seq = openSeq;
  (async () => {
    await saver.flush();
    const others = (d.work || []).map((x) => ({ id: x.id || makeId(x.name), name: x.name })).filter((x) => x.id && x.id !== id);
    const r = await Refs.remove(d.path, row.name || id, { kind: "item", id, others });
    if (!r) return;
    S.hist.delete(histKey(d));
    await reopen(d, seq);
    showValidation(r.validation);
  })().catch((e) => LB.alert(e.message));
  return true;
}

// 改目前人物或地點的 ID；改好後打開改名後的檔案
async function renameId() {
  const d = S.doc;
  if (!d?.entity) return;
  const seq = openSeq;
  await saver.flush();
  const r = await Refs.rename(d.path, d.title);
  if (!r) return;
  S.hist.delete(histKey(d));
  const moved = r.moves.find((m) => m[0] === d.path);
  await reopen(d, seq, { path: moved ? moved[1] : d.path });
  showValidation(r.validation);
}

// 刪除與改 ID 共用的對話框：先向後端預覽會改哪些地方（{changes, manual, text, moves}），按確定才真的改
const Refs = (() => {
  const HOW = { key: "鍵", value: "值", expr: "運算式" };
  const kindOf = (path) => (/(?:^|__)chr_/.test(path) ? "character" : "location");
  const label = (kind) => ({ character: "人物", location: "地點", item: "物品", quest: "任務", move: "招式", enemy: "敵人",
    action: "行動", event: "事件", keyword: "關鍵字", faction: "陣營", mode: "模式", attr: "能力值", skill: "技能",
    status: "狀態", relation: "關係值", ending: "結局" })[kind] || kind;
  let done = null;
  let seq = 0;   // 預覽的序號：較早送出、較晚回來的結果不顯示

  function list(res, extra) {
    const ul = $("#refs-list");
    ul.replaceChildren();
    for (const m of res.moves || []) ul.append(el("li", "", `檔案改名：${m[0]} → ${m[1]}`));
    for (const h of res.changes || []) {
      const li = el("li", "", `${h.file} › ${h.where}`);
      li.append(el("span", "how", h.drop ? "整列移除" : HOW[h.how] || h.how));   // drop：出口、商店的一列、任務階段
      if (h.unsure) li.append(el("span", "how unsure", "需要確認"));   // 0.12.0：推不出指向哪一種對象
      ul.append(li);
    }
    for (const h of res.manual || []) {
      const li = el("li", "manual", `${h.file} › ${h.where}：`);
      li.append(el("code", "", h.text || ""), el("span", "how", "需手動修改"));
      if (h.unsure) li.append(el("span", "how unsure", "需要確認"));
      ul.append(li);
    }
    const n = (res.changes || []).length, t = (res.text || []).length;
    $("#refs-summary").textContent = (extra || "") + (n ? `會修改 ${n} 個地方。` : "沒有其他地方用到它。")
      + ((res.manual || []).length ? `另有 ${res.manual.length} 個地方需要手動修改。` : "")
      + (t ? `敘述文字裡提到 ${t} 次，不會自動修改。` : "");
  }

  function error(msg) {
    $("#refs-error").textContent = msg || "";
    $("#refs-error").hidden = !msg;
    $("#refs-ok").disabled = !!msg;
  }

  function open(title, mode) {
    $("#refs-title").textContent = title;
    $("#refs-del").hidden = mode !== "delete";
    $("#refs-rename").hidden = mode !== "rename";
    $("#refs-list").replaceChildren();
    $("#refs-summary").textContent = "";
    error("");
    $("#refs-cancel").onclick = () => { $("#dlg-refs").close(); done?.(null); };
    $("#dlg-refs").onclose = () => done?.(null);
    $("#dlg-refs").showModal();
    return new Promise((res) => { done = (v) => { done = null; res(v); }; });
  }

  // 刪除：回傳 delete 的結果（含 validation），取消時 null。
  // ent：沒有自己檔案的對象（物品）給 {kind, id, others: 可以改指向的對象}
  async function remove(path, name, ent) {
    const kind = ent ? ent.kind : kindOf(path), id = ent ? ent.id : entityId(path);
    const others = ent ? ent.others : (kind === "character" ? curWorld().characters : curWorld().locations).filter((e) => e.id !== id);
    const who = ent ? { kind: ent.kind, id: ent.id } : {};
    const sel = $("#refs-target");
    sel.replaceChildren(...others.map((e) => { const o = el("option", "", e.name && e.name !== e.id ? `${e.name}（${e.id}）` : e.id); o.value = e.id; return o; }));
    $("#refs-mode").value = "strip";
    $("#refs-mode").querySelector('[value="retarget"]').disabled = !others.length;
    const preview = async () => {
      const mode = $("#refs-mode").value;
      sel.hidden = mode !== "retarget";
      error("");
      const my = ++seq;
      try {
        const res = await api("/api/workshop/refs_preview", { world: S.world, path, ...who, mode: mode === "keep" ? "strip" : mode, target: sel.value });
        if (my !== seq) return;   // 之後又改了選項：只顯示最後一次的預覽
        if (mode === "keep") list({ text: res.text, changes: [], manual: [...res.changes, ...res.manual] }, "引用不會修改，之後驗證會列出問題。");
        else list(res, mode === "retarget" ? `原本指向「${id}」的地方會改成「${sel.value}」。` : "");
      } catch (e) {
        if (my === seq) error(e.message);
      }
    };
    $("#refs-mode").onchange = preview;
    sel.onchange = preview;
    $("#refs-ok").textContent = "刪除";
    const p = open(`刪除${label(kind)}「${name}」（${path}）`, "delete");
    preview();
    $("#refs-ok").onclick = async () => {
      const mode = $("#refs-mode").value;
      try {
        const r = await api("/api/workshop/delete", { world: S.world, path, ...who, ...(mode === "keep" ? {} : { refs: mode, target: sel.value }) });
        const f = done;
        done = null;
        $("#dlg-refs").close();
        f?.(r);
      } catch (e) {
        error(e.message);
      }
    };
    return p;
  }

  // 改 ID：回傳 rename_id 的結果（含 moves、validation），取消時 null。
  // ent：沒有自己檔案的對象（物品）直接給 {kind, id}
  async function rename(path, name, ent) {
    const kind = ent ? ent.kind : kindOf(path), id = ent ? ent.id : entityId(path);
    const inp = $("#refs-new");
    inp.value = id;
    let timer = 0;
    const preview = async () => {
      const nid = inp.value.trim();
      const my = ++seq;
      $("#refs-list").replaceChildren();
      $("#refs-summary").textContent = "";
      if (!nid || nid === id) return error(nid ? "" : "請輸入新的 ID"), ($("#refs-ok").disabled = true);
      if (!isId(nid)) return error("ID 只能用中英文、數字與底線，不能以數字開頭");
      error("");
      $("#refs-ok").disabled = true;   // 預覽回來前不能按
      try {
        const res = await api("/api/workshop/rename_id", { world: S.world, kind, id, new: nid, apply: false });
        if (my !== seq) return;
        list(res);
        $("#refs-ok").disabled = false;
      } catch (e) {
        if (my === seq) error(e.message);
      }
    };
    inp.oninput = () => { clearTimeout(timer); timer = setTimeout(preview, 300); };
    $("#refs-ok").textContent = "改 ID";
    const p = open(`改${label(kind)}「${name}」的 ID`, "rename");
    $("#refs-ok").disabled = true;
    inp.select();
    $("#refs-ok").onclick = async () => {
      try {
        const r = await api("/api/workshop/rename_id", { world: S.world, kind, id, new: inp.value.trim(), apply: true });
        const f = done;
        done = null;
        $("#dlg-refs").close();
        f?.(r);
      } catch (e) {
        error(e.message);
      }
    };
    return p;
  }

  return { remove, rename };
})();

// === 驗證 ===

async function validate() {
  if (S.world) showValidation(await api(`/api/workshop/validate?world=${enc(S.world)}`));
}

// v.errors：[{file, path, field_path, msg, scenarios}]（file 是 null 時不屬於任何檔案）
function showValidation(v) {
  S.validation = v;
  const n = v.errors.length;
  const warns = v.warnings || [];
  const sum = $("#val-summary");
  sum.className = n ? "bad" : "ok";
  sum.textContent = (n ? `${n} 個問題` : "驗證通過") + (warns.length ? `（${warns.length} 個提醒）` : "");
  $("#validation").classList.toggle("open", n > 0);
  const names = Object.fromEntries(v.scenarios.map((s) => [s.id, s.name]));
  const multi = v.scenarios.length > 1;
  const items = v.errors.map((e) => {
    const li = el("li");
    if (e.file) li.append(el("b", null, e.file + "　"));
    li.append(e.msg);
    if (e.effect) li.append(el("span", "badge " + (e.effect === "skip" ? "warn" : "bad"),
      e.effect === "skip" ? "遊玩時停用這一項" : "劇本不能開始"));
    if (multi && e.scenarios.length && e.scenarios.length < v.scenarios.length)
      li.append(el("span", "small", `（劇本：${e.scenarios.map((s) => names[s] || s).join("、")}）`));
    return li;
  });
  if (!items.length) items.push(el("li", "small", "所有劇本都能正常載入。"));
  for (const w of warns) {   // 提醒：不影響遊玩，但可能不是創作者想要的
    const li = el("li", "warn", "提醒：" + w.msg);
    if (multi) li.append(el("span", "small", `（劇本：${w.scenarios.map((s) => names[s] || s).join("、")}）`));
    items.push(li);
  }
  $("#val-list").replaceChildren(...items);
  markInvalid();
  markFields();
}

// === 啟動 ===

function bind() {
  AIHelp.bind();
  AITools.bind();
  CondHelp.bind();
  $("#btn-import-world").onclick = importWorld;
  $("#btn-undo").onclick = () => step(-1);
  $("#btn-redo").onclick = () => step(1);
  $("#btn-revert").onclick = revertToOpen;
  $("#btn-delete").onclick = remove;
  $("#btn-rename").onclick = renameId;
  $("#btn-validate").onclick = validate;
  $("#btn-new-world").onclick = () => newWorld();
  $("#btn-ai-world").onclick = aiWorld;
  $("#btn-from-template").onclick = () => {
    const t = (S.templates || []).find((x) => x.id !== "空白世界");
    newWorld(t ? "tpl:" + t.id : "");
  };
  $("#new-name").oninput = () => { $("#new-id").placeholder = makeId($("#new-name").value) || "留空時從名稱產生"; };
  // 「取消」不是送出鈕：在輸入框按 Enter（包括注音選字的 Enter）時，瀏覽器按的是表單的第一個送出鈕，
  // 原本第一個是「取消」，打中文名稱按 Enter 對話框就默默關掉了
  $("#new-cancel").onclick = () => $("#dlg-new").close("cancel");
  $("#new-ok").onclick = (e) => {
    const name = $("#new-name").value.trim();
    const id = $("#new-id").value.trim() || makeId(name);
    // 劇本 ID 不能有連續兩個底線、不能以底線結尾（「__」是劇本檔名的分隔，例如 scn_屠龍遠征__events.json）
    const scen = S.newKind === "scenario";
    const bad = !name ? "請輸入名稱"
      : !isId(id) || (scen && (id.includes("__") || id.endsWith("_")))
        ? "ID 只能用中英文、數字、底線，不能以數字開頭" + (scen ? "；也不能有連續兩個底線或以底線結尾" : "")
        : "";
    if (bad) {
      e.preventDefault();
      $("#new-error").textContent = bad;
      $("#new-error").hidden = false;
    }
  };
  $("#val-summary").onclick = () => { $("#validation").classList.toggle("open"); };
  $("#main").addEventListener("scroll", ExprHelp.close);   // 自動完成選單跟著輸入框定位：捲動時先關掉
  // 進階：JSON 模式（整個檔案）。和表單互相切換
  $("#btn-json").onclick = () => {
    if (!S.doc) return;
    if (S.form && S.form.errors().length) return showError("有格式錯誤的欄位，先修正再切換：\n" + S.form.errors().join("\n"));
    S.mode = S.mode === "json" ? "form" : "json";
    render();
  };
  // Ctrl+S 立即存檔；Ctrl+Z 撤銷、Ctrl+Y（或 Ctrl+Shift+Z）重做（取代輸入欄本身的復原，整個檔案一起算）
  document.addEventListener("keydown", (e) => {
    if (LB.current() !== "workshop" || !(e.ctrlKey || e.metaKey) || root.querySelector("dialog[open]")) return;
    const k = e.key.toLowerCase();
    if (k === "s") {
      e.preventDefault();
      saver.flush();
    } else if (S.doc && (k === "z" || k === "y")) {
      e.preventDefault();
      step(k === "y" || e.shiftKey ? 1 : -1);
    }
  });
}

// 第一次進入、或從主選單按「自訂工坊」（opts.home）時顯示世界清單；網址直接回到 #workshop 時回到離開時的畫面：
// 清單就重讀，編輯中的世界就重新驗證（工坊外可能手改了檔案），並重新算一次「進入編輯」（下次修改前再備份一次）
function onShow(opts = {}) {
  if (S.view !== "edit" || opts.home) {
    showHome().catch((e) => homeMsg("無法讀取世界清單：" + e.message));
  } else {
    api("/api/workshop/open_world", { world: S.world }).then(validate)
      .catch(() => showHome().catch(() => {}));   // 世界不見了（例如手動刪掉）：回到清單
  }
}

bind();

// 離開工坊時立即存檔（關閉視窗時由 LB.saver 在 pagehide 以 keepalive 送出），不必詢問
return { show: onShow, canLeave: (silent) => { if (!silent) saver.flush(); return true; }, atHome: () => S.view !== "edit",
  // 測試用：目前表單裡 AI 補齊／潤飾看得到的欄位 [key, 標籤]
  aiFields: () => { const f = $("#doc-body .itemform > .form") || $("#doc-body > .form"); return f ? AITools.fieldsOf(f).map((x) => [x.key, x.label]) : []; } };
})();
