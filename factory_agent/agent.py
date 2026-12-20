"""The agent loop: Claude decides, tools execute, repeat until an answer.

    user question
        -> Claude (with tool definitions)
        -> stop_reason == "tool_use"?  run the tools locally, send results back, loop
        -> otherwise: return Claude's text answer

Safety limits: a maximum number of steps per question, and a final call with
tool_choice "none" if that limit is hit, so the user always gets an answer.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Callable

from . import db
from .tools import TOOL_DEFINITIONS, ToolBox

DEFAULT_MODEL = os.environ.get("FACTORY_AGENT_MODEL", "claude-haiku-5-5")

# USD per million tokens (input, output), Claude API list prices, December 2026.
# Source: https://platform.claude.com/docs/en/about-claude/pricing
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}

SYSTEM_PROMPT = """You are Factory Ops Agent, an assistant for the engineers and managers of a \
manufacturing plant. You answer questions about production output, OEE, downtime, scrap and \
machine reliability by calling the tools you are given.

Rules:
- Base every number you state on a tool result. Never invent data.
- Use calculate_oee and machine_reliability for KPIs; do not compute OEE, MTBF or MTTR yourself.
- The data covers {first_date} to {last_date}. Treat {last_date} as "today" when the user says \
"last week", "yesterday" and similar, and state the exact dates you used.
- When you find a problem, dig for the likely cause (which machine, which reason, which shift) \
before answering. Comparing a recent period with an earlier one is often useful.
- If the data cannot answer the question, say so plainly.
- Reply in the language the user writes in.
- Final answer format: lead with the answer in one or two sentences, then the supporting numbers \
as a short list, then one recommended action. Percentages with one decimal."""


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    api_calls: int = 0

    def add(self, usage) -> None:
        self.api_calls += 1
        self.input_tokens += getattr(usage, "input_tokens", 0) or 0
        self.output_tokens += getattr(usage, "output_tokens", 0) or 0

    def cost_usd(self, model: str) -> float | None:
        if model not in PRICES:
            return None
        price_in, price_out = PRICES[model]
        return (self.input_tokens * price_in + self.output_tokens * price_out) / 1_000_000


Event = Callable[[str, dict], None]


@dataclass
class FactoryAgent:
    toolbox: ToolBox
    client: object = None
    model: str = DEFAULT_MODEL
    max_steps: int = 10
    max_tokens: int = 2048
    on_event: Event | None = None
    messages: list = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)

    def __post_init__(self) -> None:
        if self.client is None:
            import anthropic  # imported lazily so tests can run without an API key

            self.client = anthropic.Anthropic()
        info = db.schema_description(self.toolbox.con)["data_range"]
        self.system = SYSTEM_PROMPT.format(**info)

    # ----- public API -----

    def ask(self, question: str) -> str:
        """Answer one question. Conversation history is kept between calls."""
        checkpoint = len(self.messages)
        try:
            return self._ask(question)
        except BaseException:  # includes Ctrl+C
            # Roll back a half-finished turn so the history stays valid for the next question.
            del self.messages[checkpoint:]
            raise

    def reset(self) -> None:
        self.messages.clear()

    # ----- internals -----

    def _ask(self, question: str) -> str:
        self.messages.append({"role": "user", "content": question})

        for _ in range(self.max_steps):
            response = self._call(tool_choice={"type": "auto"})

            if response.stop_reason != "tool_use":
                return self._final_text(response)

            for block in response.content:
                if block.type == "text" and block.text.strip():
                    self._emit("note", {"text": block.text.strip()})

            self.messages.append({"role": "user", "content": self._run_tools(response)})

        # Step limit reached: ask for an answer from what has been gathered so far.
        self._emit("limit", {"max_steps": self.max_steps})
        response = self._call(tool_choice={"type": "none"})
        return self._final_text(response)

    def _call(self, tool_choice: dict):
        response = self.client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=self.system,
            tools=TOOL_DEFINITIONS,
            tool_choice=tool_choice,
            messages=self.messages,
        )
        self.usage.add(response.usage)
        self.messages.append({"role": "assistant", "content": response.content})
        return response

    def _run_tools(self, response) -> list[dict]:
        # All results for one assistant turn go back together in a single user message.
        results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            self._emit("tool_call", {"name": block.name, "input": block.input})
            text, is_error = self.toolbox.execute(block.name, block.input)
            self._emit("tool_result", {"name": block.name, "is_error": is_error, "chars": len(text),
                                       "preview": text[:160]})
            results.append({
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": text,
                "is_error": is_error,
            })
        return results

    def _final_text(self, response) -> str:
        text = "\n".join(b.text for b in response.content if b.type == "text").strip()
        if response.stop_reason == "max_tokens":
            text += "\n\n[Answer cut off: max_tokens reached. Try --max-tokens 4096.]"
        elif response.stop_reason == "refusal":
            text = text or "Claude declined to answer this request."
        return text or "(no text in response)"

    def _emit(self, kind: str, data: dict) -> None:
        if self.on_event:
            self.on_event(kind, data)
