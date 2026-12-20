"""Save each question, the tools the agent called and its answer to a Markdown file.

Used by `python -m factory_agent --log`. Handy for sharing a real run, for
example in the README or a bug report.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path


class RunLog:
    def __init__(self, path: Path | str, model: str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            f"# Factory Ops Agent run\n\n- Date: {datetime.now():%Y-%m-%d %H:%M}\n- Model: `{model}`\n",
            encoding="utf-8",
        )
        self._events: list[tuple[str, dict]] = []

    def on_event(self, kind: str, data: dict) -> None:
        self._events.append((kind, data))

    def write(self, question: str, answer: str, usage_line: str) -> None:
        lines = [f"\n## Question\n\n{question}\n", "### Tool calls\n"]
        calls = 0
        for kind, data in self._events:
            if kind == "tool_call":
                calls += 1
                args = json.dumps(data["input"], ensure_ascii=False)
                lines.append(f"{calls}. `{data['name']}` `{args}`")
            elif kind == "tool_result" and data["is_error"]:
                lines.append(f"   - error: {data['preview']}")
            elif kind == "limit":
                lines.append(f"- step limit ({data['max_steps']}) reached")
        if calls == 0:
            lines.append("(none)")
        lines += ["\n### Answer\n", answer.strip(), f"\n_{usage_line}_\n"]
        with self.path.open("a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        self._events.clear()

    @staticmethod
    def default_path() -> Path:
        return Path("runs") / f"{datetime.now():%Y%m%d-%H%M%S}.md"
