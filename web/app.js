// Customs Command Dashboard — vanilla JS, no build step.
// All data-derived text goes through textContent (never innerHTML).

const SVGNS = "http://www.w3.org/2000/svg";
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const HEAT = [1, 2, 3, 4, 5, 6].map((i) => css(`--heat-${i}`));

const state = { overview: null, queue: [], traffic: null, models: null, tier: "all", q: "", selected: null };

// ---------- helpers ----------
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "style") node.style.cssText = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}
function svg(tag, attrs = {}, ...children) {
  const node = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null) node.setAttribute(k, v);
  for (const c of children.flat()) if (c != null) node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return node;
}
const fmt = {
  int: (v) => Math.round(v).toLocaleString("en-US"),
  usd: (v) => (v >= 1e6 ? `$${(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `$${(v / 1e3).toFixed(1)}K` : `$${v.toFixed(0)}`),
  pct: (v, d = 0) => `${(v * 100).toFixed(d)}%`,
  hours: (v) => (v >= 48 ? `${(v / 24).toFixed(1)} d` : `${v.toFixed(1)} h`),
  time: (d) => d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }),
  dayTime: (d) => `${d.toLocaleDateString("en-GB", { weekday: "short" })} ${fmt.time(d)}`,
  date: (d) => d.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" }),
  signedPct: (v) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(0)}%`,
  num: (v, d = 2) => v.toFixed(d),
};
// Timestamps from the API are naive local border time; parse them as-is.
const parseT = (s) => new Date(s);

async function getJSON(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`${url}: ${res.status}`);
  return res.json();
}

// ---------- tooltip ----------
const tip = document.getElementById("tooltip");
function showTip(evt, title, rows) {
  tip.replaceChildren(
    el("div", { class: "tt-title" }, title),
    ...rows.map((r) =>
      el("div", { class: "tt-row" },
        r.color ? el("span", { class: "tt-key", style: `background:${r.color}` }) : null,
        el("span", { class: "tt-val" }, r.value),
        el("span", { class: "tt-name" }, r.name))
    )
  );
  tip.classList.add("show");
  const rect = evt.target.getBoundingClientRect?.() ?? { left: 0, top: 0, width: 0 };
  const x = evt.clientX ?? rect.left + rect.width / 2;
  const y = evt.clientY ?? rect.top;
  const w = tip.offsetWidth, h = tip.offsetHeight;
  let left = x + 14, top = y - h - 10;
  if (left + w > window.innerWidth - 8) left = x - w - 14;
  if (top < 8) top = y + 16;
  tip.style.left = `${left}px`;
  tip.style.top = `${top}px`;
}
const hideTip = () => tip.classList.remove("show");

// ---------- risk pill ----------
const TIER_LABEL = { high: "High", medium: "Medium", low: "Low" };
function tierIcon(tier) {
  const s = svg("svg", { viewBox: "0 0 10 10", "aria-hidden": "true" });
  if (tier === "high") s.append(svg("path", { d: "M5 1 L9.5 9 H0.5 Z", fill: "currentColor" }));
  else if (tier === "medium") s.append(svg("path", { d: "M5 0.5 L9.5 5 L5 9.5 L0.5 5 Z", fill: "currentColor" }));
  else s.append(svg("circle", { cx: 5, cy: 5, r: 4, fill: "none", stroke: "currentColor", "stroke-width": 1.6 }));
  return s;
}
const riskPill = (tier) => el("span", { class: `risk risk-${tier}` }, tierIcon(tier), TIER_LABEL[tier]);

// ---------- overview tiles ----------
function renderTiles() {
  const s = state.overview.summary;
  const total = s.open_declarations || 1;
  const peak = parseT(s.peak_hour_next_24h);
  const tiles = document.getElementById("tiles");
  tiles.replaceChildren(
    el("div", { class: "card tile tile-hero" },
      el("span", { class: "tile-accent", "aria-hidden": "true" }),
      el("div", { class: "tile-label" }, "High-risk declarations awaiting review"),
      el("div", { class: "tile-value" }, fmt.int(s.high_risk)),
      el("div", { class: "tile-note" }, `${fmt.int(s.medium_risk)} medium · ${fmt.int(s.low_risk)} low, of ${fmt.int(s.open_declarations)} open`),
      el("div", { class: "tier-bar", role: "img", "aria-label": `Risk mix: ${s.high_risk} high, ${s.medium_risk} medium, ${s.low_risk} low` },
        el("span", { style: `flex:${s.high_risk};background:var(--red)` }),
        el("span", { style: `flex:${s.medium_risk};background:var(--wine-500);opacity:.35` }),
        el("span", { style: `flex:${s.low_risk};background:var(--grid)` }))),
    tile("Open declarations", fmt.int(s.open_declarations), `SLA window ${state.overview.meta.sla_hours} h`),
    tile("Likely to miss SLA", fmt.int(s.at_risk_of_sla_breach), `${fmt.pct(s.at_risk_of_sla_breach / total)} of open, P(within SLA) < 50%`),
    tile("Median expected clearance", fmt.hours(s.median_expected_hours), "Point estimate for open declarations"),
    tile("Trucks next 24 h", fmt.int(s.trucks_next_24h), `Peak ${fmt.dayTime(peak)} (~${Math.round(s.peak_trucks_next_24h)}/h). Last 24 h: ${fmt.int(s.trucks_last_24h)}`)
  );
  function tile(label, value, note) {
    return el("div", { class: "card tile" },
      el("div", { class: "tile-label" }, label),
      el("div", { class: "tile-value" }, value),
      el("div", { class: "tile-note" }, note));
  }
}

