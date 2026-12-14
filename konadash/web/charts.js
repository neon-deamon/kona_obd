// Kleine SVG-Diagrammbibliothek ohne externe Abhängigkeiten (läuft offline im Auto).
(() => {
const NS = "http://www.w3.org/2000/svg";
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const col_ = (c) => (c && c.startsWith("var(")) ? css(c.slice(4, -1)) : c;
const SERIES = () => [1, 2, 3, 4, 5, 6, 7, 8].map((i) => css(`--series-${i}`));

const tip = document.createElement("div");
tip.className = "tooltip";
document.addEventListener("DOMContentLoaded", () => document.body.appendChild(tip));
function showTip(ev, html) {
  tip.innerHTML = html;
  tip.style.display = "block";
  const w = tip.offsetWidth, h = tip.offsetHeight;
  let x = ev.clientX + 14, y = ev.clientY + 14;
  if (x + w > innerWidth - 8) x = ev.clientX - w - 14;
  if (y + h > innerHeight - 8) y = ev.clientY - h - 14;
  tip.style.left = x + "px"; tip.style.top = y + "px";
}
function hideTip() { tip.style.display = "none"; }

function el(tag, attrs = {}, parent) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
}
function niceTicks(min, max, n = 5) {
  if (!isFinite(min) || !isFinite(max)) return [];
  if (min === max) { min -= 1; max += 1; }
  const span = max - min, step0 = span / n;
  const mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= n) || 10 * mag;
  const out = [];
  for (let v = Math.ceil(min / step) * step; v <= max + step * 1e-9; v += step) out.push(+v.toFixed(10));
  return out;
}
const fmtNum = (v, d = 1) => v == null || isNaN(v) ? "–" : Number(v).toLocaleString("de-DE", { maximumFractionDigits: d, minimumFractionDigits: 0 });
function fmtTime(ts, span) {
  const d = new Date(ts * 1000);
  if (span > 3 * 86400) return d.toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit" });
  if (span > 86400) return d.toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  return d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
}
// Vor dem Neuzeichnen die aktuelle Höhe festhalten, damit die Seite beim Nachladen nicht springt.
function hold(container) {
  const h = container.offsetHeight;
  if (h > 0) container.style.minHeight = h + "px";
}
function prep(container, height) {
  hold(container);
  container.innerHTML = "";
  const W = Math.max(container.clientWidth || 600, 260);
  const svg = el("svg", { viewBox: `0 0 ${W} ${height}`, height });
  container.appendChild(svg);
  return { svg, W };
}
function empty(container, msg = "Noch keine Daten") {
  hold(container);
  container.innerHTML = `<div class="empty">${msg}</div>`;
}

