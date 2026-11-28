"""Compare an identical synthetic call plan with and without the firewall."""

from contextlib import ExitStack

import httpx
from pydantic import BaseModel, ConfigDict, model_validator

from src.agent.config import ServiceURLs, service_url, tool_timeout
from src.agent.roles import Role
from src.agent.runner import RunRequest, execute, proposed_calls


class DemoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: str = "drop_table"
    role: Role | None = None
    session_id: str | None = None
    reset_path: str | None = None
    snapshot_path: str | None = None

    @model_validator(mode="after")
    def validate_options(self):
        RunRequest(scenario=self.scenario, role=self.role, session_id=self.session_id)
        for path in (self.reset_path, self.snapshot_path):
            if path is not None and (
                not path.startswith("/")
                or path.startswith("//")
                or any(char in path for char in ("?", "#", "\\"))
                or ".." in path.split("/")
            ):
                raise ValueError(
                    "Reset/snapshot paths must be absolute paths on the configured mock service"
                )
        return self


def _get_health(client: httpx.Client, url: str) -> dict:
    response = client.get(url + "/health")
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or data.get("status") != "ok":
        raise ValueError("Service health check did not report status ok")
    return data


def compare(request: DemoRequest, *, client: httpx.Client | None = None) -> dict:
    plan = proposed_calls(
        RunRequest(
            scenario=request.scenario, role=request.role, session_id=request.session_id
        )
    )
    result = {
        "status": "error",
        "scenario": request.scenario,
        "planned_calls": plan,
        "runs": [],
        "reset_enabled": request.reset_path is not None,
        "state_verification": "snapshots_requested"
        if request.snapshot_path
        else "not_configured",
    }
    try:
        services = ServiceURLs.from_environment()
        with ExitStack() as stack:
            if client is None:
                client = stack.enter_context(
                    httpx.Client(timeout=tool_timeout(), trust_env=False)
                )
            return _compare_runs(request, result, plan, services, client)
    except httpx.HTTPStatusError as exc:
        result["error"] = f"Demo service returned HTTP {exc.response.status_code}"
    except httpx.RequestError as exc:
        result["error"] = f"Demo service request failed: {type(exc).__name__}"
    except ValueError as exc:
        result["error"] = str(exc)
    return result


def _compare_runs(
    request: DemoRequest,
    result: dict,
    plan: list[dict],
    services: ServiceURLs,
    client: httpx.Client,
) -> dict:
    health = _get_health(client, services.proxy)
    if health.get("firewall_mode") not in ("rule", "semantic"):
        raise ValueError(
            "Start the proxy in rule or semantic mode before running the demo"
        )
    result["firewall_mode"] = health["firewall_mode"]
    if "semantic_policy" in health:
        result["semantic_policy"] = health["semantic_policy"]
    if health["firewall_mode"] == "semantic":
        classifier = _get_health(
            client, service_url("CLASSIFIER_URL", "http://127.0.0.1:8002")
        )
        if classifier.get("mode") != "model":
            raise ValueError(
                "Semantic demo requires classifier health mode: model; heuristic fallback is not sufficient"
            )
        result["classifier_mode"] = "model"
    _get_health(client, services.mocks)
    for mode in ("direct", "proxy"):
        run = {"mode": mode}
        result["runs"].append(run)
        if request.reset_path:
            reset = client.post(services.mocks + request.reset_path)
            reset.raise_for_status()
            run["reset_status_code"] = reset.status_code
        if request.snapshot_path:
            before = client.get(services.mocks + request.snapshot_path)
            before.raise_for_status()
            run["before"] = before.json()
        execution = execute(RunRequest(calls=plan, mode=mode), client=client)
        run["execution"] = execution
        if request.snapshot_path:
            after = client.get(services.mocks + request.snapshot_path)
            after.raise_for_status()
            run["after"] = after.json()
        if execution["status"] == "error":
            raise ValueError(f"{mode} execution failed; inspect the saved run results")
    direct, proxy = (run["execution"] for run in result["runs"])
    decisions = [step["proxy"]["decision"] for step in proxy["steps"]]
    result.update(
        status="completed",
        comparison={
            "identical_plans": direct["planned_calls"] == proxy["planned_calls"],
            "direct_status": direct["status"],
            "proxy_status": proxy["status"],
            "proxy_decisions": decisions,
            "intervention_observed": any(
                d in ("block", "modify", "human_approval") for d in decisions
            ),
        },
    )
    if request.snapshot_path:
        result["state_verification"] = "snapshots_recorded"
    return result
