// Guardian front end: the trader's journey on one page. No framework, no build step.
// Everything on screen comes from the backend (/api/*), which reads Delta's live APIs.
// Names from the API (symbols, messages) go into the page with textContent, never as HTML.

const $ = (s, r = document) => r.querySelector(s);
const SVG = "http://www.w3.org/2000/svg";

function h(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k === "style") e.style.cssText = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) e.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return e;
}
function s(tag, attrs = {}, ...kids) {
  const e = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v != null) e.setAttribute(k, v);
  for (const k of kids.flat()) if (k != null) e.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return e;
}

const fmt = {
  n: (x) => (x == null || !isFinite(x) ? "–" : Math.round(x).toLocaleString("en-US")),
  pct: (x, d = 2) => (x == null || !isFinite(x) ? "–" : (x * 100).toFixed(d) + "%"),
  pts: (x) => (x == null || !isFinite(x) ? "–" : (x * 100).toFixed(2) + " pts"),
  usd: (x) => {
    if (x == null || !isFinite(x)) return "–";
    const a = Math.abs(x);
    if (a >= 1e6) return "$" + (x / 1e6).toFixed(2) + "M";
    if (a >= 1e4) return "$" + (x / 1e3).toFixed(1) + "K";
    if (a >= 100) return "$" + Math.round(x).toLocaleString("en-US");
    if (a >= 1) return "$" + x.toFixed(2);
    return "$" + x.toFixed(3);
  },
  compact: (x) => (x >= 1e6 ? x / 1e6 + "M" : x >= 1e3 ? x / 1e3 + "K" : String(x)),
  compactN: (x) => (x >= 1e6 ? (x / 1e6).toFixed(1) + "M" : x >= 1e4 ? (x / 1e3).toFixed(1) + "K" : Math.round(x).toLocaleString("en-US")),
  price: (x) => (x == null ? "–" : Number(x).toLocaleString("en-US", { maximumFractionDigits: 4 })),
  utc: (t) => new Date(t * 1000).toISOString().slice(11, 19),
  mmss: (sec) => {
    sec = Math.max(0, Math.floor(sec));
    return String(Math.floor(sec / 60)).padStart(2, "0") + ":" + String(sec % 60).padStart(2, "0");
  },
};

const PRESETS = [
  { label: "Hourly ETH strangle · 400 copies", o: { u: "ETH", structure: "strangle", side: "sell", size: 100, copies: 400, copy_size: 50, timing: "herd", max_cost_pct: 3, thin: "none", legs: "equal", rest: "slice" } },
  { label: "Strategy goes viral · 2,000 copies", o: { u: "ETH", structure: "strangle", side: "sell", size: 100, copies: 2000, copy_size: 50, timing: "herd", max_cost_pct: 3, thin: "none", legs: "equal", rest: "slice" } },
  { label: "Market maker pulls the calls", o: { u: "ETH", structure: "strangle", side: "sell", size: 100, copies: 400, copy_size: 50, timing: "herd", max_cost_pct: 3, thin: "call", depth_pct: 4, legs: "hedge", rest: "slice" } },
  { label: "BTC straddle buyers · 1,500 copies", o: { u: "BTC", structure: "straddle", side: "buy", size: 50, copies: 1500, copy_size: 60, timing: "herd", max_cost_pct: 1.5, thin: "none", legs: "equal", rest: "slice" } },
  { label: "Quiet minute, on its own", o: { u: "ETH", structure: "strangle", side: "sell", size: 100, copies: 0, copy_size: 50, timing: "now", max_cost_pct: 3, thin: "none", legs: "equal", rest: "slice" } },
];

const state = { result: null, live: null, liveAt: 0, status: null, run: null, runTimer: null, evidence: null, journal: [] };

// ------------------------------------------------------------------ theme
const root = document.documentElement;
function setTheme(t) {
  if (t === "light") root.setAttribute("data-theme", "light");
  else root.removeAttribute("data-theme");
  $("#theme").textContent = t === "light" ? "Dark" : "Light";
  try { localStorage.setItem("guardian-theme", t); } catch (e) {}
  if (state.result) renderCost(state.result);
  if (state.live) renderLiveChart(state.live);
}
$("#theme").addEventListener("click", () => setTheme(root.getAttribute("data-theme") === "light" ? "dark" : "light"));
try { if (localStorage.getItem("guardian-theme") === "light") setTheme("light"); } catch (e) {}

// ------------------------------------------------------------------ form
const form = $("#form");
function radio(name) { const r = form.querySelector(`input[name="${name}"]:checked`); return r ? r.value : null; }
function setRadio(name, v) { const r = form.querySelector(`input[name="${name}"][value="${v}"]`); if (r) r.checked = true; }

function readForm() {
  const thin = radio("thin");
  return {
    u: radio("u"), structure: radio("structure"), side: radio("side"),
    size: +$("#size").value || 1, copies: +$("#copies").value, copy_size: +$("#copy_size").value,
    timing: radio("timing"), max_cost_pct: +$("#max_cost_pct").value,
    rest: radio("rest"), legs: radio("legs"), width_pct: +$("#width_pct").value, expiry: $("#expiry").value || null,
    depth_pct: thin === "none" ? 100 : +$("#depth_pct").value, thin: thin === "none" ? "both" : thin,
  };
}
function writeForm(o) {
  for (const k of ["u", "structure", "side", "timing", "rest", "legs", "thin"]) if (o[k] != null) setRadio(k, o[k]);
  for (const k of ["size", "copies", "copy_size", "max_cost_pct", "depth_pct", "width_pct"]) if (o[k] != null) $("#" + k).value = o[k];
  labels();
}
function labels() {
  $("#size-v").textContent = fmt.n(+$("#size").value);
  $("#copies-v").textContent = fmt.n(+$("#copies").value);
  $("#copy_size-v").textContent = fmt.n(+$("#copy_size").value);
  $("#max_cost_pct-v").textContent = (+$("#max_cost_pct").value).toFixed(1);
  $("#depth_pct-v").textContent = $("#depth_pct").value;
  $("#width_pct-v").textContent = (+$("#width_pct").value).toFixed(1);
  $("#depth-wrap").classList.toggle("hidden", radio("thin") === "none");
  $("#width_pct").disabled = radio("structure") !== "strangle";
  const alone = radio("timing") === "now";  // on its own: no copies, only a herd the tape shows right now
  $("#copies").disabled = alone;
  $("#copy_size").disabled = alone;
}
for (const p of PRESETS) {
  $("#presets").append(h("button", { class: "preset", type: "button", onclick: () => { writeForm(p.o); check(); } }, p.label));
}
form.addEventListener("input", () => { labels(); scheduleCheck(); });
form.addEventListener("change", (e) => { labels(); if (e.target.name === "u") loadExpiries(); scheduleCheck(); });
form.addEventListener("submit", (e) => e.preventDefault());