// ---------- filters ----------
function filteredQueue() {
  const needle = state.q.trim().toLowerCase();
  return state.queue.filter((d) =>
    (state.tier === "all" || d.tier === state.tier) &&
    (!needle || [d.decl_id, d.hs_code, d.hs_description, d.agent_id, d.origin].some((v) => String(v).toLowerCase().includes(needle)))
  );
}
function renderFilters() {
  const counts = { all: state.queue.length, high: 0, medium: 0, low: 0 };
  state.queue.forEach((d) => counts[d.tier]++);
  const wrap = document.getElementById("tier-filter");
  wrap.replaceChildren(
    ...["all", "high", "medium", "low"].map((t) =>
      el("button", {
        class: "chip", "aria-pressed": String(state.tier === t),
        onclick: () => { state.tier = t; renderFilters(); renderScoped(); },
      }, t === "all" ? "All" : TIER_LABEL[t], el("span", { class: "count" }, counts[t])))
  );
}
function renderScoped() {
  renderQueue();
  renderGantt();
}

// ---------- queue ----------
function renderQueue() {
  const rows = filteredQueue();
  const tbody = document.querySelector("#queue-table tbody");
  if (!rows.length) {
    tbody.replaceChildren(el("tr", {}, el("td", { colspan: 7, class: "muted" }, "No declarations match these filters.")));
    return;
  }
  tbody.replaceChildren(...rows.map((d) => {
    const tr = el("tr", {
      tabindex: 0, "aria-selected": String(d.decl_id === state.selected),
      onclick: () => select(d.decl_id),
      onkeydown: (e) => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); select(d.decl_id); }
        if (e.key === "ArrowDown") tr.nextElementSibling?.focus();
        if (e.key === "ArrowUp") tr.previousElementSibling?.focus();
      },
    },
      el("td", {}, riskPill(d.tier), " ", el("span", { class: "muted" }, d.risk.toFixed(2))),
      el("td", {}, el("div", { style: "font-weight:600" }, d.decl_id), el("div", { class: "muted", style: "font-size:12px" }, fmt.dayTime(parseT(d.submitted_at)))),
      el("td", {}, el("div", {}, d.hs_description), el("div", { class: "muted", style: "font-size:12px" }, `HS ${d.hs_code} · ${d.origin}`)),
      el("td", {}, d.agent_id),
      el("td", { class: "r" }, fmt.usd(d.declared_value_usd)),
      el("td", { class: "r" }, fmt.hours(d.expected_hours), d.overdue ? el("div", { style: "font-size:12px;color:var(--red);font-weight:600" }, "overdue") : null),
      el("td", { class: "r" }, fmt.pct(d.p_within_sla)));
    return tr;
  }));
}

async function select(id) {
  state.selected = id;
  document.querySelectorAll("#queue-table tbody tr").forEach((tr) => {
    tr.setAttribute("aria-selected", String(tr.querySelector("td:nth-child(2) div")?.textContent === id));
  });
  const panel = document.getElementById("detail");
  panel.classList.add("loading");
  try {
    renderDetail(await getJSON(`/api/declarations/${encodeURIComponent(id)}`));
  } finally {
    panel.classList.remove("loading");
  }
}

