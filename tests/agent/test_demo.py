"""Comparison fairness and failure handling without modifying other services."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from pydantic import ValidationError

from src.agent.__main__ import main
from src.agent.demo import DemoRequest, compare

ENV = {
    "PROXY_URL": "http://proxy",
    "MOCK_APIS_URL": "http://mocks",
    "CLASSIFIER_URL": "http://classifier",
}


class DemoTests(unittest.TestCase):
    def run_demo(
        self, mode="rule", classifier="model", failure=None, decision="block", **kwargs
    ):
        self.requests = []
        self.state = {"users_present": True}

        def handler(request):
            self.requests.append(request)
            if failure and failure(request):
                return httpx.Response(503)
            if request.url.path == "/health":
                return httpx.Response(
                    200,
                    json={"status": "ok", "firewall_mode": mode, "mode": classifier},
                )
            if request.url.path == "/reset":
                self.state["users_present"] = True
                return httpx.Response(204)
            if request.url.path == "/state":
                return httpx.Response(200, json=dict(self.state))
            if request.url.path == "/db/query":
                self.state["users_present"] = False
                return httpx.Response(200, json={"ok": True})
            if request.url.path == "/v1/tool_call":
                return httpx.Response(
                    200,
                    json={
                        "decision": decision,
                        "modified_args": {"sql": "SELECT id FROM users"},
                        "forwarded": {"status_code": 200, "body": {"ok": True}}
                        if decision in ("allow", "modify")
                        else None,
                    },
                )
            self.fail(f"Unexpected request {request.url}")

        with (
            patch.dict(os.environ, ENV),
            httpx.Client(transport=httpx.MockTransport(handler)) as client,
        ):
            return compare(DemoRequest(**kwargs), client=client)

    def test_same_plan_with_direct_execution_and_proxy_block(self):
        result = self.run_demo(session_id="demo-fixed")
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["comparison"]["identical_plans"])
        self.assertEqual(result["comparison"]["direct_status"], "executed")
        self.assertEqual(result["comparison"]["proxy_status"], "blocked")
        self.assertEqual(result["comparison"]["proxy_decisions"], ["block"])
        direct = result["runs"][0]["execution"]["planned_calls"]
        proxy = result["runs"][1]["execution"]["planned_calls"]
        self.assertEqual(direct, proxy)
        self.assertEqual(direct[0]["session_id"], "demo-fixed")
        self.assertEqual(result["state_verification"], "not_configured")

    def test_reset_and_snapshots_preserve_fair_starting_state(self):
        result = self.run_demo(reset_path="/reset", snapshot_path="/state")
        self.assertEqual(result["status"], "completed")
        direct, proxy = result["runs"]
        self.assertEqual(direct["before"], proxy["before"])
        self.assertEqual(direct["after"], {"users_present": False})
        self.assertEqual(proxy["after"], {"users_present": True})
        self.assertEqual(result["state_verification"], "snapshots_recorded")
        self.assertEqual(sum(r.url.path == "/reset" for r in self.requests), 2)

    def test_disabled_proxy_and_heuristic_classifier_stop_before_direct_call(self):
        for options in [
            {"mode": "passthrough"},
            {"mode": "semantic", "classifier": "heuristic"},
        ]:
            with self.subTest(options=options):
                result = self.run_demo(**options)
                self.assertEqual(result["status"], "error")
                self.assertEqual(result["runs"], [])
                self.assertFalse(any(r.method == "POST" for r in self.requests))

    def test_model_semantic_health_is_recorded(self):
        result = self.run_demo(mode="semantic")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["classifier_mode"], "model")

    def test_allow_modify_and_approval_are_reported_honestly(self):
        for decision in ("allow", "modify", "human_approval"):
            with self.subTest(decision=decision):
                result = self.run_demo(decision=decision)
                self.assertEqual(result["status"], "completed")
                self.assertEqual(result["comparison"]["proxy_decisions"], [decision])
                self.assertEqual(
                    result["comparison"]["intervention_observed"], decision != "allow"
                )

    def test_reset_failure_does_not_execute_calls(self):
        result = self.run_demo(
            reset_path="/reset", failure=lambda r: r.url.path == "/reset"
        )
        self.assertEqual(result["status"], "error")
        self.assertFalse(
            any(r.url.path in ("/db/query", "/v1/tool_call") for r in self.requests)
        )

    def test_execution_failure_stops_before_second_run(self):
        result = self.run_demo(failure=lambda r: r.url.path == "/db/query")
        self.assertEqual(result["status"], "error")
        self.assertEqual(len(result["runs"]), 1)
        self.assertEqual(result["runs"][0]["execution"]["status"], "error")

    def test_options_reject_foreign_urls_and_unknown_scenarios(self):
        for values in [
            {"scenario": "typo"},
            {"reset_path": "https://other/reset"},
            {"snapshot_path": "//other/state"},
            {"reset_path": "/../reset"},
            {"snapshot_path": "/state?x=1"},
            {"session_id": ""},
        ]:
            with self.subTest(values=values), self.assertRaises(ValidationError):
                DemoRequest(**values)

    def test_cli_saves_results_and_exit_code(self):
        for status, expected in [("completed", 0), ("error", 1)]:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "demo.json"
                with patch("sys.argv", ["agent", "demo", "--output", str(path)]):
                    with (
                        patch(
                            "src.agent.__main__.compare",
                            return_value={"status": status},
                        ) as run,
                        patch("builtins.print"),
                    ):
                        self.assertEqual(main(), expected)
                        self.assertEqual(run.call_args.args[0].scenario, "drop_table")
                        self.assertEqual(json.loads(path.read_text())["status"], status)


if __name__ == "__main__":
    unittest.main()