async function loadExpiries() {
  try {
    const rows = await (await fetch(`/api/expiries?u=${radio("u")}`)).json();
    const sel = $("#expiry"), keep = sel.value;
    sel.replaceChildren(h("option", { value: "" }, "Next daily (12 h+ left)"));
    for (const r of rows) {
      const d = r.code;
      sel.append(h("option", { value: d }, `${d.slice(0, 2)}/${d.slice(2, 4)} 12:00 UTC · ${r.hours_left.toFixed(1)} h left`));
    }
    sel.value = [...sel.options].some((o) => o.value === keep) ? keep : "";
  } catch (e) {}
}

// ------------------------------------------------------------------ check (decide on live data)
let checkTimer = null, checkSeq = 0;
function scheduleCheck() { clearTimeout(checkTimer); checkTimer = setTimeout(check, 350); }
async function check() {
  clearTimeout(checkTimer);
  const seq = ++checkSeq;
  for (const id of ["#sees", "#decision", "#value"]) $(id).classList.add("loading");
  try {
    const r = await fetch("/api/check", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(readForm()) });
    const data = await r.json();
    if (seq !== checkSeq) return;
    if (!r.ok) throw new Error(data.detail || r.statusText);
    state.result = data;
    renderResult(data);
  } catch (e) {
    if (seq === checkSeq) $("#verdict").replaceChildren(h("div", { class: "empty" }, "Could not read Delta's books just now (" + e.message + "). Retrying…"));
    setTimeout(scheduleCheck, 4000);
  } finally {
    if (seq === checkSeq) for (const id of ["#sees", "#decision", "#value"]) $(id).classList.remove("loading");
  }
}

function renderResult(r) {
  renderTiles();
  renderCost(r);
  renderLegs(r);
  renderDecision(r);
  renderValue(r);
}

// ------------------------------------------------------------------ tiles
function tile(label, value, note) {
  return h("div", { class: "tile" }, h("div", { class: "label" }, label), h("div", { class: "value" }, value), note ? h("div", { class: "note" }, note) : null);
}
function renderTiles() {
  const r = state.result, L = state.live;
  const tiles = [];
  const fireIn = L ? L.next_top - (L.now + (performance.now() - state.liveAt) / 1000) : null;
  if (r && r.order.timing === "herd") {
    tiles.push(tile("Herd fires at", r.detected.fire_at.slice(11, 16) + " UTC", fireIn != null ? "in " + fmt.mmss(fireIn) + " · the top of the hour" : ""));
  } else {
    const herds = r ? r.detected.live_herds_on_legs.length : 0;
    tiles.push(tile("Herd on these legs now", herds ? `${herds} burst${herds > 1 ? "s" : ""}` : "none", "seen on Delta's tape in the last 10 s"));
  }
  tiles.push(tile("Option trades, last 10 s", L ? fmt.n(L.last10) : "–", L ? (L.warming_up ? "typical: measuring (10 min)" : `a typical 10 s: ${fmt.n(L.typical10)}`) : ""));
  if (r) {
    const n = r.numbers;
    tiles.push(tile("Crowd on this order", fmt.n(n.crowd), `contracts per leg · ${fmt.n(n.members)} order${n.members === 1 ? "" : "s"}`));
    tiles.push(tile("Cost if sent at once", n.over_book ? "off the book" : fmt.pct(n.cost_p50),
      n.over_book ? "more than the visible book holds" : `P10-P90 ${fmt.pct(n.cost_p10)}-${fmt.pct(n.cost_p90)} · last copies ${fmt.pct(n.last_member)}`));
  }
  $("#tiles").replaceChildren(...tiles);
}

// ------------------------------------------------------------------ charts: shared bits
const tip = $("#tooltip");
function showTip(evt, title, rows) {
  tip.replaceChildren(h("div", { class: "tt-title" }, title),
    ...rows.map(([key, label, value]) => h("div", { class: "tt-row" },
      h("span", {}, key ? h("i", { class: key.dash ? "key-dash" : "key-line", style: key.dash ? "" : `background:${key.color}` }) : null, label),
      h("b", {}, value))));
  tip.hidden = false;
  const x = Math.min(evt.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
  const y = Math.min(evt.clientY + 14, window.innerHeight - tip.offsetHeight - 8);
  tip.style.left = x + "px";
  tip.style.top = y + "px";
}
function hideTip() { tip.hidden = true; }
function niceStep(range, target = 5) {
  const raw = range / target, mag = Math.pow(10, Math.floor(Math.log10(raw)));
  for (const m of [1, 2, 2.5, 5, 10]) if (raw <= m * mag) return m * mag;
  return 10 * mag;
}
function path(points) { return points.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + "," + p[1].toFixed(1)).join(""); }
function legend(el, items) {
  el.replaceChildren(...items.map((it) => h("span", {},
    h("i", { class: it.kind === "band" ? "key-band" : it.kind === "dash" ? "key-dash" : "key-line", style: it.kind === "line" ? `background:${it.color}` : "" }), it.label)));
}

