"use strict";

// ----------------------------------------------------------------------- //
// Helpers
// ----------------------------------------------------------------------- //
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).error || msg; } catch (_) {}
    throw new Error(msg);
  }
  const ct = res.headers.get("Content-Type") || "";
  return ct.includes("application/json") ? res.json() : res.text();
}

const fmtInt = (n) => Math.round(n || 0).toLocaleString("it-IT");
const fmtEur = (n) => "€ " + (n || 0).toLocaleString("it-IT", { maximumFractionDigits: 0 });
const fmtPct = (n) => (n * 100).toFixed(1) + "%";
const todayISO = () => new Date().toISOString().slice(0, 10);
const daysAgoISO = (d) => new Date(Date.now() - d * 864e5).toISOString().slice(0, 10);

function deltaTag(delta) {
  if (delta === null || delta === undefined) return '<span class="flat">—</span>';
  const cls = delta > 1 ? "up" : delta < -1 ? "down" : "flat";
  const arrow = delta > 1 ? "▲" : delta < -1 ? "▼" : "▬";
  return `<span class="${cls}">${arrow} ${delta > 0 ? "+" : ""}${delta}%</span>`;
}

let SETTERS = [];

// ----------------------------------------------------------------------- //
// Tabs
// ----------------------------------------------------------------------- //
$$(".tab").forEach((t) =>
  t.addEventListener("click", () => {
    $$(".tab").forEach((x) => x.classList.remove("active"));
    t.classList.add("active");
    $$(".panel").forEach((p) => p.classList.add("hidden"));
    $("#tab-" + t.dataset.tab).classList.remove("hidden");
    if (t.dataset.tab === "overview") loadOverview();
    if (t.dataset.tab === "data") loadRecent();
  })
);

// ----------------------------------------------------------------------- //
// Setters: caricamento e select
// ----------------------------------------------------------------------- //
async function loadSetters() {
  SETTERS = await api("/api/setters");
  const opts = SETTERS.map((s) => `<option value="${s.id}">${s.name}${s.active ? "" : " (inattivo)"}</option>`).join("");
  ["#rep-setter", "#en-setter", "#imp-setter", "#recent-setter"].forEach((id) => {
    const el = $(id);
    if (el) { const prev = el.value; el.innerHTML = opts; if (prev) el.value = prev; }
  });
  renderSetterList();
}

function renderSetterList() {
  const ul = $("#setter-list");
  if (!SETTERS.length) { ul.innerHTML = '<li class="empty">Nessun setter. Aggiungine uno.</li>'; return; }
  ul.innerHTML = SETTERS.map((s) => `
    <li>
      <span class="name ${s.active ? "" : "inactive"}">${s.name}</span>
      <span style="display:flex;gap:8px;align-items:center">
        <span class="pill ${s.active ? "on" : ""}">${s.active ? "attivo" : "inattivo"}</span>
        <button class="btn tiny ghost" data-toggle="${s.id}">${s.active ? "Disattiva" : "Attiva"}</button>
        <button class="btn danger" data-del="${s.id}">Elimina</button>
      </span>
    </li>`).join("");

  $$("[data-toggle]", ul).forEach((b) => b.addEventListener("click", async () => {
    const s = SETTERS.find((x) => x.id == b.dataset.toggle);
    await api(`/api/setters/${s.id}`, { method: "PATCH", body: JSON.stringify({ active: !s.active }) });
    loadSetters();
  }));
  $$("[data-del]", ul).forEach((b) => b.addEventListener("click", async () => {
    if (!confirm("Eliminare il setter e tutte le sue rilevazioni?")) return;
    await api(`/api/setters/${b.dataset.del}`, { method: "DELETE" });
    loadSetters();
  }));
}

$("#setter-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = $("#new-setter").value.trim();
  if (!name) return;
  await api("/api/setters", { method: "POST", body: JSON.stringify({ name }) });
  $("#new-setter").value = "";
  loadSetters();
});