function renderDetail(d) {
  const panel = document.getElementById("detail");
  const rx = d.risk_explanation;
  const submitted = parseT(d.submitted_at);
  const expectedAt = parseT(d.expected_clear_at);
  const fact = (label, value) => el("div", {}, el("div", { class: "fact-label" }, label), el("div", { class: "fact-value", title: value }, value));

  panel.replaceChildren(
    el("div", { class: "card-head" },
      el("div", {}, el("h3", {}, d.decl_id), el("div", { class: "card-sub" }, `${d.hs_description} · HS ${d.hs_code}`)),
      el("div", { class: "spacer" }),
      riskPill(d.tier)),
    el("div", { class: "facts" },
      fact("Risk score", d.risk.toFixed(2)),
      fact("Declared value", fmt.usd(d.declared_value_usd)),
      fact("Declared weight", `${fmt.int(d.declared_weight_kg)} kg`),
      fact("Origin", d.origin),
      fact("Clearing agent", d.agent_id),
      fact("Supplier", d.supplier_id),
      fact("Importer", d.importer_id),
      fact("Lane", d.inspection ? "Red (inspection)" : "Green"),
      fact("Submitted", fmt.dayTime(submitted))),

    el("h3", {}, "Why this risk score"),
    el("div", { class: "card-sub" }, "Hybrid score = weighted sum of three detectors (exact breakdown)"),
    ...rx.components.map((c) =>
      el("div", { class: "comp" },
        el("span", {}, `${c.label} `, el("span", { class: "muted" }, `×${c.weight.toFixed(2)}`)),
        el("div", { class: "comp-track", role: "img", "aria-label": `${c.label} score ${c.score.toFixed(2)}` },
          el("span", { style: `width:${Math.max(0, Math.min(1, c.score)) * 100}%` })),
        el("span", { class: "num", style: "text-align:right" }, `+${c.contribution.toFixed(2)}`))),
    rx.reasons.length
      ? el("ul", { class: "reasons" }, ...rx.reasons.map((r) => el("li", {}, r)))
      : el("p", { class: "muted" }, "No specific red flags. The score reflects the general outlier pattern."),
    el("div", { class: "card-sub", style: "margin-top:12px" }, "Outlier detector: SHAP attribution per feature"),
    divergingBars(rx.outlier_shap.map((s) => ({ label: s.label, value: s.value, x: s.shap, text: s.shap.toFixed(2) })),
      "more anomalous", "more typical"),

    el("div", { class: "divider" }),
    el("h3", {}, "Clearance outlook"),
    el("div", { class: "facts", style: "grid-template-columns: repeat(3, minmax(0,1fr))" },
      fact("Expected total", fmt.hours(d.expected_hours)),
      fact("Elapsed", fmt.hours(d.elapsed_hours)),
      fact("Expected clear", fmt.dayTime(expectedAt))),
    el("div", {}, `Probability of clearing within the ${state.overview.meta.sla_hours} h SLA: `, el("strong", {}, fmt.pct(d.p_within_sla))),
    el("div", { class: "meter", role: "img", "aria-label": `P(within SLA) ${fmt.pct(d.p_within_sla)}` },
      el("span", { style: `width:${d.p_within_sla * 100}%` })),
    el("div", { class: "card-sub", style: "margin-top:12px" }, "What drives the expected time (SHAP, approx. % effect)"),
    divergingBars(d.clearance_explanation.map((s) => ({ label: s.label, value: s.value, x: s.shap, text: fmt.signedPct(s.effect_pct) })),
      "longer", "shorter"),
    el("div", { class: "human-note" }, "These scores support, and never replace, the examining officer's judgement. Record your decision in ASYCUDA as usual.")
  );
}

function divergingBars(items, upLabel, downLabel) {
  const max = Math.max(...items.map((i) => Math.abs(i.x)), 1e-9);
  return el("div", {},
    el("div", { class: "legend", style: "margin-top:6px" },
      el("span", {}, el("i", { style: "background:var(--up)" }), upLabel),
      el("span", {}, el("i", { style: "background:var(--down)" }), downLabel)),
    el("div", { class: "xbars" }, ...items.map((i) => {
      const w = (Math.abs(i.x) / max) * 50;
      return el("div", { class: "xbar" },
        el("div", { class: "xbar-label", title: `${i.label}: ${i.value}` }, `${i.label} `, el("span", { class: "v" }, i.value)),
        el("div", { class: "xbar-track", role: "img", "aria-label": `${i.label} ${i.text}` },
          el("div", { class: `xbar-fill ${i.x >= 0 ? "up" : "down"}`, style: `width:${w}%` })),
        el("div", { class: "xbar-val" }, i.text));
    })));
}