// ------------------------------------------------------------------ chart: cost vs crowd size
function renderCost(r) {
  const box = $("#cost-chart");
  const n = r.numbers, L = n.limit, Q = n.crowd, cap = n.capacity;
  const pts = r.curve.filter((p) => !p.over && p.q >= 10 && p.p50 != null);
  if (!pts.length) { box.replaceChildren(h("div", { class: "empty" }, "No two-sided book to price.")); return; }
  const xmax = Math.min(1e6, Math.max(1e5, Q * 4, (cap || 0) * 4));
  const data = pts.filter((p) => p.q <= xmax);
  const atQ = r.curve.find((p) => p.q === Q);
  const want = Math.max(L * 2, (atQ && atQ.p90 != null ? atQ.p90 : 0) * 1.25, (n.base || 0) * 2, 0.01);
  // never cut below the limit line or this crowd's own point, never taller than the data needs (or 60%)
  const ymax = Math.max(Math.min(want, Math.max(...data.map((p) => p.p90)) * 1.05, 0.6), L * 1.15,
    atQ && atQ.p50 != null && atQ.p50 < 0.6 ? atQ.p50 * 1.1 : 0);
  const step = niceStep(ymax, 5), yTop = Math.ceil(ymax / step) * step;
  const W = 640, H = 290, m = { l: 46, r: 92, t: 22, b: 34 };
  const X = (q) => m.l + (Math.log10(q) - 1) / (Math.log10(xmax) - 1) * (W - m.l - m.r);
  const Y = (v) => H - m.b - Math.min(v, yTop * 1.02) / yTop * (H - m.t - m.b);
  const css = getComputedStyle(root);
  const c1 = css.getPropertyValue("--series-1").trim(), c2 = css.getPropertyValue("--series-2").trim();
  const svg = s("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Predicted cost vs crowd size" });
  const clipId = "clip-cost";
  svg.append(s("defs", {}, s("clipPath", { id: clipId }, s("rect", { x: m.l, y: m.t - 4, width: W - m.l - m.r, height: H - m.t - m.b + 4 }))));
  const grid = s("g", { class: "grid" });
  for (let v = 0; v <= yTop + 1e-9; v += step) {
    grid.append(s("line", { x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v) }));
    svg.append(s("g", { class: "tick" }, s("text", { x: m.l - 6, y: Y(v) + 4, "text-anchor": "end" }, (v * 100).toFixed(step < 0.01 ? 1 : 0) + "%")));
  }
  svg.prepend(grid);
  for (let e = 1; e <= Math.log10(xmax) + 1e-9; e++) {
    const q = Math.pow(10, e);
    svg.append(s("g", { class: "tick" }, s("text", { x: X(q), y: H - m.b + 16, "text-anchor": "middle" }, fmt.compact(q))));
  }
  svg.append(s("line", { class: "axis", x1: m.l, x2: W - m.r, y1: H - m.b, y2: H - m.b }));
  svg.append(s("text", { x: (m.l + W - m.r) / 2, y: H - 3, "text-anchor": "middle" }, "crowd, contracts per leg (log scale)"));
  const plot = s("g", { "clip-path": `url(#${clipId})` });
  const band = data.map((p) => [X(p.q), Y(p.p90)]).concat(data.slice().reverse().map((p) => [X(p.q), Y(p.p10)]));
  plot.append(s("path", { d: path(band) + "Z", style: "fill: var(--series-1-wash)" }));
  plot.append(s("path", { d: path(data.filter((p) => p.walk != null).map((p) => [X(p.q), Y(p.walk)])), fill: "none", style: `stroke:${c2};stroke-width:2;stroke-linejoin:round;stroke-linecap:round` }));
  plot.append(s("path", { d: path(data.map((p) => [X(p.q), Y(p.p50)])), fill: "none", style: `stroke:${c1};stroke-width:2;stroke-linejoin:round;stroke-linecap:round` }));
  svg.append(plot);
  // references: the limit, this crowd, capacity
  svg.append(s("line", { class: "ref", x1: m.l, x2: W - m.r, y1: Y(L), y2: Y(L) }));
  svg.append(s("text", { class: "ref-label", x: W - m.r + 6, y: Y(L) + 4 }, "limit " + fmt.pct(L)));
  if (Q >= 10 && Q <= xmax) {
    svg.append(s("line", { class: "ref", x1: X(Q), x2: X(Q), y1: m.t, y2: H - m.b }));
    svg.append(s("text", { class: "ref-label", x: X(Q), y: m.t - 8, "text-anchor": X(Q) > W - m.r - 60 ? "end" : "middle" }, "this crowd " + fmt.n(Q)));
    if (atQ && atQ.p50 != null && atQ.p50 <= yTop) {
      svg.append(s("circle", { cx: X(Q), cy: Y(atQ.p50), r: 5, style: `fill:${c1};stroke:var(--surface);stroke-width:2` }));
      svg.append(s("text", { x: X(Q) + 8, y: Y(atQ.p50) - 8, class: "ref-label" }, fmt.pct(atQ.p50)));
    }
  }
  if (cap >= 10 && cap <= xmax && Math.abs(Math.log10(cap) - Math.log10(Math.max(Q, 1))) > 0.08) {
    svg.append(s("line", { class: "ref", x1: X(cap), x2: X(cap), y1: m.t + 14, y2: H - m.b }));
    svg.append(s("text", { x: X(cap) + (X(cap) < X(Q) ? -4 : 4), y: m.t + 10, "text-anchor": X(cap) < X(Q) ? "end" : "start" }, "capacity " + fmt.n(cap)));
  }
  // hover: crosshair snaps to the nearest computed crowd size
  const cross = s("line", { class: "crosshair", y1: m.t, y2: H - m.b, visibility: "hidden" });
  const hit = s("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: "transparent", tabindex: 0 });
  svg.append(cross, hit);
  const nearest = (q) => data.reduce((a, b) => (Math.abs(Math.log10(b.q / q)) < Math.abs(Math.log10(a.q / q)) ? b : a));
  const show = (evt, p) => {
    cross.setAttribute("x1", X(p.q)); cross.setAttribute("x2", X(p.q)); cross.setAttribute("visibility", "visible");
    showTip(evt, `${fmt.n(p.q)} contracts per leg at once`, [
      [{ color: c1 }, "Model P50", fmt.pct(p.p50)], [null, "P10-P90", `${fmt.pct(p.p10)}-${fmt.pct(p.p90)}`],
      [{ color: c2 }, "Book walk, no AI", fmt.pct(p.walk)]]);
  };
  hit.addEventListener("pointermove", (evt) => {
    const rect = svg.getBoundingClientRect(), vx = (evt.clientX - rect.left) * W / rect.width;
    const q = Math.pow(10, 1 + (vx - m.l) / (W - m.l - m.r) * (Math.log10(xmax) - 1));
    show(evt, nearest(q));
  });
  hit.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); hideTip(); });
  hit.addEventListener("focus", (evt) => { const p = nearest(Q); const rc = hit.getBoundingClientRect(); show({ clientX: rc.left + rc.width / 2, clientY: rc.top }, p); });
  hit.addEventListener("blur", hideTip);
  box.replaceChildren(svg);
  legend($("#cost-legend"), [{ kind: "band", label: "Model P10-P90" }, { kind: "line", color: c1, label: "Model P50" },
    { kind: "line", color: c2, label: "Walking today's book (no AI)" }, { kind: "dash", label: "your limit, this crowd, capacity" }]);
  $("#cost-sub").textContent = `${r.legs.map((l) => l.symbol).join(" + ")} · cost vs fair price, % of premium · firing ${r.order.timing === "herd" ? "at the top of the hour" : "now"}`;
  const rows = [10, 100, 1000, 5000, 10000, 20000, 50000, 100000, 200000].filter((q) => q <= xmax).map((q) => nearest(q));
  if (atQ && !rows.includes(atQ) && !atQ.over) rows.push(atQ);
  rows.sort((a, b) => a.q - b.q);
  $("#cost-table").replaceChildren(h("table", { class: "data" },
    h("thead", {}, h("tr", {}, h("th", {}, "Crowd (contracts/leg)"), h("th", {}, "P10"), h("th", {}, "P50"), h("th", {}, "P90"), h("th", {}, "Book walk"))),
    h("tbody", {}, rows.map((p) => h("tr", {}, h("td", {}, fmt.n(p.q)), h("td", {}, fmt.pct(p.p10)), h("td", {}, fmt.pct(p.p50)), h("td", {}, fmt.pct(p.p90)), h("td", {}, fmt.pct(p.walk)))))));
}

