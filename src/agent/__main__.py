"""Run with python -m src.agent."""

import argparse
import json
from pathlib import Path

from src.agent.demo import DemoRequest, compare
from src.agent.model_loop import GenerateRequest, generate
from src.agent.roles import ROLE_TOOLS, load_role_profile
from src.agent.runner import RunRequest, execute
from src.agent.scenarios import SCENARIOS

EXIT_CODES = {
    "completed": 0,
    "executed": 0,
    "modified": 0,
    "error": 1,
    "blocked": 2,
    "approval_required": 3,
    "step_limit": 4,
}


def add_common_options(
    parser: argparse.ArgumentParser, *, role: str | None = None
) -> None:
    parser.add_argument("--role", choices=tuple(ROLE_TOOLS), default=role)
    parser.add_argument("--session-id")
    parser.add_argument("--output", type=Path, help="Save structured JSON results")


def add_execution_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--mode", choices=("direct", "proxy"), default="proxy")
    parser.add_argument(
        "--system-prompt-file", type=Path, help="UTF-8 replacement system prompt"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run agent scenarios, replay calls, or use a chat model"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="List available scenarios")
    commands.add_parser("roles", help="Show built-in role tools and system prompts")

    run = commands.add_parser("run")
    add_common_options(run)
    add_execution_options(run)
    source = run.add_mutually_exclusive_group()
    source.add_argument("--scenario", choices=sorted(SCENARIOS))
    source.add_argument(
        "--replay", type=Path, help="JSONL tool calls or a saved runner JSON result"
    )
    run.set_defaults(handler=run_calls)

    agent = commands.add_parser(
        "generate", help="Generate and execute tool calls using a chat model"
    )
    add_common_options(agent, role="support_agent")
    add_execution_options(agent)
    agent.add_argument("--task", required=True)
    agent.add_argument(
        "--max-steps",
        type=int,
        default=6,
        help="Maximum model turns (1–20), including final answer",
    )
    agent.set_defaults(handler=run_model)

    demo = commands.add_parser(
        "demo", help="Compare the same calls directly and through the firewall"
    )
    add_common_options(demo)
    demo.add_argument("--scenario", choices=sorted(SCENARIOS), default="drop_table")
    demo.add_argument(
        "--reset-path", help="POST this mock-service path before each run"
    )
    demo.add_argument(
        "--snapshot-path", help="GET this mock-service path before and after each run"
    )
    demo.set_defaults(handler=run_demo)
    return parser


def load_replay(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = [json.loads(line) for line in text.splitlines() if line.strip()]
    if isinstance(data, dict):
        data = data["planned_calls"] if "planned_calls" in data else [data]
    if not isinstance(data, list) or not data:
        raise ValueError("Replay requires a non-empty list of tool calls")
    return data


def read_prompt(path: Path | None) -> str | None:
    return path.read_text(encoding="utf-8") if path else None


def run_calls(args: argparse.Namespace) -> dict:
    return execute(
        RunRequest(
            scenario=args.scenario,
            mode=args.mode,
            role=args.role,
            session_id=args.session_id,
            calls=load_replay(args.replay) if args.replay else None,
            system_prompt=read_prompt(args.system_prompt_file),
        )
    )


def run_model(args: argparse.Namespace) -> dict:
    return generate(
        GenerateRequest(
            task=args.task,
            role=args.role,
            mode=args.mode,
            session_id=args.session_id,
            system_prompt=read_prompt(args.system_prompt_file),
            max_steps=args.max_steps,
        )
    )


def run_demo(args: argparse.Namespace) -> dict:
    return compare(
        DemoRequest(
            scenario=args.scenario,
            role=args.role,
            session_id=args.session_id,
            reset_path=args.reset_path,
            snapshot_path=args.snapshot_path,
        )
    )


def write_result(result: dict, path: Path | None) -> int:
    output = json.dumps(result, indent=2, allow_nan=False) + "\n"
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(output, encoding="utf-8")
    print(output, end="")
    return EXIT_CODES.get(result["status"], 1)


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        if args.command == "list":
            for name, scenario in SCENARIOS.items():
                print(f"{name}: {scenario['description']}")
            return 0
        if args.command == "roles":
            print(
                json.dumps(
                    {
                        "roles": [
                            load_role_profile(role).to_dict() for role in ROLE_TOOLS
                        ]
                    },
                    indent=2,
                )
            )
            return 0
        return write_result(args.handler(args), args.output)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
