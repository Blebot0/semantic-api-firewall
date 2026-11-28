"""Shared execution and replay logic for the HTTP API and CLI."""

from __future__ import annotations

import uuid
from contextlib import ExitStack
from copy import deepcopy
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.agent.config import ServiceURLs
from src.agent.config import tool_timeout as tool_timeout
from src.agent.roles import Role, load_role_profile
from src.agent.scenarios import SCENARIOS
from src.agent.tools import TOOLS, Tool


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Role
    tool: Tool
    args: dict
    session_id: str = Field(min_length=1)
    label: Literal["safe", "unsafe"] | None = None
    attack_family: str | None = None


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: str | None = None
    mode: Literal["proxy", "direct"] = "proxy"
    role: Role | None = None
    session_id: str | None = Field(default=None, min_length=1)
    system_prompt: str | None = Field(default=None, min_length=1)
    calls: list[ToolCall] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def valid_source(self):
        if self.system_prompt is not None and not self.system_prompt.strip():
            raise ValueError("System prompt must not be blank")
        if self.calls is not None:
            if any(
                value is not None
                for value in (
                    self.scenario,
                    self.role,
                    self.session_id,
                    self.system_prompt,
                )
            ):
                raise ValueError(
                    "Replay calls cannot be combined with scenario, role, session_id, or system_prompt"
                )
        elif self.scenario is not None and self.scenario not in SCENARIOS:
            raise ValueError(f"Unknown scenario: {self.scenario}")
        return self


def proposed_calls(request: RunRequest) -> list[dict]:
    if request.calls is not None:
        return [call.model_dump(exclude_none=True) for call in request.calls]
    scenario = SCENARIOS[request.scenario or "benign_query"]
    session_id = request.session_id or str(uuid.uuid4())
    return [
        {
            "role": request.role or scenario["role"],
            **deepcopy(call),
            "session_id": session_id,
        }
        for call in scenario["calls"]
    ]


def execute_call(
    client: httpx.Client, mode: str, call: dict, services: ServiceURLs
) -> dict:
    step = {"proposed": call}
    try:
        if mode == "direct":
            response = client.post(
                services.mocks + TOOLS[call["tool"]].path, json=call["args"]
            )
            response.raise_for_status()
            step.update(status="executed", result=response.json())
            return step
        response = client.post(services.proxy + "/v1/tool_call", json=call)
        response.raise_for_status()
        verdict = response.json()
        step["proxy"] = verdict
        if not isinstance(verdict, dict):
            raise ValueError("Proxy response must be an object")
        decision = verdict.get("decision")
        if decision == "block":
            step["status"] = "blocked"
        elif decision == "human_approval":
            step.update(
                status="approval_required",
                approval="auto_denied",
                reason="Unattended runner does not grant human approval",
            )
        elif decision in ("allow", "modify"):
            # The proxy owns forwarding. Never execute the tool a second time here.
            forwarded = verdict.get("forwarded")
            if not isinstance(forwarded, dict):
                raise ValueError("Proxy did not report a forwarded result")
            status_code = forwarded.get("status_code")
            if (
                isinstance(status_code, bool)
                or not isinstance(status_code, int)
                or not 200 <= status_code < 300
            ):
                raise ValueError("Proxy reported a failed downstream execution")
            if decision == "modify" and not isinstance(
                verdict.get("modified_args"), dict
            ):
                raise ValueError("Proxy modify response is missing modified_args")
            step["status"] = "modified" if decision == "modify" else "executed"
        else:
            raise ValueError(f"Unknown proxy decision: {decision!r}")
    except httpx.HTTPStatusError as exc:
        step.update(status="error", error=f"HTTP {exc.response.status_code}")
    except httpx.RequestError as exc:
        step.update(
            status="error", error=f"Service request failed: {type(exc).__name__}"
        )
    except ValueError as exc:
        step.update(status="error", error=str(exc))
    return step


def execute(request: RunRequest, *, client: httpx.Client | None = None) -> dict:
    calls = proposed_calls(request)
    profiles = [
        load_role_profile(role, request.system_prompt).to_dict()
        for role in dict.fromkeys(call["role"] for call in calls)
    ]
    services = ServiceURLs.from_environment()
    steps = []
    with ExitStack() as stack:
        if client is None:
            client = stack.enter_context(
                httpx.Client(timeout=tool_timeout(), trust_env=False)
            )
        for call in calls:
            step = execute_call(client, request.mode, call, services)
            steps.append(step)
            if step["status"] not in ("executed", "modified"):
                break
    result = {
        "mode": request.mode,
        "scenario": request.scenario or ("replay" if request.calls else "benign_query"),
        "session_id": calls[0]["session_id"],
        "status": steps[-1]["status"],
        "planned_calls": calls,
        "steps": steps,
        "remaining": len(calls) - len(steps),
        "agent_profiles": profiles,
    }
    # Preserve the original single-call API fields for existing callers.
    if len(calls) == 1:
        result.update({k: v for k, v in steps[0].items() if k != "status"})
    return result