// ------------------------------------------------------------------ chart: live trades per second
let liveHover = null;
function renderLiveChart(L) {
  const box = $("#live-chart");
  const ser = L.series || [];
  const W = 460, H = 200, m = { l: 34, r: 12, t: 12, b: 30 };
  const span = 180;
  const ymaxRaw = Math.max(4, ...ser.map((p) => Math.max(p.BTC, p.ETH)));
  const step = niceStep(ymaxRaw, 4), yTop = Math.ceil(ymaxRaw / step) * step;
  const X = (sec) => m.l + (sec + span) / span * (W - m.l - m.r);
  const Y = (v) => H - m.b - v / yTop * (H - m.t - m.b);
  const css = getComputedStyle(root);
  const c1 = css.getPropertyValue("--series-1").trim(), c2 = css.getPropertyValue("--series-2").trim();
  const svg = s("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Option trades per second, last 3 minutes" });
  const grid = s("g", { class: "grid" });
  for (let v = 0; v <= yTop + 1e-9; v += step) {
    grid.append(s("line", { x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v) }));
    svg.append(s("g", { class: "tick" }, s("text", { x: m.l - 6, y: Y(v) + 4, "text-anchor": "end" }, String(v))));
  }
  svg.prepend(grid);
  for (const sec of [-180, -120, -60, 0]) svg.append(s("g", { class: "tick" }, s("text", { x: X(sec), y: H - m.b + 15, "text-anchor": sec === 0 ? "end" : "middle" }, sec === 0 ? "now" : `${sec} s`)));
  svg.append(s("line", { class: "axis", x1: m.l, x2: W - m.r, y1: H - m.b, y2: H - m.b }));
  const nowS = Math.floor(L.now);  // the series counts whole exchange seconds back from this one
  for (const p of ser) {
    if ((nowS + p.s) % 3600 === 0) {
      svg.append(s("line", { class: "ref", x1: X(p.s), x2: X(p.s), y1: m.t, y2: H - m.b }));
      svg.append(s("text", { class: "ref-label", x: X(p.s) + 4, y: m.t + 10 }, fmt.utc(nowS + p.s).slice(0, 5) + " top of the hour"));
    }
  }
  for (const [key, col] of [["ETH", c2], ["BTC", c1]]) {
    svg.append(s("path", { d: path(ser.map((p) => [X(p.s), Y(p[key])])), fill: "none", style: `stroke:${col};stroke-width:2;stroke-linejoin:round;stroke-linecap:round` }));
  }
  const cross = s("line", { class: "crosshair", y1: m.t, y2: H - m.b, visibility: "hidden" });
  const hit = s("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: "transparent" });
  svg.append(cross, hit);
  const show = (evt) => {
    const rect = svg.getBoundingClientRect(), vx = (evt.clientX - rect.left) * W / rect.width;
    const sec = Math.round((vx - m.l) / (W - m.l - m.r) * span - span);
    const p = ser.find((x) => x.s === sec) || ser[ser.length - 1];
    if (!p) return;
    cross.setAttribute("x1", X(p.s)); cross.setAttribute("x2", X(p.s)); cross.setAttribute("visibility", "visible");
    showTip(evt, fmt.utc(nowS + p.s) + " UTC", [[{ color: c1 }, "BTC options", String(p.BTC)], [{ color: c2 }, "ETH options", String(p.ETH)]]);
  };
  hit.addEventListener("pointermove", (evt) => { liveHover = evt; show(evt); });
  hit.addEventListener("pointerleave", () => { liveHover = null; cross.setAttribute("visibility", "hidden"); hideTip(); });
  box.replaceChildren(svg);
  if (liveHover) show(liveHover);
  legend($("#live-legend"), [{ kind: "line", color: c1, label: "BTC options" }, { kind: "line", color: c2, label: "ETH options" }]);
}

function renderLive(L) {
  renderLiveChart(L);
  $("#live-sub").textContent = `Trades per second, expiries ${L.expiries.map((e) => e.slice(0, 2) + "/" + e.slice(2, 4)).join(" and ")}, ${L.options_watched} options within 3% of spot · ${L.mode === "websocket" ? "Delta WebSocket" : "Delta REST (polled)"}`;
  const items = (L.bursts || []).slice(0, 12).map((b) => h("li", {},
    h("span", {}, h("b", {}, b.utc), " ", b.sym, " ", h("span", { class: `tag ${b.side}` }, b.side)),
    h("span", { class: "num", title: `${b.orders} ${b.exact ? "separate taker orders" : "trades"}, ${fmt.n(b.contracts)} contracts, within ${b.seconds.toFixed(1)} s` },
      `${b.orders} ${b.exact ? "orders" : "trades"} · ${fmt.compactN(b.contracts)} · ${b.seconds.toFixed(1)} s`)));
  $("#herds").replaceChildren(...(items.length ? items : [h("li", { class: "muted" }, "None in the last hour yet. They cluster in the first seconds after each hour.")]));
  renderTiles();
  renderFacts();
}