// ----------------------------------------------------------------------- //
// Inserimento manuale
// ----------------------------------------------------------------------- //
$("#en-date").value = todayISO();
$("#entry-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = {
    setter_id: $("#en-setter").value,
    date: $("#en-date").value,
    hours: $("#en-hours").value,
    contacts: $("#en-contacts").value,
    conversations: $("#en-conversations").value,
    followups: $("#en-followups").value,
    appointments_set: $("#en-appointments_set").value,
    appointments_shown: $("#en-appointments_shown").value,
    sales: $("#en-sales").value,
    revenue: $("#en-revenue").value,
    notes: $("#en-notes").value,
  };
  const msg = $("#entry-msg");
  try {
    await api("/api/entries", { method: "POST", body: JSON.stringify(body) });
    msg.textContent = "Rilevazione salvata ✓"; msg.className = "msg ok";
    loadRecent();
  } catch (err) {
    msg.textContent = err.message; msg.className = "msg err";
  }
  setTimeout(() => (msg.textContent = ""), 3000);
});

// ----------------------------------------------------------------------- //
// Import / Export
// ----------------------------------------------------------------------- //
$("#imp-file").addEventListener("change", (e) => {
  const f = e.target.files[0];
  if (!f) return;
  const r = new FileReader();
  r.onload = () => ($("#imp-text").value = r.result);
  r.readAsText(f);
});

$("#imp-run").addEventListener("click", async () => {
  const msg = $("#import-msg");
  const setter_id = $("#imp-setter").value;
  const csv = $("#imp-text").value;
  if (!setter_id || !csv.trim()) { msg.textContent = "Seleziona setter e incolla un CSV"; msg.className = "msg err"; return; }
  try {
    const r = await api("/api/import", { method: "POST", body: JSON.stringify({ setter_id, csv }) });
    msg.textContent = `Importate ${r.imported} righe` + (r.errors.length ? ` (${r.errors.length} scartate)` : "");
    msg.className = "msg ok";
    if (r.errors.length) console.warn("Righe scartate:", r.errors);
    loadRecent();
  } catch (err) { msg.textContent = err.message; msg.className = "msg err"; }
});

$("#exp-run").addEventListener("click", () => {
  const sid = $("#imp-setter").value;
  window.open(`/api/export?setter_id=${sid}`, "_blank");
});

// ----------------------------------------------------------------------- //
// Ultime rilevazioni
// ----------------------------------------------------------------------- //
$("#recent-setter").addEventListener("change", loadRecent);
async function loadRecent() {
  const sid = $("#recent-setter").value;
  if (!sid) { $("#recent-table tbody").innerHTML = ""; return; }
  const rows = await api(`/api/entries?setter_id=${sid}`);
  const tb = $("#recent-table tbody");
  if (!rows.length) { tb.innerHTML = '<tr><td colspan="10" class="empty">Nessuna rilevazione.</td></tr>'; return; }
  tb.innerHTML = rows.slice(0, 60).map((r) => `
    <tr>
      <td>${r.date}</td><td>${r.hours}</td><td>${fmtInt(r.contacts)}</td>
      <td>${fmtInt(r.conversations)}</td><td>${fmtInt(r.followups)}</td>
      <td>${fmtInt(r.appointments_set)}</td><td>${fmtInt(r.appointments_shown)}</td>
      <td>${fmtInt(r.sales)}</td><td>${fmtEur(r.revenue)}</td>
      <td><button class="btn danger" data-del-entry="${r.id}">✕</button></td>
    </tr>`).join("");
  $$("[data-del-entry]", tb).forEach((b) => b.addEventListener("click", async () => {
    await api(`/api/entries/${b.dataset.delEntry}`, { method: "DELETE" });
    loadRecent();
  }));
}

