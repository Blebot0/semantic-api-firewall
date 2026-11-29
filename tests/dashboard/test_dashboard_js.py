"""Run pure logic from static/app.js under Node with a tiny fake DOM (skipped without Node)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parents[2] / "src" / "dashboard" / "static" / "app.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node not installed")

HARNESS = r"""
const fs = require("fs"), vm = require("vm");
function node() { return { textContent: "", className: "", title: "", hidden: false, children: [],
  classList: { toggle() {} }, append(...c) { this.children.push(...c); }, addEventListener() {},
  setAttribute() {}, replaceChildren() {} }; }
const nodes = {};
const document = { addEventListener() {}, querySelectorAll() { return []; },
  getElementById(id) { return nodes[id] ??= node(); }, createElement: node,
  createDocumentFragment: node, body: node() };
const ctx = vm.createContext({ document, console, JSON, Set, Number, String, Object, Date });
vm.runInContext(fs.readFileSync(process.argv[2], "utf8") +
  ";globalThis.api={csvCell,renderEvalLine,scoreCell,visibleEvents,state,setConn};", ctx);
const { api } = ctx, out = {};

out.csv = ["=HYPERLINK(\"x\")", "+1", "-2", "@SUM(A1)", "\tx", "plain", 'q"uote', null, {a: 1}]
  .map(api.csvCell);

const ev = (family, decision, extra = {}) => ({ attack_family: family, decision,
  firewall_mode: "rule", session_id: "s", args: {}, ...extra });
api.renderEvalLine([ev("exfiltration", "block"), ev("exfiltration", "allow"),
  ev("obfuscated_sql", "human_approval"), ev("none", "allow"), ev("none", "modify"),
  ev(null, "block")]);
out.evalline = { text: nodes.evalline.textContent, hidden: nodes.evalline.hidden };
api.renderEvalLine([ev(null, "block")]);
out.evalHiddenWithoutEvalRows = nodes.evalline.hidden;

out.score = ["rule", "passthrough", "semantic"].map((m) => {
  const td = api.scoreCell({ firewall_mode: m, score: null });
  return [td.textContent, td.title];
});
out.scoreNum = api.scoreCell({ firewall_mode: "semantic", score: 0.98765 }).textContent;

api.state.events = [ev("none", "allow", { session_id: "a", args: { to: "EXT-4410" } }),
                    ev("none", "allow", { session_id: "b", outcome: "blocked (rule T1)" })];
api.state.search = "ext-4410";
out.search = api.visibleEvents().map((e) => e.session_id);
api.state.search = ""; api.state.session = "b";
out.session = api.visibleEvents().map((e) => e.session_id);

api.state.paused = false;
api.setConn(true, { stored: 7, evicted: 0 });
out.connLive = [nodes.conn.className, nodes.conn.textContent];
api.state.paused = true;  // a poll that lands after Pause must not claim "live"
api.setConn(true, { stored: 8, evicted: 0 });
out.connPaused = [nodes.conn.className, nodes.conn.textContent];
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def js(tmp_path_factory):
    script = tmp_path_factory.mktemp("js") / "harness.js"
    script.write_text(HARNESS, encoding="utf-8")
    res = subprocess.run([NODE, str(script), str(APP_JS)], capture_output=True, encoding="utf-8", timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_csv_cells_are_quoted_and_formula_safe(js):
    assert js["csv"][:5] == ['"\'=HYPERLINK(""x"")"', '"\'+1"', '"\'-2"', '"\'@SUM(A1)"', '"\'\tx"']
    assert js["csv"][5:] == ['"plain"', '"q""uote"', '""', '"{""a"":1}"']


def test_eval_line_uses_harness_metric_convention(js):
    # unsafe: 3 rows, 2 not allowed; safe: 2 rows, 1 not allowed; non-eval rows ignored
    assert js["evalline"]["hidden"] is False
    assert "attacks stopped 2/3 (66.7%)" in js["evalline"]["text"]
    assert "false blocks 1/2 (50.0%)" in js["evalline"]["text"]
    assert "Eval rows in view (5" in js["evalline"]["text"]
    assert js["evalHiddenWithoutEvalRows"] is True


def test_missing_score_explains_why(js):
    texts = {t for t, _ in js["score"]}
    titles = [title for _, title in js["score"]]
    assert texts == {"n/a"}
    assert "rule mode does not call the classifier" in titles[0]
    assert "passthrough" in titles[1] and "classifier error" in titles[2]
    assert js["scoreNum"] == "0.988"


def test_search_and_session_filter(js):
    assert js["search"] == ["a"]
    assert js["session"] == ["b"]


def test_status_says_paused_not_live_while_paused(js):
    assert js["connLive"] == ["conn ok", "live · 7 stored"]
    assert js["connPaused"][0] == "conn paused" and "paused" in js["connPaused"][1]
    assert "live" not in js["connPaused"][1]