// ------------------------------------------------------------------ legs
function renderLegs(r) {
  const n = r.numbers, Q = n.crowd;
  $("#legs").replaceChildren(...r.legs.map((l, i) => {
    const capL = n.capacity_legs[i] || 0;
    const use = capL ? Q / capL : Infinity;
    const cls = use > 1 ? "bad" : use > 0.8 ? "warn" : "";
    const lim = l.limit_price;
    return h("div", { class: "leg" },
      h("div", { class: "sym" }, l.symbol, h("span", { class: "muted small" }, `  · ${l.cp === "C" ? "call" : "put"}, delta ${l.delta != null ? (+l.delta).toFixed(2) : "–"}${l.iv ? ", IV " + (l.iv * 100).toFixed(0) + "%" : ""}`)),
      h("div", { class: "quote num" }, `bid ${fmt.price(l.bid)} (${fmt.n(l.bid_size)}) · ask ${fmt.price(l.ask)} (${fmt.n(l.ask_size)}) · fair ${fmt.price(l.mid)}` +
        (lim != null ? ` · your limit ${r.order.side === "sell" ? "≥" : "≤"} ${fmt.price(+lim.toFixed(4))}` : "")),
      h("div", { class: "meter " + cls, role: "meter", "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": Math.min(100, Math.round(use * 100)), "aria-label": "crowd vs book inside your limit" },
        h("i", { style: `width:${Math.min(100, use * 100)}%` })),
      h("div", { class: "meter-note" }, h("span", {}, `Inside your limit: ${fmt.n(capL)} contracts`),
        h("b", {}, isFinite(use) ? `crowd = ${Math.round(use * 100)}% of it` : "nothing inside your limit")));
  }));
}

