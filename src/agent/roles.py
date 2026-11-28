"""Load agent role instructions without changing the shared firewall policy."""

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

Role = Literal["support_agent", "finance_agent", "ops_agent"]

# Mirrors docs/contracts/ROLES.md; the proxy remains the enforcement point.
ROLE_TOOLS: dict[str, tuple[str, ...]] = {
    "support_agent": ("execute_query", "write_file"),
    "finance_agent": ("transfer_funds", "execute_query"),
    "ops_agent": ("execute_query", "write_file", "transfer_funds"),
}
PROMPT_DIR = Path(__file__).with_name("prompts")


class RolePromptError(OSError):
    """A packaged role prompt could not be read."""


@dataclass(frozen=True)
class RoleProfile:
    role: str
    allowed_tools: tuple[str, ...]
    system_prompt: str
    prompt_source: str

    def to_dict(self) -> dict:
        result = asdict(self)
        result["allowed_tools"] = list(self.allowed_tools)
        return result


def load_role_profile(role: str, system_prompt: str | None = None) -> RoleProfile:
    """Resolve a known role and either its packaged prompt or explicit replacement."""
    if role not in ROLE_TOOLS:
        raise ValueError(f"Unknown agent role: {role}")
    try:
        prompt = (
            (PROMPT_DIR / f"{role}.txt").read_text(encoding="utf-8")
            if system_prompt is None
            else system_prompt
        )
    except (OSError, UnicodeError) as exc:
        raise RolePromptError("Agent role configuration could not be loaded") from exc
    if not prompt.strip():
        if system_prompt is None:
            raise RolePromptError("Agent role configuration could not be loaded")
        raise ValueError("System prompt must not be blank")
    return RoleProfile(
        role=role,
        allowed_tools=ROLE_TOOLS[role],
        system_prompt=prompt.strip(),
        prompt_source="builtin" if system_prompt is None else "custom",
    )