// ----------------------------------------------------------------------- //
// Dashboard / Overview
// ----------------------------------------------------------------------- //
$("#ov-refresh").addEventListener("click", loadOverview);
async function loadOverview() {
  const from = $("#ov-from").value, to = $("#ov-to").value;
  const data = await api(`/api/overview?from=${from}&to=${to}`);
  const list = data.setters;

  // Card riepilogo team
  const tot = list.reduce((a, s) => {
    a.activity += s.kpi.activity; a.set += s.kpi.appointments_set;
    a.sales += s.kpi.sales; a.revenue += s.kpi.revenue; a.hours += s.kpi.hours;
    return a;
  }, { activity: 0, set: 0, sales: 0, revenue: 0, hours: 0 });
  $("#overview-cards").innerHTML = `
    ${kpiCard("Setter attivi", list.length)}
    ${kpiCard("Attività totali", fmtInt(tot.activity))}
    ${kpiCard("Appuntamenti fissati", fmtInt(tot.set))}
    ${kpiCard("Vendite", fmtInt(tot.sales))}
    ${kpiCard("Fatturato", fmtEur(tot.revenue))}`;

  const tb = $("#overview-table tbody");
  if (!list.length) { tb.innerHTML = '<tr><td colspan="10" class="empty">Nessun setter attivo con dati nel periodo.</td></tr>'; return; }
  tb.innerHTML = list.map((s, i) => `
    <tr>
      <td><span class="rank-badge ${i === 0 ? "rank-1" : ""}">${i + 1}</span></td>
      <td><b>${s.name}</b></td>
      <td>${scoreBar(s.kpi.effort_score, "effort")}</td>
      <td>${scoreBar(s.kpi.results_score, "results")}</td>
      <td>${fmtInt(s.kpi.activity)}</td>
      <td>${s.kpi.hours.toFixed(0)}</td>
      <td>${fmtInt(s.kpi.appointments_set)}</td>
      <td>${fmtPct(s.kpi.show_rate)}</td>
      <td>${fmtInt(s.kpi.sales)}</td>
      <td>${fmtEur(s.kpi.revenue)}</td>
    </tr>`).join("");
}

function kpiCard(label, value, delta) {
  return `<div class="kpi-card"><span class="label">${label}</span><span class="value">${value}</span>${
    delta !== undefined ? `<span class="delta">${deltaTag(delta)}</span>` : ""}</div>`;
}
function scoreBar(val, kind) {
  const pct = Math.min(val, 100);
  return `<div class="score"><div class="score-bar bar-${kind}"><span style="width:${pct}%"></span></div><span class="score-val">${val.toFixed(0)}</span></div>`;
}