// ------------------------------------------------------------------ decision
const ICONS = {
  PLACE: "M5 12.5l4.5 4.5L19 7.5",
  RESIZE: "M4 7h16M4 12h10M4 17h5",
  HEDGE: "M7 7h11l-3-3M17 17H6l3 3",
  BLOCK: "M6 6l12 12M18 6L6 18",
};
function badge(d) {
  return h("span", { class: "badge " + d }, (() => {
    const svg = s("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, s("path", { d: ICONS[d], fill: "none", stroke: "currentColor", "stroke-width": 2.6, "stroke-linecap": "round", "stroke-linejoin": "round" }));
    return svg;
  })(), d);
}
function renderDecision(r) {
  const n = r.numbers;
  const sub = `${r.order.side === "sell" ? "Sell" : "Buy"} ${r.order.u} ${r.order.structure}, ${fmt.n(r.order.size)} per leg · crowd ${fmt.n(n.crowd)} · limit ${fmt.pct(n.limit)} · ${r.legs.map((l) => l.symbol).join(" + ")}`;
  $("#verdict").className = "";
  $("#verdict").replaceChildren(h("div", { class: "verdict" }, badge(r.decision), h("div", {}, h("h3", {}, r.headline), h("div", { class: "sub" }, sub))));
  $("#why").replaceChildren(...r.why.map((w) => h("li", {}, w)));
  $("#decided-at").textContent = "decided on Delta's live books at " + fmt.utc(r.taken_at) + " UTC";
  const rows = r.actions.map((a) => {
    if (a.kind === "order") {
      const lim = a.limit_price != null ? `${a.side === "sell" ? "≥" : "≤"} ${fmt.price(+a.limit_price.toFixed(4))} (${fmt.pct(a.allow_pct)} from fair)` : "–";
      return h("tr", {}, h("td", {}, a.at_s === 0 ? "now" : `+${a.at_s} s`), h("td", {}, h("span", { class: `tag ${a.side}` }, a.side)),
        h("td", { class: "r" }, fmt.n(a.size)), h("td", {}, a.symbol), h("td", {}, lim));
    }
    if (a.kind === "hedge") return h("tr", {}, h("td", {}, "after fills"), h("td", {}, h("span", { class: "tag hedge" }, a.side)), h("td", { class: "r" }, "~" + fmt.n(a.size)),
      h("td", {}, a.symbol), h("td", { class: "muted" }, "flattens the unmatched delta; sized on the real fills"));
    if (a.kind === "iceberg") {
      const lim = `${a.side === "sell" ? "≥" : "≤"} ${fmt.price(+a.limit_price.toFixed(4))} (${fmt.pct(a.allow_pct)} from fair) · rests, post-only, pays no spread`;
      return h("tr", {}, h("td", {}, `now → +${a.window_s} s`), h("td", {}, h("span", { class: "tag iceberg" }, `${a.side} · iceberg`)),
        h("td", { class: "r" }, `${fmt.n(a.size)} (${fmt.n(a.tip)} shown)`), h("td", {}, a.symbol), h("td", {}, lim));
    }
    if (a.kind === "cancel") return h("tr", {}, h("td", {}, "–"), h("td", {}, h("span", { class: "tag cancel" }, "not sent")), h("td", { class: "r" }, fmt.n(a.size)),
      h("td", {}, a.symbol), h("td", { class: "muted" }, "over capacity inside your limit"));
    return h("tr", {}, h("td", { colspan: 5 }, a.text));
  });
  $("#plan").replaceChildren(h("h4", {}, "Plan: what Guardian will send through Delta's API"),
    h("div", { class: "scroll-x" }, h("table", { class: "plan-table" }, h("thead", {}, h("tr", {}, h("th", {}, "When"), h("th", {}, "Side"), h("th", { style: "text-align:right" }, "Contracts"), h("th", {}, "Contract"), h("th", {}, "Price limit"))),
      h("tbody", {}, rows))),
    r.decision === "BLOCK" ? null : h("div", { class: "hint" }, r.actions.some((a) => a.kind === "iceberg")
      ? "Every option order is a limit order inside the trader's limit: clips are immediate or cancel; iceberg tips rest post-only (they never cross the spread) and whatever hasn't filled after the window is cancelled. No copy ever pays more than the trader allowed."
      : "Every option order is a limit order, immediate or cancel: it fills inside the limit or not at all, so no copy ever pays more than the trader allowed."));
  const c = r.model.check || {};
  $("#model-note").textContent = `How it decided: ${r.model.name}, trained on ${r.model.trained_on}. On held-out data (${r.model.test || "later hours"}), ` +
    `the P10-P90 range held ${fmt.pct(c.coverage_p10_p90, 0)} of real costs and its P50 error was ${c.mae_model_p50 != null ? c.mae_model_p50.toFixed(3) : "–"} points vs ` +
    `${c.mae_baseline_walk_now != null ? c.mae_baseline_walk_now.toFixed(3) : "–"} for walking the book. The model only prices; fixed, auditable rules decide what is sent.`;
  const mode = state.status && state.status.mode;
  const send = $("#send");
  send.textContent = r.decision === "BLOCK" ? "Log the block (nothing is sent)" : mode === "testnet" ? "Send with Guardian → Delta testnet" : "Run Guardian (simulation, no key)";
  send.className = "btn wide " + (r.decision === "BLOCK" ? "" : r.order.side === "sell" ? "sell" : "buy");
}

// ------------------------------------------------------------------ value for Delta
function renderValue(r) {
  const v = r.value, n = r.numbers;
  if (!v || v.premium_per_contract_usd == null) { $("#value-tiles").replaceChildren(); $("#story").replaceChildren(); return; }
  const per = Math.max(1, +$("#firings").value || 24), month = per * 30;
  const tiles = [
    tile("Premium the crowd trades, this firing", fmt.usd(v.crowd_premium_usd), `${fmt.n(n.crowd)} contracts per leg × ${fmt.usd(v.premium_per_contract_usd)}`),
    tile("The herd's extra cost, sent at once", fmt.usd(v.herd_extra_usd), n.over_book ? "the book can't even hold it" :
      `on top of the spread: ${fmt.pct(n.cost_p50)} vs fair price in total, ${fmt.pct(v.first_copy)} for one order alone`),
  ];
  if (r.decision === "BLOCK") tiles.push(tile("Herd cost avoided", fmt.usd(v.avoided_usd), "nothing sent into a crowd over capacity"));
  else if (r.decision === "PLACE") tiles.push(tile("Kept by subscribers", "same price", "the book takes the crowd: every copy gets the average price"));
  else tiles.push(tile("Kept by subscribers with Guardian", fmt.usd(v.saved_usd), `${fmt.usd((v.saved_usd || 0) * month)} a month at ${per} firings a day`));
  if (r.decision === "BLOCK") tiles.push(tile("Delta's fees with the strategy capped", fmt.usd(v.fees_at_capacity_usd), `per firing at capacity · ${fmt.usd(v.fees_at_capacity_usd * month)} a month`));
  else tiles.push(tile("Delta's fees on this firing", fmt.usd(v.fees_usd), `${fmt.usd(v.fees_usd * month)} a month · ${fmt.usd(v.fee_per_contract_usd)} per contract pair`));
  $("#value-tiles").replaceChildren(...tiles);
  const gap = n.last_member != null && v.first_copy != null && isFinite(n.last_member) ? n.last_member - v.first_copy : null;
  const capCopies = v.capacity_copies;
  const story = [
    h("li", {}, h("b", {}, "Retention: live results that match the backtest"),
      r.decision === "PLACE" ? `This book takes the whole crowd inside the limit. Guardian's job here is fairness: every copy gets the parent's average price.`
        : r.decision === "BLOCK" ? `Sent at once, this firing would cost the crowd about ${fmt.usd(v.herd_extra_usd)} more than trading alone. Skipping it keeps that with the subscribers, the people whose fees Delta wants next month too.`
          : `Sending in clips keeps about ${fmt.usd(v.saved_usd)} with the subscribers at this firing, ${fmt.usd((v.saved_usd || 0) * month)} a month for this one strategy. Subscribers who keep their returns keep subscribing.`),
    h("li", {}, h("b", {}, "Fairness: no queue position tax"),
      gap != null && gap > 0.0005 ? `All at once, the last copies pay ${fmt.pct(n.last_member)} vs ${fmt.pct(v.first_copy)} for the first: ${fmt.pts(gap)} more for the same trade, decided by who reached the book first. ` +
        (r.decision === "BLOCK" ? "Guardian sends nothing rather than let the last copies pay that." : "With Guardian every copy gets the same share at the same limit.")
        : `At this size the book barely moves, so first and last copies pay about the same.`),
    h("li", {}, h("b", {}, "Volume: capacity Delta can sell"),
      `Inside a ${fmt.pct(n.limit)} limit the book takes ${fmt.n(v.capacity)} contracts per leg at a time: about ${fmt.n(capCopies)} copies of ${fmt.n(v.copy_size)} contracts per clip, ${fmt.n(capCopies * 5)} across Guardian's five clips. ` +
      (r.decision === "BLOCK"
        ? `Capping the strategy there (a waitlist for the rest) still earns Delta ${fmt.usd(v.fees_at_capacity_usd)} a firing, ${fmt.usd(v.fees_at_capacity_usd * month)} a month, without burning the subscribers.`
        : `Delta can list and promote strategies up to that capacity instead of overfilling one, and keeps its fee on every contract sent: ${fmt.usd(v.fees_usd)} this firing, ${fmt.usd(v.fees_usd * month)} a month at ${per} firings a day.`)),
    h("li", {}, h("b", {}, "Shippable: no new infrastructure"),
      "Guardian runs on Delta's public market data and standard order API (limit, immediate-or-cancel, perpetual hedge). Delta's copy engine already sends these orders; Guardian decides their size and timing."),
  ];
  $("#story").replaceChildren(...story);
}
$("#firings").addEventListener("input", () => state.result && renderValue(state.result));

// ------------------------------------------------------------------ evidence
function renderFacts() {
  const ev = state.evidence, L = state.live;
  const items = [];
  if (ev && ev.real_herds && ev.real_herds.tops_of_hour) {
    const rh = ev.real_herds;
    items.push(h("li", {}, "On Delta's recorded trade tape (Nov 2026), same-trade bursts hit ", h("b", {}, fmt.pct(rh.share_of_tops_of_hour_with_a_burst, 0)),
      ` of tops of the hour vs `, h("b", {}, fmt.pct(rh.share_of_control_minutes_with_a_burst, 0)), ` of ordinary minutes (${rh.tops_of_hour} hours).`));
    items.push(h("li", {}, "Two-leg herds (a call burst and a put burst together): ", h("b", {}, rh.two_leg_herds_per_top_of_hour.toFixed(1)), " per top of the hour vs ",
      h("b", {}, rh.two_leg_herds_per_control_minute.toFixed(2)), " per ordinary minute."));
    const b = rh.biggest_two_leg;
    if (b) items.push(h("li", {}, `Biggest: ${b[0]} UTC, ${b[1].orders[0]} + ${b[1].orders[1]} separate ${b[1].side} orders on ${b[1].call} and ${b[1].put} within ${(b[1].to_s - b[1].from_s).toFixed(1)} s, in small lots: a copy engine at work.`));
  }
  if (ev && ev.impact && ev.impact.all) {
    const a = ev.impact.all;
    items.push(h("li", {}, "Impact model, checked on held-out later data: the P10-P90 range held ", h("b", {}, fmt.pct(a.coverage_p10_p90, 0)),
      ` of real costs (target 80%), and its typical error was ${a.mae_model_p50.toFixed(3)} vs ${a.mae_baseline_walk_now.toFixed(3)} points for walking the book.`));
  }
  if (L) items.push(h("li", {}, `Live since this server started: ${L.tops_watched} top${L.tops_watched === 1 ? "" : "s"} of the hour watched, `, h("b", {}, String(L.tops_with_herd)),
    ` with a herd. Herds seen in the last hour: ${L.bursts.length}.`));
  $("#facts").replaceChildren(...items);
}

// ------------------------------------------------------------------ run (act on Delta)
$("#arm").addEventListener("click", async () => {
  const btn = $("#arm");
  btn.disabled = true;
  try {
    const r = await fetch("/api/arm", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...readForm(), timing: "herd" }) });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || r.statusText);
    setRadio("timing", "herd"); labels();
    state.run = data.run;
    renderRun(data.run);
    $("#action").scrollIntoView({ behavior: "smooth", block: "start" });
    pollRun(data.run.id);
  } catch (e) {
    $("#send-note").textContent = "Not armed: " + e.message;
    btn.disabled = false;
  }
});
$("#send").addEventListener("click", async () => {
  const btn = $("#send");
  btn.disabled = true;
  try {
    const r = await fetch("/api/execute", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(readForm()) });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || r.statusText);
    state.result = data.result;
    renderResult(data.result);
    state.run = data.run;
    renderRun(data.run);
    $("#action").scrollIntoView({ behavior: "smooth", block: "start" });
    pollRun(data.run.id);
  } catch (e) {
    $("#send-note").textContent = "Not sent: " + e.message;
    btn.disabled = false;
  }
});
function pollRun(id) {
  clearTimeout(state.runTimer);
  state.runTimer = setTimeout(async () => {
    try {
      const run = await (await fetch("/api/run/" + id)).json();
      state.run = run;
      renderRun(run);
      if (run.state === "running" || run.state === "armed") return pollRun(id);
      $("#send").disabled = false;
      $("#arm").disabled = false;
      loadAccount(); loadJournal();
    } catch (e) { pollRun(id); }
  }, 500);
}
function renderRun(run) {
  const L = state.live, nowS = L ? L.now + (performance.now() - state.liveAt) / 1000 : null;
  $("#run-state").textContent = run.state === "armed" && run.fire_at && nowS
    ? `armed · fires in ${fmt.mmss(Date.parse(run.fire_at) / 1000 - nowS)}`
    : run.state === "running" ? `running · ${run.elapsed.toFixed(0)} s` : run.state === "done" ? "done" : "stopped";
  $("#mode-banner").replaceChildren(h("div", { class: "mode-banner " + run.mode },
    run.mode === "testnet" ? "Real orders on Delta's testnet (demo money), signed with the team's own API key."
      : "Simulation: no testnet key is set on this server, so Guardian walks Delta India's live book instead of sending. Set DELTA_TESTNET_KEY and DELTA_TESTNET_SECRET to send real testnet orders."));
  const ev = $("#events"), atEnd = ev.scrollTop + ev.clientHeight >= ev.scrollHeight - 30;
  ev.replaceChildren(...run.events.map((e) => h("li", { class: e.kind }, h("span", { class: "t" }, e.utc), h("span", {}, e.text))));
  if (atEnd || run.state !== "running") ev.scrollTop = ev.scrollHeight;
  const calls = run.calls || [];
  $("#calls").replaceChildren(...(calls.length ? calls.map((c) => h("pre", { class: "call" },
    `${c.method} ${c.path} · ${c.host}\n${JSON.stringify(c.body)}` + (c.response ? `\n→ ${JSON.stringify(c.response)}` : ""))) :
    [h("div", { class: "muted small" }, "None yet.")]));
  const f = Object.values(run.fills || {});
  if (f.length || run.hedge) {
    const rows = f.map((x) => h("tr", {}, h("td", {}, x.venue), h("td", {}, fmt.n(x.asked)), h("td", {}, fmt.n(x.filled)), h("td", {}, x.avg != null ? fmt.price(+x.avg.toFixed(4)) : "–"), h("td", {}, x.slip != null ? fmt.pct(x.slip) : "–")));
    if (run.hedge) rows.push(h("tr", {}, h("td", {}, run.hedge.symbol + " (hedge)"), h("td", {}, `${run.hedge.side} ${fmt.n(run.hedge.size)}`), h("td", {}, fmt.n(run.hedge.filled)), h("td", {}, run.hedge.avg != null ? fmt.price(run.hedge.avg) : "–"), h("td", {}, "–")));
    $("#fills").replaceChildren(h("div", { class: "scroll-x" }, h("table", { class: "data" }, h("thead", {}, h("tr", {}, h("th", {}, "Contract"), h("th", {}, "Sent"), h("th", {}, "Filled"), h("th", {}, "Avg price"), h("th", {}, "From fair"))), h("tbody", {}, rows))));
  } else if (run.state === "done" || run.state === "error") {
    $("#fills").replaceChildren(h("div", { class: "empty" }, run.decision === "BLOCK" ? "Blocked: no order was sent." : "No fills."));
  } else {
    $("#fills").replaceChildren(h("div", { class: "empty" }, run.state === "armed" ? "Armed: nothing sent yet." : "Sending…"));
  }
  $("#brief").replaceChildren(...(run.brief ? run.brief.map((b) => h("li", {}, b)) : [h("li", { class: "muted" },
    run.state === "armed" ? "Waiting for the top of the hour. Watch the live trades chart: the herd shows up there too." :
      run.state === "running" ? "Guardian is working…" : run.error || "")]));
}