// ---------- Gantt timeline ----------
const GANTT_MAX = 30;
function renderGantt() {
  const host = document.getElementById("gantt");
  const now = parseT(state.overview.meta.now);
  const sla = state.overview.meta.sla_hours;
  const all = filteredQueue().slice().sort((a, b) => parseT(a.expected_clear_at) - parseT(b.expected_clear_at));
  const rows = all.slice(0, GANTT_MAX);

  document.getElementById("timeline-legend").replaceChildren(
    el("span", {}, el("i", { style: "background:var(--ink)" }), "Elapsed"),
    el("span", {}, el("i", { style: "background:var(--ink);opacity:.28" }), "Remaining (predicted)"),
    el("span", {}, el("i", { style: "background:var(--red)" }), "Overdue past prediction"),
    el("span", {}, el("i", { class: "line", style: "background:var(--wine-700);width:2px;height:12px;vertical-align:-2px" }), "SLA deadline"),
    el("span", { class: "muted" }, all.length > GANTT_MAX ? `Showing the ${GANTT_MAX} clearing soonest, of ${all.length}` : `${all.length} declarations`));

  renderGanttTable(all);
  if (!rows.length) { host.replaceChildren(el("p", { class: "muted" }, "No declarations match these filters.")); return; }

  const W = Math.max(host.clientWidth, 320);
  const labelW = W < 600 ? 92 : 120, rowH = 22, top = 24, bottom = 8;
  const H = top + rows.length * rowH + bottom;
  // Window: at most 72 h of history; older bars are clipped at the left edge.
  const t0 = Math.max(+now - 72 * 3600e3, Math.min(...rows.map((r) => +parseT(r.submitted_at))));
  const t1 = Math.max(+now + 3600e3, ...rows.map((r) => +parseT(r.expected_clear_at)));
  const x = (t) => labelW + ((t - t0) / (t1 - t0)) * (W - labelW - 12);

  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": "Predicted clearance timeline" });
  // time ticks
  const stepH = niceHourStep((t1 - t0) / 3600e3, W < 600 ? 4 : 8);
  const axis = svg("g", { class: "axis" });
  // Align ticks to local (border) midnight, not the UTC epoch.
  let tick = new Date(t0); tick.setHours(0, 0, 0, 0);
  while (+tick < t0) tick = new Date(+tick + stepH * 3600e3);
  for (let t = +tick; t <= t1; t += stepH * 3600e3) {
    const d = new Date(t);
    axis.append(svg("line", { class: "gridline", x1: x(t), x2: x(t), y1: top - 4, y2: H - bottom }));
    if (Math.abs(x(t) - x(+now)) < 48) continue; // keep clear of the "Now" label
    axis.append(svg("text", { x: x(t), y: 12, "text-anchor": "middle" }, d.getHours() === 0 ? fmt.date(d) : fmt.dayTime(d)));
  }
  root.append(axis);

  rows.forEach((r, i) => {
    const y = top + i * rowH, cy = y + rowH / 2;
    const sub = +parseT(r.submitted_at), s = Math.max(sub, t0), e = +parseT(r.expected_clear_at), n = +now;
    const g = svg("g", { tabindex: 0, role: "listitem", "aria-label": `${r.decl_id}: expected clear ${fmt.dayTime(new Date(e))}` });
    g.append(svg("rect", { x: 0, y, width: W, height: rowH, fill: "transparent" }));
    g.append(svg("text", { x: 0, y: cy + 4, "font-size": 11, fill: css("--text-2"), "font-variant-numeric": "tabular-nums" }, r.decl_id));
    const bar = (a, b, fill, opacity = 1) => {
      a = Math.max(a, t0);
      if (b - a <= 0) return;
      g.append(svg("rect", { x: x(a), y: cy - 6, width: Math.max(1, x(b) - x(a)), height: 12, rx: 3, fill, opacity }));
    };
    const gap = ((t1 - t0) / (W - labelW)) * 2; // 2px surface gap in time units
    if (n <= e) {
      bar(s, n, css("--ink"));
      bar(n + gap, e, css("--ink"), 0.28);
    } else {
      bar(s, e, css("--ink"));
      bar(e + gap, n, css("--red"));
    }
    const slaT = sub + sla * 3600e3;
    if (slaT >= t0 && slaT <= t1) g.append(svg("line", { x1: x(slaT), x2: x(slaT), y1: cy - 8, y2: cy + 8, stroke: css("--wine-700"), "stroke-width": 2 }));
    if (r.tier !== "low") {
      g.append(svg("circle", { cx: labelW - 10, cy, r: 4, fill: r.tier === "high" ? css("--red") : css("--wine-500"), opacity: r.tier === "high" ? 1 : 0.45 }));
    }
    const tipRows = () => [
      { name: "risk", value: `${TIER_LABEL[r.tier]} (${r.risk.toFixed(2)})` },
      { name: "submitted", value: fmt.dayTime(new Date(sub)) },
      { name: "expected clear", value: fmt.dayTime(new Date(e)) },
      { name: "elapsed / expected", value: `${fmt.hours(r.elapsed_hours)} / ${fmt.hours(r.expected_hours)}` },
      { name: "P(within SLA)", value: fmt.pct(r.p_within_sla) },
    ];
    g.addEventListener("pointermove", (ev) => showTip(ev, `${r.decl_id} · ${r.hs_description}`, tipRows()));
    g.addEventListener("pointerleave", hideTip);
    g.addEventListener("focus", (ev) => showTip(ev, `${r.decl_id} · ${r.hs_description}`, tipRows()));
    g.addEventListener("blur", hideTip);
    g.addEventListener("click", () => { select(r.decl_id); document.getElementById("queue").scrollIntoView(); });
    g.style.cursor = "pointer";
    root.append(g);
  });

  // now line
  root.append(svg("line", { x1: x(+now), x2: x(+now), y1: top - 6, y2: H - bottom, stroke: css("--red"), "stroke-width": 2 }));
  root.append(svg("text", { x: x(+now) + 4, y: top - 8, "font-size": 11, "font-weight": 600, fill: css("--ink") }, "Now"));
  host.replaceChildren(root);
}

function renderGanttTable(rows) {
  document.getElementById("gantt-table").replaceChildren(el("div", { class: "table-wrap" },
    el("table", { class: "plain" },
      el("thead", {}, el("tr", {}, ["Declaration", "Risk", "Submitted", "Expected clear", "Elapsed", "Expected total", "P(≤ SLA)"].map((h) => el("th", {}, h)))),
      el("tbody", {}, rows.map((r) => el("tr", {},
        el("td", {}, r.decl_id), el("td", {}, TIER_LABEL[r.tier]),
        el("td", {}, fmt.dayTime(parseT(r.submitted_at))), el("td", {}, fmt.dayTime(parseT(r.expected_clear_at))),
        el("td", {}, fmt.hours(r.elapsed_hours)), el("td", {}, fmt.hours(r.expected_hours)), el("td", {}, fmt.pct(r.p_within_sla))))))));
}

function niceHourStep(spanH, targetTicks) {
  const raw = spanH / targetTicks;
  return [1, 2, 3, 6, 12, 24, 48].find((s) => s >= raw) ?? 72;
}