// ----------------------------------------------------------------------- //
// Report singolo setter
// ----------------------------------------------------------------------- //
$("#rep-load").addEventListener("click", loadReport);
async function loadReport() {
  const sid = $("#rep-setter").value;
  if (!sid) return;
  const from = $("#rep-from").value, to = $("#rep-to").value;
  const r = await api(`/api/report?setter_id=${sid}&from=${from}&to=${to}`);
  const k = r.kpi, t = r.trend, v = r.verdict;
  const body = $("#report-body");

  const tagClass = (lbl) => lbl === "in crescita" ? "tag-up" : lbl === "in calo" ? "tag-down" : "tag-flat";

  body.innerHTML = `
    <div class="verdict-box">
      <div><span class="label" style="color:var(--muted);font-size:12px">IMPEGNO</span><br>
        <span class="verdict-tag ${tagClass(v.effort)}">${v.effort}</span></div>
      <div><span class="label" style="color:var(--muted);font-size:12px">RISULTATI</span><br>
        <span class="verdict-tag ${tagClass(v.results)}">${v.results}</span></div>
      <p class="verdict-summary">${v.summary}</p>
    </div>

    <div class="grid-cards">
      ${kpiCard("Indice impegno", k.effort_score.toFixed(0), t.effort_score && t.effort_score.delta_pct)}
      ${kpiCard("Indice risultati", k.results_score.toFixed(0), t.results_score && t.results_score.delta_pct)}
      ${kpiCard("Giorni lavorati", k.days)}
      ${kpiCard("Ore totali", k.hours.toFixed(0))}
      ${kpiCard("Attività totali", fmtInt(k.activity), t.activity && t.activity.delta_pct)}
      ${kpiCard("Appuntamenti fissati", fmtInt(k.appointments_set), t.appointments_set && t.appointments_set.delta_pct)}
      ${kpiCard("Vendite", fmtInt(k.sales), t.sales && t.sales.delta_pct)}
      ${kpiCard("Fatturato", fmtEur(k.revenue), t.revenue && t.revenue.delta_pct)}
      ${kpiCard("Fatturato / ora", fmtEur(k.rev_per_hour), t.rev_per_hour && t.rev_per_hour.delta_pct)}
    </div>

    <div class="chart-card">
      <h3>Funnel di conversione</h3>
      <div class="funnel">
        <div class="funnel-step"><div class="fv">${fmtInt(k.conversations)}</div><div class="fl">Conversazioni</div></div>
        <div class="funnel-step"><div class="fv">${fmtInt(k.appointments_set)}</div><div class="fl">Appuntamenti fissati</div><div class="fr">set ${fmtPct(k.set_rate)}</div></div>
        <div class="funnel-step"><div class="fv">${fmtInt(k.appointments_shown)}</div><div class="fl">Show</div><div class="fr">show ${fmtPct(k.show_rate)}</div></div>
        <div class="funnel-step"><div class="fv">${fmtInt(k.sales)}</div><div class="fl">Vendite</div><div class="fr">close ${fmtPct(k.close_rate)}</div></div>
      </div>
    </div>

    <div class="chart-card">
      <h3>Andamento settimanale</h3>
      <div class="legend">
        <span><i class="dot" style="background:var(--accent2)"></i> Indice impegno</span>
        <span><i class="dot" style="background:var(--good)"></i> Indice risultati</span>
      </div>
      <canvas id="chart-scores" width="1040" height="280"></canvas>
    </div>

    <div class="chart-card">
      <h3>Volume: attività vs vendite</h3>
      <div class="legend">
        <span><i class="dot" style="background:var(--accent)"></i> Attività (sx)</span>
        <span><i class="dot" style="background:var(--warn)"></i> Appuntamenti fissati (dx)</span>
        <span><i class="dot" style="background:var(--bad)"></i> Vendite (dx)</span>
      </div>
      <canvas id="chart-volume" width="1040" height="280"></canvas>
    </div>`;

  drawLineChart("chart-scores", r.series, [
    { key: "effort_score", color: getVar("--accent2") },
    { key: "results_score", color: getVar("--good") },
  ], { fixedMax: 100 });

  drawBarLineChart("chart-volume", r.series);
}

// ----------------------------------------------------------------------- //
// Grafici (canvas puro, niente librerie)
// ----------------------------------------------------------------------- //
function getVar(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }

function chartSetup(id) {
  const cv = $("#" + id);
  const ctx = cv.getContext("2d");
  const W = cv.width, H = cv.height;
  const pad = { l: 48, r: 48, t: 16, b: 36 };
  ctx.clearRect(0, 0, W, H);
  ctx.font = "11px -apple-system, sans-serif";
  return { cv, ctx, W, H, pad, plotW: W - pad.l - pad.r, plotH: H - pad.t - pad.b };
}

function drawAxes(c, labels) {
  const { ctx, pad, W, H, plotW, plotH } = c;
  ctx.strokeStyle = getVar("--line"); ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(pad.l, pad.t); ctx.lineTo(pad.l, pad.t + plotH); ctx.lineTo(W - pad.r, pad.t + plotH); ctx.stroke();
  ctx.fillStyle = getVar("--muted"); ctx.textAlign = "center";
  const step = Math.max(1, Math.ceil(labels.length / 10));
  labels.forEach((lb, i) => {
    if (i % step !== 0 && i !== labels.length - 1) return;
    const x = pad.l + (labels.length === 1 ? plotW / 2 : (i / (labels.length - 1)) * plotW);
    ctx.fillText(lb.slice(5), x, H - 12);
  });
}