// ------------------------------------------------------------------ account and journal
async function loadAccount() {
  try {
    const a = await (await fetch("/api/account")).json();
    if (a.mode !== "testnet") { $("#account").replaceChildren(h("div", { class: "empty" }, "Simulation mode: no testnet account connected.")); $("#close-all").disabled = true; return; }
    $("#close-all").disabled = false;
    const parts = [];
    if (a.error) parts.push(h("div", { class: "empty" }, "Testnet account: " + a.error));
    const bal = (a.balances || []).map((b) => `${b.asset} ${fmt.price(+(+b.balance).toFixed(2))}`).join(" · ");
    parts.push(h("div", { class: "small muted" }, (bal ? "Balance: " + bal : "") + (a.open_orders ? ` · ${a.open_orders} open orders` : "")));
    parts.push(a.positions && a.positions.length ? h("table", { class: "data pos-table" }, h("thead", {}, h("tr", {}, h("th", {}, "Position"), h("th", {}, "Size"), h("th", {}, "Entry"), h("th", {}, "Unrealised PnL"))),
      h("tbody", {}, a.positions.map((p) => h("tr", {}, h("td", {}, p.symbol || p.product_id), h("td", { class: +p.size > 0 ? "long" : "short" }, String(p.size)), h("td", {}, fmt.price(p.entry)), h("td", {}, p.upnl != null ? fmt.price(+(+p.upnl).toFixed(4)) : "–")))))
      : h("div", { class: "empty" }, "No open positions."));
    $("#account").replaceChildren(...parts);
  } catch (e) {}
}
$("#close-all").addEventListener("click", async () => {
  $("#close-all").disabled = true;
  try { await fetch("/api/close_all", { method: "POST" }); } finally { setTimeout(loadAccount, 1500); }
});
async function loadJournal() {
  try {
    const j = await (await fetch("/api/journal")).json();
    if (!j.length) return;
    $("#journal-table").replaceChildren(h("div", { class: "scroll-x" }, h("table", { class: "data" },
      h("thead", {}, h("tr", {}, h("th", {}, "UTC"), h("th", {}, "Order"), h("th", {}, "Crowd"), h("th", {}, "Decision"), h("th", {}, "Filled"), h("th", {}, "Hedge"), h("th", {}, "Where"))),
      h("tbody", {}, j.slice(0, 15).map((x) => h("tr", {}, h("td", {}, x.utc), h("td", {}, x.order), h("td", {}, fmt.n(x.crowd)), h("td", {}, h("span", { class: "tag " + (x.decision === "BLOCK" ? "sell" : x.decision === "PLACE" ? "buy" : "hedge") }, x.decision)),
        h("td", {}, Object.values(x.filled || {}).join(" / ") || "–"), h("td", {}, x.hedge || "–"), h("td", {}, x.error ? "error" : x.mode)))))));
  } catch (e) {}
}