// ---------------------------------------------------------------- Linien
function lineChart(container, opts) {
  const { series, height = 220, unit = "", xType = "time", xUnit = "", digits = 1 } = opts;
  const all = series.flatMap((s) => s.points.filter((p) => p.y != null && !isNaN(p.y)));
  if (all.length < 2) return empty(container, opts.emptyText);
  const { svg, W } = prep(container, height);
  const m = { l: 48, r: 14, t: 10, b: 24 };
  let xmin = Math.min(...all.map((p) => p.x)), xmax = Math.max(...all.map((p) => p.x));
  let ymin = opts.yMin ?? Math.min(...all.map((p) => p.y)), ymax = opts.yMax ?? Math.max(...all.map((p) => p.y));
  if (opts.zero && ymin > 0) ymin = 0;
  if (ymin === ymax) { ymin -= 1; ymax += 1; }
  const pad = (ymax - ymin) * 0.06; if (opts.yMin == null) ymin -= pad; if (opts.yMax == null) ymax += pad;
  if (xmin === xmax) xmax = xmin + 1;
  const X = (x) => m.l + (x - xmin) / (xmax - xmin) * (W - m.l - m.r);
  const Y = (y) => m.t + (1 - (y - ymin) / (ymax - ymin)) * (height - m.t - m.b);
  const g = el("g", { class: "grid" }, svg);
  for (const t of niceTicks(ymin, ymax, 4)) {
    el("line", { x1: m.l, x2: W - m.r, y1: Y(t), y2: Y(t) }, g);
    const tx = el("text", { x: m.l - 6, y: Y(t) + 4, "text-anchor": "end" }, svg);
    tx.textContent = fmtNum(t, 2);
  }
  if (unit) { const u = el("text", { x: 4, y: 10 }, svg); u.textContent = unit; }
  const xt = xType === "time" ? niceTimeTicks(xmin, xmax, Math.max(2, Math.floor(W / 110))) : niceTicks(xmin, xmax, Math.max(2, Math.floor(W / 90)));
  for (const t of xt) {
    const tx = el("text", { x: X(t), y: height - 6, "text-anchor": "middle" }, svg);
    tx.textContent = xType === "time" ? fmtTime(t, xmax - xmin) : fmtNum(t, 1) + (xUnit ? " " + xUnit : "");
  }
  if (ymin < 0 && ymax > 0) el("line", { x1: m.l, x2: W - m.r, y1: Y(0), y2: Y(0), stroke: css("--text-secondary"), "stroke-width": 1, "stroke-dasharray": "3 3" }, svg);
  const palette = SERIES();
  series.forEach((s, i) => {
    const col = col_(s.color) || palette[i % 8];
    let d = "", pen = false, lastX = null;
    const gap = opts.gap || Infinity;
    for (const p of s.points) {
      if (p.y == null || isNaN(p.y) || (lastX != null && p.x - lastX > gap)) { pen = false; }
      if (p.y == null || isNaN(p.y)) continue;
      d += (pen ? "L" : "M") + X(p.x).toFixed(1) + "," + Y(p.y).toFixed(1);
      pen = true; lastX = p.x;
    }
    el("path", { d, fill: "none", stroke: col, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }, svg);
    if (opts.markers) for (const p of s.points) if (p.y != null) el("circle", { cx: X(p.x), cy: Y(p.y), r: 3, fill: col }, svg);
  });
  if (series.length > 1) {
    const lg = document.createElement("div"); lg.className = "legend";
    lg.innerHTML = series.map((s, i) => `<span style="--c:${s.color || palette[i % 8]}">${s.name}</span>`).join("");
    container.prepend(lg);
  }
  // Hover
  const cross = el("line", { y1: m.t, y2: height - m.b, stroke: css("--text-secondary"), "stroke-width": 1, visibility: "hidden" }, svg);
  const dots = series.map((s, i) => el("circle", { r: 4, fill: col_(s.color) || palette[i % 8], stroke: css("--surface-1"), "stroke-width": 2, visibility: "hidden" }, svg));
  const hit = el("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: height - m.t - m.b, fill: "transparent" }, svg);
  hit.addEventListener("mousemove", (ev) => {
    const r = svg.getBoundingClientRect();
    const px = (ev.clientX - r.left) * (W / r.width);
    const xv = xmin + (px - m.l) / (W - m.l - m.r) * (xmax - xmin);
    let html = "", cx = null;
    series.forEach((s, i) => {
      let best = null;
      for (const p of s.points) if (p.y != null && (best == null || Math.abs(p.x - xv) < Math.abs(best.x - xv))) best = p;
      if (!best) { dots[i].setAttribute("visibility", "hidden"); return; }
      cx = cx ?? best.x;
      dots[i].setAttribute("cx", X(best.x)); dots[i].setAttribute("cy", Y(best.y)); dots[i].setAttribute("visibility", "visible");
      html += `<div><span class="sw" style="background:${s.color || palette[i % 8]}"></span>${s.name}: <b>${fmtNum(best.y, digits)} ${unit}</b></div>`;
    });
    if (cx == null) return;
    cross.setAttribute("x1", X(cx)); cross.setAttribute("x2", X(cx)); cross.setAttribute("visibility", "visible");
    const head = xType === "time" ? new Date(cx * 1000).toLocaleString("de-DE") : fmtNum(cx, 1) + " " + xUnit;
    showTip(ev, `<div class="muted">${head}</div>${html}`);
  });
  hit.addEventListener("mouseleave", () => { hideTip(); cross.setAttribute("visibility", "hidden"); dots.forEach((d) => d.setAttribute("visibility", "hidden")); });
}
function niceTimeTicks(a, b, n) {
  const span = b - a;
  const steps = [60, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 172800, 604800, 2592000];
  const step = steps.find((s) => span / s <= n) || 2592000;
  const off = new Date().getTimezoneOffset() * 60;
  const out = [];
  for (let t = Math.ceil((a - off) / step) * step + off; t <= b; t += step) out.push(t);
  return out;
}

// ---------------------------------------------------------- Zellbalken
function cellBars(container, cells, opts = {}) {
  const vals = cells.filter((c) => c != null);
  if (vals.length < 10) return empty(container, "Noch keine Zellspannungen empfangen");
  const height = opts.height || 260;
  const { svg, W } = prep(container, height);
  const m = { l: 48, r: 10, t: 18, b: 26 };
  const avg = vals.reduce((a, b) => a + b, 0) / vals.length;
  const dev = opts.mode === "dev";
  const data = cells.map((c) => c == null ? null : dev ? (c - avg) * 1000 : c);
  const dv = data.filter((d) => d != null);
  let ymin, ymax;
  if (dev) { const a = Math.max(30, ...dv.map(Math.abs)) * 1.1; ymin = -a; ymax = a; }
  else { ymin = Math.min(...dv) - 0.03; ymax = Math.max(...dv) + 0.02; }
  const n = cells.length, bw = (W - m.l - m.r) / n;
  const X = (i) => m.l + i * bw;
  const Y = (y) => m.t + (1 - (y - ymin) / (ymax - ymin)) * (height - m.t - m.b);
  const g = el("g", { class: "grid" }, svg);
  for (const t of niceTicks(ymin, ymax, 5)) {
    el("line", { x1: m.l, x2: W - m.r, y1: Y(t), y2: Y(t) }, g);
    const tx = el("text", { x: m.l - 6, y: Y(t) + 4, "text-anchor": "end" }, svg);
    tx.textContent = dev ? fmtNum(t, 0) : t.toFixed(2);
  }
  const u = el("text", { x: 4, y: 10 }, svg); u.textContent = dev ? "mV" : "V";
  const base = dev ? Y(0) : Y(ymin);
  const imin = data.indexOf(Math.min(...dv)), imax = data.indexOf(Math.max(...dv));
  const outl = new Set(opts.outliers || []);
  data.forEach((d, i) => {
    if (d == null) return;
    const y = Y(d), top = Math.min(y, base), h = Math.max(1, Math.abs(base - y));
    let col = css("--series-1");
    if (dev) col = d < -2 ? css("--div-neg") : d > 2 ? css("--div-pos") : css("--text-secondary");
    if (outl.has(i + 1)) col = css("--series-4");
    el("rect", { x: X(i) + 1, y: top, width: Math.max(1, bw - 2), height: h, rx: Math.min(2, bw / 4), fill: col }, svg);
  });
  if (!dev) {
    const ay = Y(avg);
    el("line", { x1: m.l, x2: W - m.r, y1: ay, y2: ay, stroke: css("--text-primary"), "stroke-width": 1, "stroke-dasharray": "4 3" }, svg);
    const t = el("text", { x: W - m.r, y: ay - 4, "text-anchor": "end" }, svg); t.textContent = `Mittel ${avg.toFixed(3)} V`;
  }
  for (const [i, lab] of [[imin, "min"], [imax, "max"]]) {
    const t = el("text", { x: Math.max(m.l + 22, Math.min(W - m.r - 22, X(i) + bw / 2)), y: Math.min(Y(data[i]), base) - 4, "text-anchor": "middle" }, svg);
    t.textContent = `${lab} #${i + 1}`;
    t.setAttribute("style", `fill:${css("--text-primary")}`);
  }
  for (let i = 0; i < n; i += 10) {
    const t = el("text", { x: X(i) + bw / 2, y: height - 8, "text-anchor": "middle" }, svg); t.textContent = i + 1;
  }
  const hit = el("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: height - m.t - m.b, fill: "transparent" }, svg);
  const hl = el("rect", { y: m.t, height: height - m.t - m.b, width: bw, fill: "#ffffff14", visibility: "hidden" }, svg);
  hit.addEventListener("mousemove", (ev) => {
    const r = svg.getBoundingClientRect();
    const i = Math.floor(((ev.clientX - r.left) * (W / r.width) - m.l) / bw);
    if (i < 0 || i >= n || cells[i] == null) return;
    hl.setAttribute("x", X(i)); hl.setAttribute("visibility", "visible");
    const extra = opts.extra ? opts.extra(i) : "";
    showTip(ev, `<b>Zelle ${i + 1}</b><div>${cells[i].toFixed(3)} V</div><div class="muted">${fmtNum((cells[i] - avg) * 1000, 0)} mV zum Mittel</div>${extra}`);
  });
  hit.addEventListener("mouseleave", () => { hideTip(); hl.setAttribute("visibility", "hidden"); });
}

// ------------------------------------------------------ Divergierende Balken
function divBars(container, values, opts = {}) {
  const dv = values.filter((v) => v != null);
  if (!dv.length) return empty(container, opts.emptyText);
  const height = opts.height || 200;
  const { svg, W } = prep(container, height);
  const m = { l: 48, r: 10, t: 10, b: 24 };
  const a = Math.max(opts.minRange || 10, ...dv.map(Math.abs)) * 1.1;
  const n = values.length, bw = (W - m.l - m.r) / n;
  const Y = (y) => m.t + (1 - (y + a) / (2 * a)) * (height - m.t - m.b);
  const g = el("g", { class: "grid" }, svg);
  for (const t of niceTicks(-a, a, 4)) {
    el("line", { x1: m.l, x2: W - m.r, y1: Y(t), y2: Y(t) }, g);
    const tx = el("text", { x: m.l - 6, y: Y(t) + 4, "text-anchor": "end" }, svg); tx.textContent = fmtNum(t, 0);
  }
  const u = el("text", { x: 4, y: 10 }, svg); u.textContent = opts.unit || "";
  values.forEach((v, i) => {
    if (v == null) return;
    const y = Y(v), b = Y(0);
    const col = Math.abs(v) < (opts.neutral || 2) ? css("--div-mid") : v < 0 ? css("--div-neg") : css("--div-pos");
    el("rect", { x: m.l + i * bw + 1, y: Math.min(y, b), width: Math.max(1, bw - 2), height: Math.max(1, Math.abs(y - b)), rx: Math.min(2, bw / 4), fill: col }, svg);
  });
  for (let i = 0; i < n; i += 10) {
    const t = el("text", { x: m.l + i * bw + bw / 2, y: height - 8, "text-anchor": "middle" }, svg); t.textContent = i + 1;
  }
  const hit = el("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: height - m.t - m.b, fill: "transparent" }, svg);
  hit.addEventListener("mousemove", (ev) => {
    const r = svg.getBoundingClientRect();
    const i = Math.floor(((ev.clientX - r.left) * (W / r.width) - m.l) / bw);
    if (i < 0 || i >= n || values[i] == null) return;
    showTip(ev, opts.tip ? opts.tip(i) : `<b>${i + 1}</b>: ${fmtNum(values[i], 1)} ${opts.unit || ""}`);
  });
  hit.addEventListener("mouseleave", hideTip);
}

// ---------------------------------------------------------- Heatmap
function heatmap(container, rows, xs, matrix, opts = {}) {
  if (!xs.length) return empty(container);
  const height = opts.height || (rows.length * 26 + 34);
  const { svg, W } = prep(container, height);
  const m = { l: 110, r: 10, t: 6, b: 24 };
  const flat = matrix.flat().filter((v) => v != null);
  // Mindestspanne 6 °C, damit 1 °C Unterschied nicht wie ein Extrem aussieht; die kälteste
  // Farbe ist ein klar sichtbares Blau (vorher fast schwarz = auf dem dunklen Hintergrund unsichtbar)
  const fmin = Math.min(...flat), fmax = Math.max(...flat), span = Math.max(fmax - fmin, 6);
  const vmin = (fmin + fmax) / 2 - span / 2, vmax = vmin + span;
  const lo = [0x3a, 0x86, 0xc8], hi = [0xf4, 0x72, 0x30];
  const color = (v) => {
    const t = (v - vmin) / (vmax - vmin);
    return `rgb(${lo.map((c, i) => Math.round(c + (hi[i] - c) * t)).join(",")})`;
  };
  const cw = (W - m.l - m.r) / xs.length, ch = (height - m.t - m.b) / rows.length;
  rows.forEach((r, ri) => {
    const t = el("text", { x: m.l - 8, y: m.t + ri * ch + ch / 2 + 4, "text-anchor": "end" }, svg); t.textContent = r;
    xs.forEach((x, xi) => {
      const v = matrix[ri][xi];
      if (v == null) return;
      el("rect", { x: m.l + xi * cw, y: m.t + ri * ch + 1, width: Math.max(1, cw + 0.3), height: ch - 2, fill: color(v) }, svg);
    });
  });
  for (const t of niceTimeTicks(xs[0], xs[xs.length - 1], Math.max(2, Math.floor(W / 120)))) {
    const i = xs.findIndex((x) => x >= t);
    if (i < 0) continue;
    const tx = el("text", { x: m.l + i * cw, y: height - 6, "text-anchor": "middle" }, svg); tx.textContent = fmtTime(t, xs[xs.length - 1] - xs[0]);
  }
  const hit = el("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: height - m.t - m.b, fill: "transparent" }, svg);
  hit.addEventListener("mousemove", (ev) => {
    const r = svg.getBoundingClientRect();
    const xi = Math.floor(((ev.clientX - r.left) * (W / r.width) - m.l) / cw);
    const ri = Math.floor(((ev.clientY - r.top) * (height / r.height) - m.t) / ch);
    if (xi < 0 || xi >= xs.length || ri < 0 || ri >= rows.length) return;
    showTip(ev, `<div class="muted">${new Date(xs[xi] * 1000).toLocaleString("de-DE")}</div>${rows[ri]}: <b>${fmtNum(matrix[ri][xi], 1)} ${opts.unit || ""}</b>`);
  });
  hit.addEventListener("mouseleave", hideTip);
  const leg = document.createElement("div"); leg.className = "small muted";
  leg.innerHTML = `Skala: <span style="display:inline-block;width:120px;height:8px;border-radius:4px;vertical-align:middle;background:linear-gradient(90deg,${color(vmin)},${color(vmax)})"></span> ${fmtNum(vmin, 0)} – ${fmtNum(vmax, 0)} ${opts.unit || ""}`;
  container.appendChild(leg);
}

// ---------------------------------------------------------- Streudiagramm
function scatter(container, points, opts = {}) {
  if (points.length < 1) return empty(container, opts.emptyText);
  const height = opts.height || 220;
  const { svg, W } = prep(container, height);
  const m = { l: 48, r: 14, t: 10, b: 28 };
  const xs = points.map((p) => p.x), ys = points.map((p) => p.y);
  let xmin = Math.min(...xs), xmax = Math.max(...xs), ymin = Math.min(0, ...ys), ymax = Math.max(...ys) * 1.1;
  if (xmin === xmax) { xmin -= 5; xmax += 5; }
  if (ymin === ymax) ymax = ymin + 1;
  const X = (x) => m.l + (x - xmin) / (xmax - xmin) * (W - m.l - m.r);
  const Y = (y) => m.t + (1 - (y - ymin) / (ymax - ymin)) * (height - m.t - m.b);
  const g = el("g", { class: "grid" }, svg);
  for (const t of niceTicks(ymin, ymax, 4)) {
    el("line", { x1: m.l, x2: W - m.r, y1: Y(t), y2: Y(t) }, g);
    const tx = el("text", { x: m.l - 6, y: Y(t) + 4, "text-anchor": "end" }, svg); tx.textContent = fmtNum(t, 1);
  }
  for (const t of niceTicks(xmin, xmax, 6)) {
    const tx = el("text", { x: X(t), y: height - 8, "text-anchor": "middle" }, svg); tx.textContent = fmtNum(t, 0) + (opts.xUnit ? " " + opts.xUnit : "");
  }
  const u = el("text", { x: 4, y: 10 }, svg); u.textContent = opts.unit || "";
  for (const p of points) {
    const c = el("circle", { cx: X(p.x), cy: Y(p.y), r: p.r || 5, fill: css("--series-1"), stroke: css("--surface-1"), "stroke-width": 2 }, svg);
    c.addEventListener("mousemove", (ev) => showTip(ev, p.tip || `${fmtNum(p.x, 1)} → <b>${fmtNum(p.y, 1)}</b>`));
    c.addEventListener("mouseleave", hideTip);
  }
}

// ------------------------------------------------------ Horizontale Balken
function hBars(container, items, opts = {}) {
  if (!items.length) return empty(container);
  hold(container);
  const max = Math.max(...items.map((i) => Math.abs(i.value || 0)), 1e-9);
  container.innerHTML = items.map((i) => `
    <div class="compare"><div class="small">${i.label}</div>
      <div class="bar"><div style="width:${Math.abs(i.value || 0) / max * 100}%;background:${i.color || css("--series-1")}"></div></div>
      <div class="small num">${i.text ?? fmtNum(i.value, 1) + " " + (opts.unit || "")}</div></div>`).join("");
}

window.Charts = { lineChart, cellBars, divBars, heatmap, scatter, hBars, fmtNum, fmtTime };

})();
