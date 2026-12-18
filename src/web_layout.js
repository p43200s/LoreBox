"use strict";
// 地點連接圖的自動排版（0.13.0 從 web_workshop.js 抽出）：工坊的連接圖與遊戲的路線圖共用，
// 同一個世界兩邊排出來的位置相同。ids：地點（或編號）清單；edges：[{a, b}]；pos：已經有位置的 {id: [x, y]}（會被補齊後回傳）。

// 力導向排版：只移動還沒有位置的地點；起點排成一圈，結果固定（不靠亂數）
function autoLayout(ids, edges, pos) {
  const W = 900, H = 560;
  const free = ids.filter((id) => !pos[id]);
  if (!free.length) return pos;
  const P = {};
  ids.forEach((id, i) => {
    const a = (2 * Math.PI * i) / ids.length;
    P[id] = pos[id] ? [...pos[id]] : [W / 2 + 300 * Math.cos(a), H / 2 + 200 * Math.sin(a)];
  });
  const k = Math.sqrt((W * H) / Math.max(ids.length, 1)) * 0.8;
  for (let it = 0; it < 300; it++) {
    const temp = 30 * (1 - it / 300) + 1;
    const D = Object.fromEntries(ids.map((id) => [id, [0, 0]]));
    for (let i = 0; i < ids.length; i++) {
      for (let j = i + 1; j < ids.length; j++) {
        const [a, b] = [P[ids[i]], P[ids[j]]];
        const dx = a[0] - b[0], dy = a[1] - b[1], dist = Math.max(Math.hypot(dx, dy), 1);
        const f = (k * k) / dist;
        D[ids[i]][0] += (dx / dist) * f; D[ids[i]][1] += (dy / dist) * f;
        D[ids[j]][0] -= (dx / dist) * f; D[ids[j]][1] -= (dy / dist) * f;
      }
    }
    for (const e of edges) {
      const [a, b] = [P[e.a], P[e.b]];
      const dx = a[0] - b[0], dy = a[1] - b[1], dist = Math.max(Math.hypot(dx, dy), 1);
      const f = (dist * dist) / k;
      D[e.a][0] -= (dx / dist) * f; D[e.a][1] -= (dy / dist) * f;
      D[e.b][0] += (dx / dist) * f; D[e.b][1] += (dy / dist) * f;
    }
    for (const id of free) {
      D[id][0] -= (P[id][0] - W / 2) * 0.02;   // 輕輕拉向中心，沒有出口的地點才不會飄走
      D[id][1] -= (P[id][1] - H / 2) * 0.02;
      const len = Math.max(Math.hypot(...D[id]), 0.01);
      P[id][0] += (D[id][0] / len) * Math.min(len, temp);
      P[id][1] += (D[id][1] / len) * Math.min(len, temp);
    }
  }
  // 全部都是自動排的：縮放到 W×H 裡（力導向常把一串地點拉得很長，整張圖縮小後字會看不清楚）
  if (free.length === ids.length && ids.length > 1) {
    const xs = ids.map((id) => P[id][0]), ys = ids.map((id) => P[id][1]);
    const [x0, y0] = [Math.min(...xs), Math.min(...ys)];
    const s = Math.min((W - 120) / Math.max(Math.max(...xs) - x0, 1), (H - 80) / Math.max(Math.max(...ys) - y0, 1), 1.5);
    for (const id of ids) P[id] = [60 + (P[id][0] - x0) * s, 40 + (P[id][1] - y0) * s];
  }
  for (const id of free) pos[id] = [Math.round(P[id][0]), Math.round(P[id][1])];
  return pos;
}