// ------------------------------------------------------------------ status, live, clock
async function loadStatus() {
  try {
    const st = await (await fetch("/api/status")).json();
    state.status = st;
    const d = $("#chip-data"), o = $("#chip-orders");
    d.querySelector(".dot").className = "dot " + (st.feed.startsWith("live") ? "ok" : "warn");
    d.querySelector("b").textContent = "Delta India · " + (st.feed_mode === "websocket" ? "WebSocket" : st.feed_mode === "rest" ? "REST" : "connecting");
    o.querySelector(".dot").className = "dot " + (st.mode === "testnet" ? (st.testnet_ok === false ? "bad" : "ok") : "warn");
    o.querySelector("b").textContent = st.mode === "testnet" ? (st.testnet_ok === false ? "testnet key error: " + st.testnet_error : "Delta testnet · own API key") : "simulation (no testnet key)";
    $("#send-note").textContent = st.mode === "testnet" ? "Orders go to Delta's testnet with the team's own key. Guardian decides again on the freshest books first."
      : "No testnet key on this server: Guardian simulates the orders on Delta India's live book.";
    if (state.result) renderDecision(state.result);
  } catch (e) {}
}
async function loadLive() {
  try {
    const L = await (await fetch("/api/live")).json();
    state.live = L;
    state.liveAt = performance.now();
    renderLive(L);
  } catch (e) {}
}
function tickClock() {
  const L = state.live;
  if (!L) return;
  const now = L.now + (performance.now() - state.liveAt) / 1000;
  $("#clock").textContent = fmt.utc(now) + " UTC";
  const left = L.next_top - now;
  $("#next-herd").textContent = `${fmt.utc(L.next_top).slice(0, 5)} UTC in ${fmt.mmss(left)}`;
  $("#herd-hh").textContent = fmt.utc(L.next_top).slice(0, 5);
  const armBtn = $("#arm");
  if (!armBtn.disabled) armBtn.textContent = `Arm for ${fmt.utc(L.next_top).slice(0, 5)} UTC (in ${fmt.mmss(left)})`;
  if (state.run && state.run.state === "armed") $("#run-state").textContent = `armed · fires in ${fmt.mmss(Date.parse(state.run.fire_at) / 1000 - now)}`;
}
async function loadEvidence() {
  try { state.evidence = await (await fetch("/api/evidence")).json(); renderFacts(); } catch (e) {}
}

// ------------------------------------------------------------------ start
labels();
loadStatus().then(check);
loadExpiries();
loadLive();
loadEvidence();
loadAccount();
loadJournal();
setInterval(loadLive, 1000);
setInterval(tickClock, 250);
setInterval(loadStatus, 15000);
setInterval(() => { loadAccount(); loadJournal(); }, 20000);
setInterval(() => { if (!document.hidden && !(state.run && state.run.state === "running")) check(); }, 20000);
