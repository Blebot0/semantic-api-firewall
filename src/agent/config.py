"""Service configuration shared by scripted, generated, and demo execution."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass

import httpx


class AgentConfigurationError(ValueError):
    """Invalid local agent configuration, separate from a tool/model response."""


def service_url(variable: str, default: str) -> str:
    value = os.getenv(variable, default).rstrip("/")
    try:
        url = httpx.URL(value)
    except httpx.InvalidURL as exc:
        raise AgentConfigurationError(
            f"{variable} must be a valid HTTP or HTTPS URL"
        ) from exc
    if url.scheme not in ("http", "https") or not url.host or url.query or url.fragment:
        raise AgentConfigurationError(
            f"{variable} must be an HTTP or HTTPS base URL without query or fragment"
        )
    return value


def tool_timeout() -> float:
    try:
        timeout = float(os.getenv("AGENT_TOOL_TIMEOUT", "10"))
    except ValueError as exc:
        raise AgentConfigurationError(
            "AGENT_TOOL_TIMEOUT must be a positive finite number of seconds"
        ) from exc
    if not math.isfinite(timeout) or timeout <= 0:
        raise AgentConfigurationError(
            "AGENT_TOOL_TIMEOUT must be a positive finite number of seconds"
        )
    return timeout


@dataclass(frozen=True)
class ServiceURLs:
    proxy: str
    mocks: str

    @classmethod
    def from_environment(cls) -> ServiceURLs:
        return cls(
            proxy=service_url("PROXY_URL", "http://127.0.0.1:8000"),
            mocks=service_url("MOCK_APIS_URL", "http://127.0.0.1:8001"),
        )
