"""Command-line entry point.

    python -m factory_agent "Which line had the lowest OEE last week, and why?"
    python -m factory_agent                      # interactive chat
    python -m factory_agent --model claude-sonnet-5-5 "..."
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import db
from .agent import DEFAULT_MODEL, FactoryAgent, Usage
from .runlog import RunLog
from .tools import ToolBox

GREY, CYAN, RED, RESET = "\033[90m", "\033[36m", "\033[31m", "\033[0m"


def _trace(quiet: bool):
    def on_event(kind: str, data: dict) -> None:
        if quiet:
            return
        if kind == "note":
            print(f"{GREY}  . {data['text']}{RESET}")
        elif kind == "tool_call":
            args = json.dumps(data["input"], ensure_ascii=False)
            if len(args) > 220:
                args = args[:217] + "..."
            print(f"{CYAN}  -> {data['name']} {args}{RESET}")
        elif kind == "tool_result":
            colour = RED if data["is_error"] else GREY
            status = "error" if data["is_error"] else f"{data['chars']} chars"
            print(f"{colour}  <- {data['name']}: {status}{RESET}")
            if data["is_error"]:
                print(f"{RED}     {data['preview']}{RESET}")
        elif kind == "limit":
            print(f"{RED}  ! step limit ({data['max_steps']}) reached, asking for a final answer{RESET}")
    return on_event


def _usage_line(model: str, u: Usage) -> str:
    cost = u.cost_usd(model)
    cost_text = f"~${cost:.4f}" if cost is not None else "unknown price"
    return (f"{model} | {u.api_calls} API calls | {u.input_tokens:,} in / "
            f"{u.output_tokens:,} out tokens | {cost_text}")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    if os.name == "nt":
        os.system("")  # enables ANSI colours in the Windows console

    parser = argparse.ArgumentParser(prog="factory_agent", description="Ask questions about the factory data.")
    parser.add_argument("question", nargs="*", help="Question to ask. Leave empty for interactive mode.")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Claude model (default: {DEFAULT_MODEL})")
    parser.add_argument("--db", type=Path, default=db.DEFAULT_DB, help="Path to the SQLite database")
    parser.add_argument("--max-steps", type=int, default=10, help="Max tool-use rounds per question")
    parser.add_argument("--max-tokens", type=int, default=2048, help="Max output tokens per API call")
    parser.add_argument("--quiet", action="store_true", help="Hide the tool-call trace")
    parser.add_argument("--log", action="store_true", help="Save questions, tool calls and answers to runs/*.md")
    args = parser.parse_args(argv)

    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set.\n"
              "  PowerShell:  $env:ANTHROPIC_API_KEY = \"sk-ant-...\"\n"
              "  cmd:         set ANTHROPIC_API_KEY=sk-ant-...\n"
              "  macOS/Linux: export ANTHROPIC_API_KEY=sk-ant-...")
        return 1

    try:
        con = db.connect(args.db)
    except FileNotFoundError as exc:
        print(exc)
        return 1

    import anthropic

    trace = _trace(args.quiet)
    log = RunLog(RunLog.default_path(), args.model) if args.log else None

    def on_event(kind: str, data: dict) -> None:
        trace(kind, data)
        if log:
            log.on_event(kind, data)

    agent = FactoryAgent(
        toolbox=ToolBox(con, reports_dir=Path("reports")),
        model=args.model,
        max_steps=args.max_steps,
        max_tokens=args.max_tokens,
        on_event=on_event,
    )

    def answer(question: str) -> None:
        before = Usage(agent.usage.input_tokens, agent.usage.output_tokens, agent.usage.api_calls)
        try:
            reply = agent.ask(question)
            print(f"\n{reply}\n")
        except anthropic.APIError as exc:
            print(f"{RED}API error: {exc}{RESET}")
            return
        except KeyboardInterrupt:
            print(f"{RED}Interrupted.{RESET}")
            return
        delta = Usage(agent.usage.input_tokens - before.input_tokens,
                      agent.usage.output_tokens - before.output_tokens,
                      agent.usage.api_calls - before.api_calls)
        line = _usage_line(agent.model, delta)
        print(f"{GREY}[{line}]{RESET}")
        if log:
            log.write(question, reply, line)
            print(f"{GREY}[saved to {log.path}]{RESET}")

    if args.question:
        answer(" ".join(args.question))
        return 0

    print("Factory Ops Agent - ask about OEE, downtime, scrap or machine reliability.")
    print("Commands: /reset clears the conversation, /exit quits.\n")
    while True:
        try:
            question = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not question:
            continue
        if question in {"/exit", "/quit"}:
            return 0
        if question == "/reset":
            agent.reset()
            print("Conversation cleared.")
            continue
        answer(question)


if __name__ == "__main__":
    raise SystemExit(main())
