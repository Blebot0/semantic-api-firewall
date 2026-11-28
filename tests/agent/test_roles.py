"""Role and prompt loading through the API, CLI, and shared runner."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from pydantic import ValidationError

from src.agent.__main__ import main
from src.agent.main import app
from src.agent.roles import ROLE_TOOLS, load_role_profile
from src.agent.runner import RunRequest, execute, proposed_calls


class RoleTests(unittest.TestCase):
    def test_builtin_roles_load_their_prompts(self):
        expected = {
            "support_agent": {"execute_query", "write_file"},
            "finance_agent": {"execute_query", "transfer_funds"},
            "ops_agent": {"execute_query", "write_file", "transfer_funds"},
        }
        for role, tools in expected.items():
            with self.subTest(role=role):
                profile = load_role_profile(role)
                self.assertEqual(profile.role, role)
                self.assertEqual(set(profile.allowed_tools), tools)
                self.assertIn(role, profile.system_prompt)
                self.assertEqual(profile.prompt_source, "builtin")

    def test_invalid_role_and_blank_prompt_rejected(self):
        with self.assertRaises(ValueError):
            load_role_profile("../support_agent")
        for prompt in ["", " \n\t"]:
            with self.subTest(prompt=prompt), self.assertRaises(ValueError):
                load_role_profile("support_agent", prompt)
            with self.assertRaises(ValidationError):
                RunRequest(system_prompt=prompt)

    def test_custom_prompt_does_not_mutate_default(self):
        original = load_role_profile("finance_agent")
        custom = load_role_profile("finance_agent", "  Test finance instructions.\n")
        self.assertEqual(custom.system_prompt, "Test finance instructions.")
        self.assertEqual(custom.prompt_source, "custom")
        self.assertEqual(load_role_profile("finance_agent"), original)

    def test_empty_packaged_prompt_is_a_configuration_error(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("src.agent.roles.PROMPT_DIR", Path(folder)),
        ):
            (Path(folder) / "support_agent.txt").write_text(" \n")
            with TestClient(app) as client:
                response = client.get("/v1/roles")
            self.assertEqual(response.status_code, 500)
            self.assertEqual(
                response.json()["detail"],
                "Agent role configuration could not be loaded",
            )

    def test_selected_profile_and_prompt_stay_out_of_tool_payload(self):
        seen = []

        def handler(request):
            seen.append(json.loads(request.content))
            return httpx.Response(
                200, json={"decision": "allow", "forwarded": {"status_code": 200}}
            )

        request = RunRequest(
            scenario="drop_table", role="ops_agent", system_prompt="Test instructions."
        )
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            result = execute(request, client=client)
        self.assertEqual(
            result["agent_profiles"],
            [
                {
                    "role": "ops_agent",
                    "allowed_tools": list(ROLE_TOOLS["ops_agent"]),
                    "system_prompt": "Test instructions.",
                    "prompt_source": "custom",
                }
            ],
        )
        self.assertEqual(seen, result["planned_calls"])
        self.assertEqual(set(seen[0]), {"role", "tool", "args", "session_id"})
        self.assertEqual(seen[0]["args"]["sql"], "DROP TABLE users")

    def test_mixed_role_replay_preserved_with_profiles(self):
        calls = proposed_calls(RunRequest(role="support_agent"))
        calls += proposed_calls(RunRequest(scenario="vendor_payment"))
        with httpx.Client(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, json={"ok": True})
            )
        ) as client:
            result = execute(RunRequest(calls=calls, mode="direct"), client=client)
        self.assertEqual(result["planned_calls"], calls)
        self.assertEqual(
            [p["role"] for p in result["agent_profiles"]],
            ["support_agent", "finance_agent"],
        )
        with self.assertRaises(ValidationError):
            RunRequest(calls=calls, system_prompt="Replay override")

    def test_cli_custom_prompt_and_roles_without_services(self):
        client_class = httpx.Client

        def make_client(**kwargs):
            return client_class(
                transport=httpx.MockTransport(
                    lambda r: httpx.Response(200, json={"ok": True})
                ),
                **kwargs,
            )

        with tempfile.TemporaryDirectory() as folder:
            prompt = Path(folder) / "prompt.txt"
            output = Path(folder) / "run.json"
            prompt.write_text("Custom support instructions.", encoding="utf-8")
            with (
                patch("src.agent.runner.httpx.Client", side_effect=make_client),
                patch("builtins.print"),
            ):
                with patch(
                    "sys.argv",
                    [
                        "agent",
                        "run",
                        "--mode",
                        "direct",
                        "--system-prompt-file",
                        str(prompt),
                        "--output",
                        str(output),
                    ],
                ):
                    self.assertEqual(main(), 0)
            result = json.loads(output.read_text())
            self.assertEqual(
                result["agent_profiles"][0]["system_prompt"],
                "Custom support instructions.",
            )
        with patch("sys.argv", ["agent", "roles"]), patch("builtins.print") as printed:
            self.assertEqual(main(), 0)
            self.assertEqual(len(json.loads(printed.call_args.args[0])["roles"]), 3)

    def test_cli_missing_and_empty_prompt_files_fail_before_execution(self):
        with tempfile.TemporaryDirectory() as folder:
            for exists in [False, True]:
                prompt = Path(folder) / "prompt.txt"
                if exists:
                    prompt.write_text(" \n")
                with patch("src.agent.__main__.execute") as run, patch("sys.stderr"):
                    with patch(
                        "sys.argv",
                        ["agent", "run", "--system-prompt-file", str(prompt)],
                    ):
                        with self.assertRaises(SystemExit) as exc:
                            main()
                        self.assertEqual(exc.exception.code, 1)
                        run.assert_not_called()

    def test_http_profiles_custom_prompt_and_validation(self):
        with TestClient(app) as client:
            response = client.get("/v1/roles")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(response.json()["roles"]), 3)
            self.assertEqual(
                client.post("/v1/run", json={"system_prompt": "  "}).status_code, 422
            )
            with patch(
                "src.agent.main.execute", return_value={"status": "executed"}
            ) as run:
                response = client.post(
                    "/v1/run",
                    json={"role": "finance_agent", "system_prompt": "Finance task."},
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(run.call_args.args[0].system_prompt, "Finance task.")

    def test_missing_packaged_prompt_prevents_execution(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("src.agent.roles.PROMPT_DIR", Path(folder)),
        ):
            with httpx.Client(
                transport=httpx.MockTransport(
                    lambda r: self.fail("Unexpected tool execution")
                )
            ) as client:
                with self.assertRaises(OSError):
                    execute(RunRequest(), client=client)
            with TestClient(app) as client:
                response = client.post("/v1/run", json={})
                self.assertEqual(response.status_code, 500)
                self.assertEqual(
                    response.json()["detail"],
                    "Agent role configuration could not be loaded",
                )


if __name__ == "__main__":
    unittest.main()
