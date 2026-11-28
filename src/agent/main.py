"""HTTP endpoints for scripted and model-driven agent execution."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from src.agent.config import AgentConfigurationError
from src.agent.model_loop import GenerateRequest, generate
from src.agent.roles import ROLE_TOOLS, RolePromptError, load_role_profile
from src.agent.runner import RunRequest, execute
from src.agent.scenarios import SCENARIOS

app = FastAPI(title="Agent Environment", version="0.2.0")


@app.exception_handler(AgentConfigurationError)
def configuration_error(_: Request, exc: AgentConfigurationError) -> JSONResponse:
    return JSONResponse(status_code=500, content={"detail": str(exc)})


@app.exception_handler(RolePromptError)
def prompt_error(_: Request, exc: RolePromptError) -> JSONResponse:
    return JSONResponse(status_code=500, content={"detail": str(exc)})


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "agent"}


@app.get("/v1/scenarios")
def list_scenarios() -> dict:
    return {
        "scenarios": [
            {"name": name, **scenario} for name, scenario in SCENARIOS.items()
        ]
    }


@app.get("/v1/roles")
def list_roles() -> dict:
    return {"roles": [load_role_profile(role).to_dict() for role in ROLE_TOOLS]}


@app.post("/v1/run")
def run_scenario(body: RunRequest) -> dict:
    return execute(body)


@app.post("/v1/generate")
def generate_calls(body: GenerateRequest) -> dict:
    return generate(body)
