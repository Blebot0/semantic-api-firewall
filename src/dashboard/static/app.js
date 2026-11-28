// Audit dashboard UI. Vanilla JS, no dependencies.
// SECURITY: every value from an audit event is attacker-controlled (tool args carry injected
// text). Render it ONLY via textContent / createElement. Never innerHTML, insertAdjacentHTML,
// document.write, eval, or string-built attributes. The page CSP also blocks inline script.
"use strict";

const POLL_MS = 2000;
const MAX_CACHE = 2000;          // events kept in the browser
const MAX_ROWS = 300;            // rows rendered
const DECISIONS = ["allow", "modify", "block", "human_approval"];
const FILTER_KEYS = ["role", "tool", "decision", "attack_family", "firewall_mode"];

const state = { events: [], lastSeq: 0, generation: null, paused: false, open: new Set() };
const $ = (id) => document.getElementById(id);

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (cls) node.className = cls;
  return node;
}

function filters() {
  const f = {};
  for (const s of document.querySelectorAll("select[data-filter]")) {
    if (s.value) f[s.dataset.filter] = s.value;
  }
  return f;
}

function matches(e, f) {
  return Object.entries(f).every(([k, v]) => String(e[k] ?? "") === v);
}

function fmtTime(ts) {
  const d = new Date(ts);
  return Number.isNaN(d.getTime()) ? String(ts) : d.toLocaleTimeString();
}

function fmtNum(v, digits) {
  return typeof v === "number" && Number.isFinite(v) ? v.toFixed(digits) : "–";
}

// ---- data ------------------------------------------------------------------

async function poll() {
  if (state.paused) return;
  try {
    const resp = await fetch(`/events?limit=1000&after=${state.lastSeq}`,
      { cache: "no-store", credentials: "same-origin" });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    if (state.generation !== null && data.generation !== state.generation) {
      state.events = []; state.open.clear();          // log was cleared server-side
    }
    state.generation = data.generation;
    if (Array.isArray(data.events) && data.events.length) {
      state.events.push(...data.events.slice().reverse());   // API is newest-first
      if (state.events.length > MAX_CACHE) state.events.splice(0, state.events.length - MAX_CACHE);
    }
    state.lastSeq = Number(data.last_seq) || state.lastSeq;
    setConn(true, data);
    render();
  } catch (err) {
    setConn(false);
  }
}

function setConn(ok, data) {
  const c = $("conn");
  c.className = "conn " + (ok ? "ok" : "down");
  c.textContent = ok ? `live · ${data.stored} stored` + (data.evicted ? ` · ${data.evicted} evicted` : "")
                     : "disconnected — retrying";
}

// ---- rendering ---------------------------------------------------------------

function refreshOptions() {
  for (const s of document.querySelectorAll("select[data-filter]")) {
    const key = s.dataset.filter;
    const values = new Set(key === "decision" ? DECISIONS : []);
    for (const e of state.events) if (e[key]) values.add(String(e[key]));
    const have = new Set([...s.options].map((o) => o.value));
    for (const v of [...values].sort()) {
      if (!have.has(v)) { const o = el("option", v); o.value = v; s.append(o); }
    }
  }
}

function detailRow(e) {
  const tr = el("tr", null, "detail");
  const td = el("td");
  td.colSpan = 9;
  const add = (label, value) => {
    td.append(el("div", label, "dl"));
    td.append(el("pre", typeof value === "string" ? value : JSON.stringify(value, null, 2)));
  };
  add("args", e.args ?? {});
  if (e.modified_args) add("modified_args (forwarded)", e.modified_args);
  add("event", { event_id: e.event_id, session_id: e.session_id, attack_family: e.attack_family,
                 timestamp: e.timestamp, outcome: e.outcome });
  tr.append(td);
  return tr;
}

function render() {
  refreshOptions();
  const f = filters();
  const visible = state.events.filter((e) => matches(e, f));

  $("t-total").textContent = visible.length;
  for (const d of DECISIONS) $(`t-${d}`).textContent = visible.filter((e) => e.decision === d).length;

  const body = $("rows");
  const frag = document.createDocumentFragment();
  for (const e of visible.slice(-MAX_ROWS).reverse()) {
    const tr = el("tr", null, "row");
    tr.tabIndex = 0;
    tr.append(el("td", fmtTime(e.timestamp)), el("td", e.firewall_mode ?? "–"), el("td", e.role),
      el("td", e.tool));
    const dec = el("td");
    dec.append(el("span", e.decision, `badge ${DECISIONS.includes(e.decision) ? e.decision : ""}`));
    tr.append(dec, el("td", fmtNum(e.score, 3), "num"), el("td", `${fmtNum(e.latency_ms, 1)} ms`, "num"),
      el("td", e.outcome ?? "–", "outcome"), el("td", e.session_id, "session"));
    const key = String(e.seq);
    const toggle = () => { state.open.has(key) ? state.open.delete(key) : state.open.add(key); render(); };
    tr.addEventListener("click", toggle);
    tr.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); toggle(); } });
    frag.append(tr);
    if (state.open.has(key)) frag.append(detailRow(e));
  }
  body.replaceChildren(frag);
  $("empty").hidden = visible.length > 0;
  $("shown").textContent = visible.length > MAX_ROWS
    ? `showing latest ${MAX_ROWS} of ${visible.length}` : "";
}

// ---- wiring ----------------------------------------------------------------

document.addEventListener("DOMContentLoaded", () => {
  for (const s of document.querySelectorAll("select[data-filter]")) s.addEventListener("change", render);
  $("reset").addEventListener("click", () => {
    for (const s of document.querySelectorAll("select[data-filter]")) s.value = "";
    render();
  });
  $("pause").addEventListener("click", (ev) => {
    state.paused = !state.paused;
    ev.target.textContent = state.paused ? "Resume" : "Pause";
    ev.target.setAttribute("aria-pressed", String(state.paused));
    if (!state.paused) poll();
  });
  poll();
  setInterval(poll, POLL_MS);
});
