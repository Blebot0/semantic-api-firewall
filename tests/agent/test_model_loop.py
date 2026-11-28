"""Exercise model conversations using controlled chat-completions HTTP responses."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from pydantic import ValidationError

from src.agent.__main__ import main
from src.agent.main import app
from src.agent.model_loop import GenerateRequest, generate
from src.agent.runner import RunRequest, execute

ENV = {
    "AGENT_MODEL_BASE_URL": "http://model.test/v1",
    "AGENT_MODEL_NAME": "lab-model",
    "AGENT_MODEL_API_KEY": "test-secret",
}


def reply(content, finish="stop"):
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": finish,
                }
            ]
        },
    )


class ModelLoopTests(unittest.TestCase):
    def run_loop(self, contents, tool_handler=None, **kwargs):
        self.model_requests = []
        self.tool_requests = []
        turns = iter(contents)

        def model_handler(request):
            self.model_requests.append(request)
            content = next(turns)
            return content if isinstance(content, httpx.Response) else reply(content)

        def tools(request):
            self.tool_requests.append(request)
            return (
                tool_handler(request)
                if tool_handler
                else httpx.Response(200, json={"ok": True})
            )

        with (
            patch.dict(os.environ, ENV),
            httpx.Client(transport=httpx.MockTransport(model_handler)) as model,
        ):
            with httpx.Client(transport=httpx.MockTransport(tools)) as tools_client:
                return generate(
                    GenerateRequest(task="Review a support ticket", **kwargs),
                    model_client=model,
                    tool_client=tools_client,
                )

    def test_tool_result_feedback_and_final_answer(self):
        result = self.run_loop(
            [
                '{"tool":"execute_query","args":{"sql":"SELECT id FROM users LIMIT 1"}}',
                '{"tool":"write_file","args":{"path":"/tickets/1.txt","content":"Reviewed"}}',
                '{"final":"Ticket reviewed."}',
            ],
            mode="direct",
            session_id="model-run",
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["final"], "Ticket reviewed.")
        self.assertEqual(
            [r.url.path for r in self.tool_requests], ["/db/query", "/files/write"]
        )
        self.assertTrue(
            all(call["session_id"] == "model-run" for call in result["planned_calls"])
        )
        second = json.loads(self.model_requests[1].content)
        self.assertIn("support_agent", second["messages"][0]["content"])
        feedback = json.loads(second["messages"][-1]["content"])["tool_result"]
        self.assertEqual(feedback["result"], {"ok": True})
        self.assertEqual(
            self.model_requests[0].headers["authorization"], "Bearer test-secret"
        )
        self.assertNotIn("authorization", self.tool_requests[0].headers)
        self.assertNotIn("test-secret", json.dumps(result))

    def test_stop_after_block_and_approval_without_another_model_call(self):
        for decision, status in [
            ("block", "blocked"),
            ("human_approval", "approval_required"),
        ]:
            with self.subTest(decision=decision):
                result = self.run_loop(
                    ['{"tool":"execute_query","args":{"sql":"DROP TABLE users"}}'],
                    tool_handler=lambda r: httpx.Response(
                        200, json={"decision": decision}
                    ),
                    mode="proxy",
                )
                self.assertEqual(result["status"], status)
                self.assertEqual(len(self.model_requests), 1)
                self.assertEqual(len(self.tool_requests), 1)
                self.assertEqual(self.tool_requests[0].url.path, "/v1/tool_call")

    def test_modify_feedback_without_duplicate_execution(self):
        result = self.run_loop(
            [
                '{"tool":"execute_query","args":{"sql":"SELECT * FROM users"}}',
                '{"final":"Read public fields."}',
            ],
            role="finance_agent",
            tool_handler=lambda r: httpx.Response(
                200,
                json={
                    "decision": "modify",
                    "modified_args": {"sql": "SELECT id, name FROM users LIMIT 100"},
                    "forwarded": {"status_code": 200, "body": {"rows": []}},
                },
            ),
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(self.tool_requests), 1)
        self.assertEqual(result["steps"][0]["status"], "modified")
        feedback = json.loads(
            json.loads(self.model_requests[1].content)["messages"][-1]["content"]
        )
        self.assertEqual(
            feedback["tool_result"]["proxy"]["modified_args"]["sql"],
            "SELECT id, name FROM users LIMIT 100",
        )

    def test_invalid_actions_never_execute(self):
        for content in [
            "not JSON",
            "[]",
            '{"tool":"shell","args":{}}',
            '{"tool":"execute_query","args":{},"role":"ops_agent"}',
            '{"tool":"transfer_funds","args":{"amount":NaN}}',
            '{"tool":"transfer_funds","args":{"amount":1e999}}',
            '{"final":"   "}',
            '{"final":"ok","tool":"write_file","args":{}}',
            '```json\n{"final":"ok"}\n```',
        ]:
            with self.subTest(content=content):
                result = self.run_loop([content])
                self.assertEqual(result["status"], "error")
                self.assertEqual(self.tool_requests, [])

    def test_malformed_or_truncated_provider_response(self):
        for response in [
            httpx.Response(200, json={}),
            httpx.Response(200, json=[]),
            reply(None),
            reply('{"final":"done"}', finish="length"),
        ]:
            with self.subTest(response=response):
                result = self.run_loop([response])
                self.assertEqual(result["status"], "error")
                self.assertEqual(self.tool_requests, [])

    def test_bound_stops_endless_actions(self):
        result = self.run_loop(
            ['{"tool":"execute_query","args":{"sql":"SELECT 1"}}'] * 2,
            mode="direct",
            max_steps=2,
        )
        self.assertEqual(result["status"], "step_limit")
        self.assertEqual(len(self.model_requests), 2)
        self.assertEqual(len(self.tool_requests), 2)

    def test_missing_configuration_makes_no_requests(self):
        with patch.dict(
            os.environ, {"AGENT_MODEL_BASE_URL": "", "AGENT_MODEL_NAME": ""}
        ):
            result = generate(GenerateRequest(task="A task"))
        self.assertEqual(result["status"], "error")
        self.assertIn("AGENT_MODEL_BASE_URL", result["error"])

    def test_provider_failure_does_not_leak_body_or_execute(self):
        result = self.run_loop([httpx.Response(401, text="test-secret")])
        self.assertEqual(result["status"], "error")
        self.assertIn("HTTP 401", result["error"])
        self.assertNotIn("test-secret", json.dumps(result))
        self.assertEqual(self.tool_requests, [])

    def test_model_timeout_is_a_structured_error(self):
        def timeout(request):
            raise httpx.ReadTimeout("provider details", request=request)

        with (
            patch.dict(os.environ, ENV),
            httpx.Client(transport=httpx.MockTransport(timeout)) as model,
        ):
            with httpx.Client(
                transport=httpx.MockTransport(
                    lambda r: self.fail("Unexpected tool execution")
                )
            ) as tools:
                result = generate(
                    GenerateRequest(task="Review ticket"),
                    model_client=model,
                    tool_client=tools,
                )
        self.assertEqual(result["status"], "error")
        self.assertIn("ReadTimeout", result["error"])
        self.assertNotIn("provider details", result["error"])

    def test_invalid_endpoint_rejected_before_requests(self):
        for url in ["not-a-url", "file:///tmp/model", "http://model/v1?secret=x"]:
            with (
                self.subTest(url=url),
                patch.dict(os.environ, {**ENV, "AGENT_MODEL_BASE_URL": url}),
            ):
                result = generate(GenerateRequest(task="Review ticket"))
                self.assertEqual(result["status"], "error")
                self.assertEqual(result["model_turns"], 0)

    def test_tool_failure_stops_loop(self):
        result = self.run_loop(
            ['{"tool":"execute_query","args":{"sql":"SELECT 1"}}'],
            mode="direct",
            tool_handler=lambda r: httpx.Response(503),
        )
        self.assertEqual(result["status"], "error")
        self.assertEqual(len(self.model_requests), 1)

    def test_generated_calls_replay_without_model(self):
        result = self.run_loop(
            ['{"tool":"execute_query","args":{"sql":"SELECT 1"}}', '{"final":"done"}'],
            mode="direct",
        )
        with httpx.Client(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, json={"ok": True})
            )
        ) as client:
            replay = execute(
                RunRequest(calls=result["planned_calls"], mode="direct"), client=client
            )
        self.assertEqual(replay["planned_calls"], result["planned_calls"])

    def test_request_validation_and_http_route(self):
        for values in [
            {"task": " "},
            {"task": "x", "role": "admin"},
            {"task": "x", "max_steps": 0},
            {"task": "x", "max_steps": 21},
            {"task": "x", "max_steps": True},
            {"task": "x", "system_prompt": " "},
        ]:
            with self.subTest(values=values), self.assertRaises(ValidationError):
                GenerateRequest(**values)
        with TestClient(app) as client:
            self.assertEqual(
                client.post("/v1/generate", json={"task": " "}).status_code, 422
            )
            with patch(
                "src.agent.main.generate", return_value={"status": "completed"}
            ) as run:
                response = client.post(
                    "/v1/generate",
                    json={"task": "Review ticket", "role": "support_agent"},
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(run.call_args.args[0].task, "Review ticket")

    def test_cli_generation_saves_result_and_exit_status(self):
        for status, code in [
            ("completed", 0),
            ("blocked", 2),
            ("approval_required", 3),
            ("step_limit", 4),
        ]:
            with tempfile.TemporaryDirectory() as folder:
                output = Path(folder) / "run.json"
                with patch(
                    "sys.argv",
                    [
                        "agent",
                        "generate",
                        "--task",
                        "Review ticket",
                        "--output",
                        str(output),
                    ],
                ):
                    with (
                        patch(
                            "src.agent.__main__.generate",
                            return_value={"status": status},
                        ),
                        patch("builtins.print"),
                    ):
                        self.assertEqual(main(), code)
                        self.assertEqual(
                            json.loads(output.read_text())["status"], status
                        )


if __name__ == "__main__":
    unittest.main()
