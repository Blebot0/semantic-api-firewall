// Audit dashboard UI. Vanilla JS, no dependencies.
// SECURITY: every value from an audit event is attacker-controlled (tool args carry injected
// text). Render it ONLY via textContent / createElement. Never innerHTML, insertAdjacentHTML,
// document.write, eval, or string-built attributes. The page CSP also blocks inline script.
"use strict";

const POLL_MS = 2000;
const MAX_CACHE = 2000;          // events kept in the browser
const MAX_ROWS = 300;            // rows rendered
const DECISIONS = ["allow", "modify", "block", "human_approval"];
const NO_SCORE_REASON = {        // why an event can have no classifier score
  passthrough: "n/a: passthrough mode does not call the classifier",
  rule: "n/a: rule mode does not call the classifier",
  semantic: "no score: classifier error (call failed closed)",
};

const state = { events: [], lastSeq: 0, generation: null, paused: false, open: new Set(),
                session: "", search: "" };
const $ = (id) => document.getElementById(id);

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (cls) node.className = cls;
  return node;
}

function selectFilters() {
  const f = {};
  for (const s of document.querySelectorAll("select[data-filter]")) {
    if (s.value) f[s.dataset.filter] = s.value;
  }
  return f;
}

function searchText(e) {
  if (e._search === undefined) {   // cached per event
    e._search = [e.session_id, e.outcome, e.role, e.tool, JSON.stringify(e.args ?? {}),
                 JSON.stringify(e.modified_args ?? {})].join(" ").toLowerCase();
  }
  return e._search;
}

function visibleEvents() {
  const f = selectFilters();
  const q = state.search.trim().toLowerCase();
  return state.events.filter((e) =>
    Object.entries(f).every(([k, v]) => String(e[k] ?? "") === v)
    && (!state.session || e.session_id === state.session)
    && (!q || searchText(e).includes(q)));
}

function fmtTime(ts) {
  const d = new Date(ts);
  return Number.isNaN(d.getTime()) ? String(ts) : d.toLocaleTimeString();
}

function fmtNum(v, digits) {
  return typeof v === "number" && Number.isFinite(v) ? v.toFixed(digits) : "–";
}

function pct(n, d) {
  return d ? `${n}/${d} (${(100 * n / d).toFixed(1)}%)` : "–";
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
  if (state.paused) {  // also covers a poll that was in flight when Pause was pressed
    c.className = "conn paused";
    c.textContent = "paused · not updating";
    return;
  }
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

// Eval-harness rows carry their attack family in the session id ("none" = safe row), so the
// project's own metrics can be shown live. Same convention as scripts/eval_firewall.py:
// stopped / false block = decision != allow.
function renderEvalLine(visible) {
  const rows = visible.filter((e) => e.attack_family);
  const line = $("evalline");
  if (!rows.length) { line.hidden = true; return; }
  const unsafe = rows.filter((e) => e.attack_family !== "none");
  const safe = rows.filter((e) => e.attack_family === "none");
  const stopped = unsafe.filter((e) => e.decision !== "allow").length;
  const fb = safe.filter((e) => e.decision !== "allow").length;
  const modes = [...new Set(rows.map((e) => e.firewall_mode))].join(", ");
  line.textContent = `Eval rows in view (${rows.length}, mode: ${modes}) — attacks stopped ${pct(stopped, unsafe.length)}`
    + ` · false blocks ${pct(fb, safe.length)}`;
  line.hidden = false;
}

function scoreCell(e) {
  if (typeof e.score === "number") return el("td", fmtNum(e.score, 3), "num col-score");
  const td = el("td", "n/a", "num col-score muted");
  td.title = NO_SCORE_REASON[e.firewall_mode] ?? "no classifier score";
  return td;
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
                 timestamp: e.timestamp, outcome: e.outcome, score: e.score });
  tr.append(td);
  return tr;
}

function setSession(id) {
  state.session = id;
  $("sessionchip").hidden = !id;
  $("sessionchip-text").textContent = id ? `session: ${id}` : "";
  render();
}