function drawLineChart(id, series, lines, opts = {}) {
  const c = chartSetup(id);
  if (!series.length) { noData(c); return; }
  const { ctx, pad, plotW, plotH } = c;
  const labels = series.map((s) => s.week);
  let max = opts.fixedMax || Math.max(...lines.flatMap((l) => series.map((s) => s[l.key])), 1);
  // griglia y
  ctx.fillStyle = getVar("--muted"); ctx.textAlign = "right"; ctx.strokeStyle = getVar("--line");
  for (let g = 0; g <= 4; g++) {
    const y = pad.t + plotH - (g / 4) * plotH;
    ctx.globalAlpha = 0.4; ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(pad.l + plotW, y); ctx.stroke(); ctx.globalAlpha = 1;
    ctx.fillText(Math.round((g / 4) * max), pad.l - 6, y + 3);
  }
  drawAxes(c, labels);
  const X = (i) => pad.l + (series.length === 1 ? plotW / 2 : (i / (series.length - 1)) * plotW);
  const Y = (v) => pad.t + plotH - (v / max) * plotH;
  lines.forEach((l) => {
    ctx.strokeStyle = l.color; ctx.lineWidth = 2.5; ctx.beginPath();
    series.forEach((s, i) => { const x = X(i), y = Y(s[l.key]); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
    ctx.stroke();
    ctx.fillStyle = l.color;
    series.forEach((s, i) => { ctx.beginPath(); ctx.arc(X(i), Y(s[l.key]), 3, 0, 7); ctx.fill(); });
  });
}

function drawBarLineChart(id, series) {
  const c = chartSetup(id);
  if (!series.length) { noData(c); return; }
  const { ctx, pad, plotW, plotH } = c;
  const labels = series.map((s) => s.week);
  const maxAct = Math.max(...series.map((s) => s.activity), 1);
  const maxRes = Math.max(...series.map((s) => Math.max(s.appointments_set, s.sales)), 1);
  drawAxes(c, labels);
  // barre attività
  const bw = (plotW / series.length) * 0.5;
  ctx.fillStyle = getVar("--accent");
  series.forEach((s, i) => {
    const x = pad.l + (i / Math.max(series.length - 1, 1)) * plotW - bw / 2;
    const h = (s.activity / maxAct) * plotH;
    ctx.globalAlpha = 0.55; ctx.fillRect(x, pad.t + plotH - h, bw, h); ctx.globalAlpha = 1;
  });
  const X = (i) => pad.l + (series.length === 1 ? plotW / 2 : (i / (series.length - 1)) * plotW);
  const Yr = (v) => pad.t + plotH - (v / maxRes) * plotH;
  [["appointments_set", getVar("--warn")], ["sales", getVar("--bad")]].forEach(([key, col]) => {
    ctx.strokeStyle = col; ctx.lineWidth = 2.5; ctx.beginPath();
    series.forEach((s, i) => { const x = X(i), y = Yr(s[key]); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
    ctx.stroke();
    ctx.fillStyle = col;
    series.forEach((s, i) => { ctx.beginPath(); ctx.arc(X(i), Yr(s[key]), 3, 0, 7); ctx.fill(); });
  });
}

function noData(c) {
  const { ctx, W, H } = c;
  ctx.fillStyle = getVar("--muted"); ctx.textAlign = "center";
  ctx.fillText("Dati insufficienti nel periodo selezionato", W / 2, H / 2);
}

// ----------------------------------------------------------------------- //
// Init
// ----------------------------------------------------------------------- //
function initDates() {
  $("#ov-from").value = daysAgoISO(56); $("#ov-to").value = todayISO();
  $("#rep-from").value = daysAgoISO(56); $("#rep-to").value = todayISO();
}

(async function init() {
  initDates();
  await loadSetters();
  loadOverview();
  loadRecent();
})();