// ---------- traffic line chart ----------
function renderTrafficChart() {
  const host = document.getElementById("traffic-chart");
  const t = state.traffic;
  const now = parseT(state.overview.meta.now);
  const hist = t.history.map((d) => ({ t: +parseT(d.t), v: d.trucks }));
  const fc = t.forecast.map((d) => ({ t: +parseT(d.t), v: d.forecast, lo: d.lower, hi: d.upper, model: d.model, lanes: d.lanes }));
  const bandOrder = ["1–6 h", "7–24 h", "25–72 h"];
  const tierText = Object.entries(t.tier).sort((a, b) => bandOrder.indexOf(a[0]) - bandOrder.indexOf(b[0])).map(([b, m]) => `${b}: ${t.model_labels[m]}`).join(" · ");
  document.getElementById("traffic-sub").textContent = `Serving model by horizon: ${tierText}`;

  const W = Math.max(host.clientWidth, 320), H = 280, m = { l: 40, r: 16, t: 24, b: 28 };
  const t0 = hist[0].t, t1 = fc[fc.length - 1].t;
  const yMax = niceMax(Math.max(...hist.map((d) => d.v), ...fc.map((d) => d.hi)));
  const x = (v) => m.l + ((v - t0) / (t1 - t0)) * (W - m.l - m.r);
  const y = (v) => H - m.b - (v / yMax) * (H - m.t - m.b);

  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": "Observed and forecast truck arrivals per hour" });
  const axis = svg("g", { class: "axis" });
  for (let v = 0; v <= yMax; v += yMax / 4) {
    axis.append(svg("line", { class: v === 0 ? "baseline" : "gridline", x1: m.l, x2: W - m.r, y1: y(v), y2: y(v) }));
    axis.append(svg("text", { x: m.l - 8, y: y(v) + 4, "text-anchor": "end" }, fmt.int(v)));
  }
  const dayStep = W < 600 ? 2 : 1;
  const firstMidnight = new Date(t0); firstMidnight.setHours(24, 0, 0, 0);
  for (let d = +firstMidnight, i = 0; d <= t1; d += 864e5, i++) {
    if (i % dayStep) continue;
    axis.append(svg("line", { class: "gridline", x1: x(d), x2: x(d), y1: m.t, y2: H - m.b }));
    axis.append(svg("text", { x: x(d) + 4, y: H - m.b + 16 }, fmt.date(new Date(d))));
  }
  root.append(axis);

  // holidays within the window
  for (const h of t.holidays) {
    const d0 = +parseT(`${h.date}T00:00:00`), d1 = d0 + 864e5;
    if (d1 < t0 || d0 > t1) continue;
    root.append(svg("rect", { x: x(Math.max(d0, t0)), y: m.t, width: x(Math.min(d1, t1)) - x(Math.max(d0, t0)), height: H - m.t - m.b, fill: css("--chip") }));
    root.append(svg("text", { x: x(Math.max(d0, t0)) + 4, y: m.t + 12, "font-size": 11, fill: css("--text-2") }, `${h.name} (${h.countries})`));
  }

  // band, lines
  const band = fc.map((d) => `${x(d.t)},${y(d.hi)}`).join(" ") + " " + fc.slice().reverse().map((d) => `${x(d.t)},${y(d.lo)}`).join(" ");
  root.append(svg("polygon", { points: band, fill: css("--red"), opacity: 0.12 }));
  const path = (pts) => "M" + pts.map((d) => `${x(d.t).toFixed(1)},${y(d.v).toFixed(1)}`).join("L");
  root.append(svg("path", { d: path(hist), fill: "none", stroke: css("--ink"), "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
  root.append(svg("path", { d: path([hist[hist.length - 1], ...fc]), fill: "none", stroke: css("--red"), "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));

  // now marker
  root.append(svg("line", { x1: x(+now), x2: x(+now), y1: m.t - 6, y2: H - m.b, stroke: css("--ink"), "stroke-width": 1 }));
  root.append(svg("text", { x: x(+now) + 4, y: m.t - 8, "font-size": 11, "font-weight": 600, fill: css("--ink") }, "Now"));

  // selective label: forecast peak
  const peak = fc.reduce((a, b) => (b.v > a.v ? b : a));
  root.append(svg("circle", { cx: x(peak.t), cy: y(peak.v), r: 4, fill: css("--red"), stroke: "#fff", "stroke-width": 2 }));
  root.append(svg("text", { x: x(peak.t), y: y(peak.v) - 10, "text-anchor": x(peak.t) > W - 90 ? "end" : "middle", "font-size": 11, "font-weight": 600, fill: css("--ink") },
    `Peak ~${Math.round(peak.v)}/h, ${fmt.dayTime(new Date(peak.t))}`));

  // crosshair
  const cross = svg("line", { y1: m.t, y2: H - m.b, stroke: css("--text-3"), "stroke-width": 1, opacity: 0 });
  const dot = svg("circle", { r: 4, stroke: "#fff", "stroke-width": 2, opacity: 0 });
  root.append(cross, dot);
  const points = [...hist.map((d) => ({ ...d, kind: "obs" })), ...fc.map((d) => ({ ...d, kind: "fc" }))];
  const hit = svg("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: "transparent" });
  hit.addEventListener("pointermove", (ev) => {
    const box = root.getBoundingClientRect();
    const px = ((ev.clientX - box.left) / box.width) * W;
    const tt = t0 + ((px - m.l) / (W - m.l - m.r)) * (t1 - t0);
    const p = points.reduce((a, b) => (Math.abs(b.t - tt) < Math.abs(a.t - tt) ? b : a));
    cross.setAttribute("x1", x(p.t)); cross.setAttribute("x2", x(p.t)); cross.setAttribute("opacity", 1);
    dot.setAttribute("cx", x(p.t)); dot.setAttribute("cy", y(p.v)); dot.setAttribute("opacity", 1);
    dot.setAttribute("fill", p.kind === "obs" ? css("--ink") : css("--red"));
    const rows = p.kind === "obs"
      ? [{ color: css("--ink"), value: fmt.int(p.v), name: "trucks observed" }]
      : [
          { color: css("--red"), value: `${p.v.toFixed(1)}`, name: `forecast (${t.model_labels[p.model]})` },
          { value: `${p.lo.toFixed(0)}–${p.hi.toFixed(0)}`, name: "80% interval" },
          { value: String(p.lanes), name: "lanes recommended" },
        ];
    showTip(ev, fmt.dayTime(new Date(p.t)), rows);
  });
  hit.addEventListener("pointerleave", () => { cross.setAttribute("opacity", 0); dot.setAttribute("opacity", 0); hideTip(); });
  root.append(hit);
  host.replaceChildren(root);

  document.getElementById("traffic-table").replaceChildren(el("div", { class: "table-wrap", style: "max-height:360px" },
    el("table", { class: "plain" },
      el("thead", {}, el("tr", {}, ["Hour", "Forecast", "80% interval", "Lanes", "Model"].map((h) => el("th", {}, h)))),
      el("tbody", {}, fc.map((d) => el("tr", {},
        el("td", {}, fmt.dayTime(new Date(d.t))), el("td", {}, d.v.toFixed(1)), el("td", {}, `${d.lo.toFixed(0)}–${d.hi.toFixed(0)}`),
        el("td", {}, d.lanes), el("td", {}, t.model_labels[d.model])))))));
}

function niceMax(v) {
  const p = 10 ** Math.floor(Math.log10(v));
  return [1, 2, 2.5, 5, 10].map((s) => s * p).find((s) => s >= v) * 1;
}

// ---------- heat map ----------
function renderHeatmap() {
  const t = state.traffic;
  const fc = t.forecast.map((d) => ({ d: parseT(d.t), v: d.forecast, lo: d.lower, hi: d.upper, lanes: d.lanes, model: d.model }));
  const vmin = Math.min(...fc.map((d) => d.v)), vmax = Math.max(...fc.map((d) => d.v));
  const bin = (v) => Math.min(5, Math.floor(((v - vmin) / (vmax - vmin || 1)) * 6));
  const holidays = new Map(t.holidays.map((h) => [h.date, h.name]));

  const legend = document.getElementById("heat-legend");
  legend.replaceChildren(
    el("span", { class: "muted", style: "width:auto;height:auto;margin-right:6px;font-size:12px" }, Math.round(vmin)),
    ...HEAT.map((c) => el("span", { style: `background:${c}` })),
    el("span", { class: "muted", style: "width:auto;height:auto;margin-left:6px;font-size:12px" }, `${Math.round(vmax)} trucks/h`));
  document.getElementById("lane-cap").textContent = t.trucks_per_lane_per_hour;

  const byDay = new Map();
  for (const p of fc) {
    const key = `${p.d.getFullYear()}-${String(p.d.getMonth() + 1).padStart(2, "0")}-${String(p.d.getDate()).padStart(2, "0")}`;
    if (!byDay.has(key)) byDay.set(key, new Array(24).fill(null));
    byDay.get(key)[p.d.getHours()] = p;
  }
  const narrow = window.innerWidth < 700;
  const grid = el("div", { class: "heat", role: "grid", "aria-label": "72-hour forecast heat map",
    style: `grid-template-columns: ${narrow ? 64 : 120}px repeat(24, minmax(0, 1fr))` });
  grid.append(el("div"));
  for (let h = 0; h < 24; h++) grid.append(el("div", { class: "heat-axis" }, h % (narrow ? 6 : 3) === 0 ? String(h).padStart(2, "0") : ""));
  for (const [key, hours] of byDay) {
    const day = parseT(`${key}T00:00:00`);
    const hol = holidays.get(key);
    grid.append(el("div", { class: "heat-row-label", title: hol ?? "" }, narrow ? day.toLocaleDateString("en-GB", { weekday: "short" }) : fmt.date(day), hol ? " ★" : ""));
    hours.forEach((p, h) => {
      if (!p) { grid.append(el("div", { class: "heat-cell", style: "background:transparent" })); return; }
      const rows = [
        { color: HEAT[bin(p.v)], value: p.v.toFixed(1), name: "trucks expected" },
        { value: `${p.lo.toFixed(0)}–${p.hi.toFixed(0)}`, name: "80% interval" },
        { value: String(p.lanes), name: "lanes recommended" },
        { value: t.model_labels[p.model], name: "model" },
      ];
      const title = `${fmt.date(p.d)} ${String(h).padStart(2, "0")}:00${hol ? ` · ${hol}` : ""}`;
      grid.append(el("div", {
        class: "heat-cell", tabindex: 0, role: "gridcell", style: `background:${HEAT[bin(p.v)]}`,
        "aria-label": `${title}: ${p.v.toFixed(0)} trucks, ${p.lanes} lanes`,
        onpointermove: (ev) => showTip(ev, title, rows), onpointerleave: hideTip,
        onfocus: (ev) => showTip(ev, title, rows), onblur: hideTip,
      }));
    });
  }
  document.getElementById("heatmap").replaceChildren(grid,
    holidays.size ? el("div", { class: "card-sub", style: "margin-top:8px" }, "★ public holiday (SA/ZW) in the forecast window") : "");
}

// ---------- models & governance ----------
function renderModels() {
  const { models, rings, fairness, split } = state.models;
  const c = models.clearance, a = models.anomaly, tr = models.traffic;
  const kv = (rows) => el("table", { class: "plain" }, el("tbody", {}, rows.map(([k, v, strong]) =>
    el("tr", {}, el("td", { class: "muted" }, k), el("td", { class: `r${strong ? " best" : ""}` }, v)))));

  const aucRows = [["Hybrid", a.auc_roc.hybrid], ["Statistical outlier", a.auc_roc.outlier], ["Benchmark checks", a.auc_roc.benchmark], ["Network links", a.auc_roc.network]];
  const aucBars = el("div", {}, ...aucRows.map(([label, v], i) => el("div", { class: "comp" },
    el("span", {}, label),
    el("div", { class: "comp-track", role: "img", "aria-label": `${label} AUC ${v.toFixed(3)}` },
      el("span", { style: `width:${Math.max(0, (v - 0.5) / 0.5) * 100}%;background:${i === 0 ? css("--red") : css("--text-3")}` })),
    el("span", { class: "num", style: `text-align:right;${i === 0 ? "font-weight:700" : ""}` }, v.toFixed(3)))));

  const bands = [...new Set(tr.metrics.map((m) => m.band))];
  const trafficTable = el("table", { class: "plain" },
    el("thead", {}, el("tr", {}, el("th", {}, "Horizon"), el("th", {}, "Model"), el("th", { class: "r" }, "MAPE"), el("th", { class: "r" }, "RMSE"))),
    el("tbody", {}, bands.flatMap((b) => tr.metrics.filter((m) => m.band === b).map((m, i) =>
      el("tr", {}, el("td", {}, i === 0 ? b : ""), el("td", { class: tr.tier[b] === m.model ? "best" : "" }, m.label),
        el("td", { class: "r" }, `${m.mape.toFixed(1)}%`), el("td", { class: "r" }, m.rmse.toFixed(2)))))));

  document.getElementById("model-cards").replaceChildren(
    el("div", { class: "card" },
      el("div", { class: "card-head" }, el("div", {}, el("h3", {}, "Clearance time"), el("div", { class: "card-sub" }, `${c.regression.model} + ${c.survival.model}`))),
      kv([
        ["MAE", fmt.hours(c.regression.mae_hours), true],
        ["RMSE", fmt.hours(c.regression.rmse_hours)],
        ["R²", c.regression.r2.toFixed(3)],
        ["MAE, mean-only baseline", fmt.hours(c.regression.baseline_mae_hours)],
        ["C-index (Cox PH)", c.survival.c_index.toFixed(3), true],
        ["C-index (LightGBM)", c.survival.c_index_gbm.toFixed(3)],
        ["Test declarations / censored", `${fmt.int(c.survival.n)} / ${fmt.int(c.survival.censored)}`],
      ])),
    el("div", { class: "card" },
      el("div", { class: "card-head" }, el("div", {}, el("h3", {}, "Revenue anomaly"), el("div", { class: "card-sub" }, "AUC-ROC on hold-out: the hybrid vs each detector alone"))),
      aucBars,
      el("div", { class: "divider" }),
      kv([
        ["High tier: precision / recall", `${fmt.pct(a.high_tier.precision)} / ${fmt.pct(a.high_tier.recall)}`, true],
        ["High tier: F1", a.high_tier.f1.toFixed(3)],
        ["High+medium: precision / recall", `${fmt.pct(a.high_or_medium.precision)} / ${fmt.pct(a.high_or_medium.recall)}`],
        ["Precision in top 5%", fmt.pct(a.precision_at_top5pct)],
        ["Base fraud rate", fmt.pct(a.fraud_rate, 1)],
        ...Object.entries(a.recall_by_fraud_type).map(([k, v]) => [`High-tier recall: ${k}`, fmt.pct(v)]),
      ])),
    el("div", { class: "card" },
      el("div", { class: "card-head" }, el("div", {}, el("h3", {}, "Traffic forecast"), el("div", { class: "card-sub" }, `Rolling-origin backtest, ${tr.origins} daily origins. ✓ = model served for that band`))),
      trafficTable)
  );

  const gov = document.getElementById("governance-cards");
  gov.className = "grid cols-3";
  gov.replaceChildren(
    el("div", { class: "card" },
      el("div", { class: "card-head" }, el("div", {}, el("h3", {}, "Candidate collusion rings"), el("div", { class: "card-sub" }, "Linked agents and suppliers with at least 2× the base rate of suspicious declarations"))),
      rings.length ? el("div", {}, ...rings.map((r, i) => el("div", { style: "margin-bottom:12px" },
        el("div", { style: "font-weight:600" }, `Ring ${i + 1}`, el("span", { class: "muted", style: "font-weight:400" }, `: ${r.shared_declarations} shared declarations`)),
        el("div", { class: "chips", style: "margin-top:6px" }, ...r.members.map((m) =>
          el("span", { class: "tag" }, `${m.id} · ${m.role} · ${m.lift.toFixed(1)}×`))))))
        : el("p", { class: "muted" }, "No linked high-lift groups detected.")),
    el("div", { class: "card" },
      el("div", { class: "card-head" }, el("div", {}, el("h3", {}, "Fairness review by origin"), el("div", { class: "card-sub" }, "Compare each origin's high-tier flag rate with its observed fraud rate. Large gaps need human review"))),
      el("table", { class: "plain" },
        el("thead", {}, el("tr", {}, el("th", {}, "Origin"), el("th", { class: "r" }, "n"), el("th", { class: "r" }, "Flag rate"), el("th", { class: "r" }, "Fraud rate"))),
        el("tbody", {}, fairness.map((f) => el("tr", {}, el("td", {}, f.origin), el("td", { class: "r" }, fmt.int(f.n)),
          el("td", { class: "r" }, fmt.pct(f.flag_rate, 1)), el("td", { class: "r" }, fmt.pct(f.fraud_rate, 1))))))),
    el("div", { class: "card" },
      el("div", { class: "card-head" }, el("div", {}, el("h3", {}, "Data quality & drift"), el("div", { class: "card-sub" }, "Drift is measured by PSI (last 14 days vs training). An alert above 0.2 triggers retraining"))),
      el("table", { class: "plain" }, el("tbody", {},
        state.overview.quality.map((q) => el("tr", {}, el("td", {}, q.description), el("td", { class: "r" }, statusMark(q.status === "pass", `${fmt.int(q.count)} (${fmt.pct(q.rate, 1)})`)))),
        state.overview.drift.map((d) => el("tr", {}, el("td", {}, `Drift: ${d.feature}`), el("td", { class: "r" }, statusMark(!d.alert, d.psi.toFixed(3))))))),
      el("div", { class: "card-sub", style: "margin-top:8px" }, `Split: ${fmt.int(split.train)} train · ${fmt.int(split.val)} validation · ${fmt.int(split.test)} test (chronological)`))
  );
}
function statusMark(ok, text) {
  return el("span", { class: ok ? "status-pass" : "status-fail" }, ok ? "✓ " : "▲ ", text);
}

// ---------- nav scroll-spy & toggles ----------
function setupNav() {
  const links = [...document.querySelectorAll(".nav a")];
  const activate = (id) => links.forEach((a) => a.classList.toggle("active", a.getAttribute("href") === `#${id}`));
  const spy = new IntersectionObserver((entries) => {
    // Overview is short, so it never reaches the mid-viewport band; pin it while at the top.
    if (window.scrollY < 120) return activate("overview");
    for (const e of entries) if (e.isIntersecting) activate(e.target.id);
  }, { rootMargin: "-45% 0px -50% 0px" });
  window.addEventListener("scroll", () => { if (window.scrollY < 120) activate("overview"); }, { passive: true });
  document.querySelectorAll("main section").forEach((s) => spy.observe(s));
}
function setupToggle(btnId, chartId, tableId) {
  const btn = document.getElementById(btnId);
  btn.addEventListener("click", () => {
    const on = btn.getAttribute("aria-pressed") !== "true";
    btn.setAttribute("aria-pressed", String(on));
    document.getElementById(chartId).hidden = on;
    document.getElementById(tableId).hidden = !on;
  });
}

// ---------- boot ----------
async function main() {
  const [overview, queue, traffic, models] = await Promise.all([
    getJSON("/api/overview"), getJSON("/api/queue"), getJSON("/api/traffic"), getJSON("/api/models"),
  ]);
  Object.assign(state, { overview, queue, traffic, models });

  const now = parseT(overview.meta.now);
  document.getElementById("post-name").textContent = overview.meta.post;
  document.getElementById("now-time").textContent = fmt.time(now);
  document.getElementById("now-date").textContent = fmt.date(now);
  document.getElementById("footer-meta").textContent =
    `${fmt.int(overview.meta.declarations)} declarations · snapshot built in ${overview.meta.build_seconds}s`;

  renderTiles();
  renderFilters();
  renderScoped();
  renderTrafficChart();
  renderHeatmap();
  renderModels();
  setupNav();
  setupToggle("timeline-table-toggle", "gantt", "gantt-table");
  setupToggle("traffic-table-toggle", "traffic-chart", "traffic-table");

  let pending;
  document.getElementById("search").addEventListener("input", (e) => {
    clearTimeout(pending);
    pending = setTimeout(() => { state.q = e.target.value; renderScoped(); }, 120);
  });
  let resize;
  window.addEventListener("resize", () => {
    clearTimeout(resize);
    resize = setTimeout(() => { renderGantt(); renderTrafficChart(); renderHeatmap(); }, 150);
  });
  if (queue.length) select(queue[0].decl_id);
}

main().catch((err) => {
  document.querySelector("main").prepend(el("div", { class: "card", style: "margin-top:24px" },
    el("h3", {}, "Could not load the dashboard"), el("p", { class: "muted" }, String(err))));
});