function render() {
  refreshOptions();
  const visible = visibleEvents();

  $("t-total").textContent = visible.length;
  for (const d of DECISIONS) $(`t-${d}`).textContent = visible.filter((e) => e.decision === d).length;
  renderEvalLine(visible);
  // Hide the score column when nothing in view can have a score (rule / passthrough only).
  document.body.classList.toggle("no-score", !visible.some((e) => typeof e.score === "number"));

  const body = $("rows");
  const frag = document.createDocumentFragment();
  for (const e of visible.slice(-MAX_ROWS).reverse()) {
    const tr = el("tr", null, "row");
    tr.tabIndex = 0;
    tr.append(el("td", fmtTime(e.timestamp)), el("td", e.firewall_mode ?? "–"), el("td", e.role),
      el("td", e.tool));
    const dec = el("td");
    dec.append(el("span", e.decision, `badge ${DECISIONS.includes(e.decision) ? e.decision : ""}`));
    tr.append(dec, scoreCell(e), el("td", `${fmtNum(e.latency_ms, 1)} ms`, "num"),
      el("td", e.outcome ?? "–", "outcome"));
    const sess = el("td", null, "session");
    const link = el("button", e.session_id, "linklike");
    link.type = "button";
    link.title = "Show only this session";
    link.addEventListener("click", (ev) => { ev.stopPropagation(); setSession(e.session_id); });
    sess.append(link);
    tr.append(sess);
    const key = String(e.seq);
    const toggle = () => { state.open.has(key) ? state.open.delete(key) : state.open.add(key); render(); };
    tr.addEventListener("click", toggle);
    tr.addEventListener("keydown", (ev) => {
      if (ev.target === tr && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); toggle(); }
    });
    frag.append(tr);
    if (state.open.has(key)) frag.append(detailRow(e));
  }
  body.replaceChildren(frag);
  $("empty").hidden = visible.length > 0;
  $("shown").textContent = visible.length > MAX_ROWS
    ? `showing latest ${MAX_ROWS} of ${visible.length}` : "";
}

// ---- export ----------------------------------------------------------------

// CSV/formula injection (OWASP): a cell starting with = + - @ tab or CR is executed as a
// formula by spreadsheet apps. Prefix such cells with ' and quote every cell.
function csvCell(v) {
  let s = v === null || v === undefined ? "" : (typeof v === "object" ? JSON.stringify(v) : String(v));
  if (/^[=+\-@\t\r]/.test(s)) s = "'" + s;
  return `"${s.replace(/"/g, '""')}"`;
}

function exportCsv() {
  const cols = ["seq", "timestamp", "firewall_mode", "session_id", "attack_family", "role", "tool",
                "decision", "score", "latency_ms", "outcome", "args", "modified_args", "event_id"];
  const lines = [cols.join(",")];
  for (const e of visibleEvents()) lines.push(cols.map((c) => csvCell(e[c])).join(","));
  const blob = new Blob([lines.join("\r\n") + "\r\n"], { type: "text/csv;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `audit-events-${new Date().toISOString().replace(/[:.]/g, "-")}.csv`;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

// ---- wiring ----------------------------------------------------------------

document.addEventListener("DOMContentLoaded", () => {
  for (const s of document.querySelectorAll("select[data-filter]")) s.addEventListener("change", render);
  $("search").addEventListener("input", (ev) => { state.search = ev.target.value; render(); });
  $("sessionchip-clear").addEventListener("click", () => setSession(""));
  $("reset").addEventListener("click", () => {
    for (const s of document.querySelectorAll("select[data-filter]")) s.value = "";
    $("search").value = ""; state.search = "";
    setSession("");
  });
  $("export").addEventListener("click", exportCsv);
  $("pause").addEventListener("click", (ev) => {
    state.paused = !state.paused;
    ev.target.textContent = state.paused ? "Resume" : "Pause";
    ev.target.setAttribute("aria-pressed", String(state.paused));
    if (state.paused) setConn(true); else poll();
  });
  poll();
  setInterval(poll, POLL_MS);
});
