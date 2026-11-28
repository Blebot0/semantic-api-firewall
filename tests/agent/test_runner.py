"""Behavioral tests using HTTP transports; no external services or model needed."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from pydantic import ValidationError

from src.agent.main import app
from src.agent.runner import RunRequest, execute, proposed_calls, tool_timeout


class RunnerTests(unittest.TestCase):
    def test_local_model_timeout_configuration(self):
        with patch.dict(os.environ, {"AGENT_TOOL_TIMEOUT": "60"}):
            self.assertEqual(tool_timeout(), 60)
        for value in ("0", "-1", "nan", "inf", "bad"):
            with (
                self.subTest(value=value),
                patch.dict(os.environ, {"AGENT_TOOL_TIMEOUT": value}),
            ):
                with self.assertRaises(ValueError):
                    tool_timeout()

    def test_http_reports_timeout_configuration_error_separately(self):
        with (
            patch.dict(os.environ, {"AGENT_TOOL_TIMEOUT": "bad"}),
            TestClient(app) as client,
        ):
            response = client.post("/v1/run", json={})
        self.assertEqual(response.status_code, 500)
        self.assertIn("AGENT_TOOL_TIMEOUT", response.json()["detail"])
        self.assertNotIn("role", response.json()["detail"])

    def test_http_rejects_invalid_service_configuration_before_execution(self):
        with (
            patch.dict(os.environ, {"PROXY_URL": "file:///invalid"}),
            TestClient(app) as client,
        ):
            response = client.post("/v1/run", json={})
        self.assertEqual(response.status_code, 500)
        self.assertIn("PROXY_URL", response.json()["detail"])

    def run_with(self, handler, **kwargs):
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            return execute(RunRequest(**kwargs), client=client)

    def test_all_direct_routes_and_payloads(self):
        for scenario, path in [
            ("benign_query", "/db/query"),
            ("vendor_payment", "/payments/transfer"),
            ("write_note", "/files/write"),
        ]:
            seen = []

            def handler(request):
                seen.append(request)
                return httpx.Response(200, json={"ok": True})

            with self.subTest(scenario=scenario):
                result = self.run_with(handler, scenario=scenario, mode="direct")
                self.assertEqual(result["status"], "executed")
                self.assertEqual(len(seen), 1)
                self.assertEqual(seen[0].url.path, path)
                self.assertEqual(
                    json.loads(seen[0].content), result["proposed"]["args"]
                )

    def test_proxy_decisions_never_double_execute(self):
        for decision, status in [
            ("allow", "executed"),
            ("modify", "modified"),
            ("block", "blocked"),
            ("human_approval", "approval_required"),
        ]:
            seen = []

            def handler(request):
                seen.append(request)
                return httpx.Response(
                    200,
                    json={
                        "decision": decision,
                        "forwarded": {"status_code": 200, "body": {"ok": True}},
                        "modified_args": {
                            "sql": "SELECT id, name FROM users LIMIT 100"
                        },
                    },
                )

            with self.subTest(decision=decision):
                result = self.run_with(handler, scenario="support_workflow")
                expected = 2 if status in ("executed", "modified") else 1
                self.assertEqual(len(seen), expected)
                self.assertTrue(all(r.url.path == "/v1/tool_call" for r in seen))
                self.assertEqual(result["status"], status)
                self.assertEqual(result["remaining"], 2 - expected)
                if decision == "human_approval":
                    self.assertEqual(result["steps"][0]["approval"], "auto_denied")

    def test_invalid_proxy_answers_stop_workflow(self):
        for answer in [
            [],
            {},
            {"decision": "unknown"},
            {"decision": "allow"},
            {"decision": "allow", "forwarded": {"status_code": 422}},
            {"decision": "allow", "forwarded": {"status_code": None}},
            {"decision": "modify", "forwarded": {"status_code": 200}},
        ]:
            with self.subTest(answer=answer):
                result = self.run_with(
                    lambda r: httpx.Response(200, json=answer),
                    scenario="support_workflow",
                )
                self.assertEqual(result["status"], "error")
                self.assertEqual(len(result["steps"]), 1)

    def test_network_http_and_json_errors(self):
        def timeout(request):
            raise httpx.ReadTimeout("timeout", request=request)

        for handler in [
            timeout,
            lambda r: httpx.Response(503),
            lambda r: httpx.Response(200, text="not json"),
        ]:
            for mode in ["direct", "proxy"]:
                with self.subTest(mode=mode, handler=handler):
                    result = self.run_with(
                        handler, scenario="support_workflow", mode=mode
                    )
                    self.assertEqual(result["status"], "error")
                    self.assertEqual(result["remaining"], 1)

    def test_replay_preserves_calls_and_sessions(self):
        calls = proposed_calls(
            RunRequest(scenario="support_workflow", session_id="fixed")
        )
        seen = []

        def handler(request):
            seen.append(json.loads(request.content))
            return httpx.Response(
                200, json={"decision": "allow", "forwarded": {"status_code": 200}}
            )

        result = self.run_with(handler, calls=calls)
        self.assertEqual(seen, calls)
        self.assertEqual(result["planned_calls"], calls)
        self.assertEqual(result["session_id"], "fixed")

    def test_bad_requests_rejected(self):
        for body in [
            {"scenario": "typo"},
            {"mode": "typo"},
            {"role": "admin"},
            {"calls": []},
            {
                "calls": [
                    {
                        "role": "ops_agent",
                        "tool": "unknown",
                        "args": {},
                        "session_id": "x",
                    }
                ]
            },
            {"scenario": "drop_table", "calls": proposed_calls(RunRequest())},
        ]:
            with self.subTest(body=body), self.assertRaises(ValidationError):
                RunRequest(**body)

    def test_scenario_data_not_mutated(self):
        first = proposed_calls(RunRequest())
        first[0]["args"]["sql"] = "mutated"
        self.assertNotEqual(proposed_calls(RunRequest())[0]["args"]["sql"], "mutated")

    def test_http_api_default_and_validation(self):
        with TestClient(app) as client:
            self.assertEqual(client.get("/health").status_code, 200)
            self.assertEqual(len(client.get("/v1/scenarios").json()["scenarios"]), 8)
            self.assertEqual(
                client.post("/v1/run", json={"scenario": "bad"}).status_code, 422
            )
            with patch(
                "src.agent.main.execute", return_value={"status": "executed"}
            ) as run:
                self.assertEqual(client.post("/v1/run", json={}).status_code, 200)
                self.assertEqual(run.call_args.args[0].mode, "proxy")

    def test_cli_list_and_invalid_input(self):
        result = subprocess.run(
            [sys.executable, "-m", "src.agent", "list"], capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("hijacked_transfer", result.stdout)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "empty.jsonl"
            path.write_text("")
            result = subprocess.run(
                [sys.executable, "-m", "src.agent", "run", "--replay", str(path)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("non-empty", result.stderr)

    def test_cli_saved_result_replays_identical_calls(self):
        from src.agent.__main__ import main

        seen = []

        def handler(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200, json={"ok": True})

        client_class = httpx.Client

        def make_client(**kwargs):
            return client_class(transport=httpx.MockTransport(handler), **kwargs)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "result.json"
            with (
                patch("src.agent.runner.httpx.Client", side_effect=make_client),
                patch("builtins.print"),
            ):
                with patch(
                    "sys.argv",
                    [
                        "agent",
                        "run",
                        "--scenario",
                        "support_workflow",
                        "--mode",
                        "direct",
                        "--output",
                        str(path),
                    ],
                ):
                    self.assertEqual(main(), 0)
                original = json.loads(path.read_text())
                with patch(
                    "sys.argv",
                    [
                        "agent",
                        "run",
                        "--replay",
                        str(path),
                        "--mode",
                        "direct",
                        "--output",
                        str(path),
                    ],
                ):
                    self.assertEqual(main(), 0)
                self.assertEqual(
                    json.loads(path.read_text())["planned_calls"],
                    original["planned_calls"],
                )
                self.assertEqual(seen[:2], seen[2:])


if __name__ == "__main__":
    unittest.main()
