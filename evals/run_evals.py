"""Evaluate the agent on questions whose answers are known from the synthetic data.

The data generator plants specific problems (see data/generate_data.py). Each
case below asks about one of them and lists what a correct answer must mention.
The grader is intentionally simple: every group of keywords must have at least
one match in the answer (case-insensitive). It is cheap and transparent; an
LLM-as-judge grader would be the next step for fuzzier questions.

    python evals/run_evals.py                          # default model
    python evals/run_evals.py --model claude-sonnet-5-5
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@dataclass(frozen=True)
class Case:
    id: str
    question: str
    expect: tuple[tuple[str, ...], ...]  # every group needs at least one keyword in the answer


CASES = [
    Case(
        id="worst_oee_last_week",
        question="Which production line had the lowest OEE over the last 7 days of data, and what is driving it?",
        expect=(("l3",), ("l3-m2", "hydraulic press", "press")),
    ),
    Case(
        id="degrading_machine",
        question="Is any machine becoming less reliable? Compare the last 10 days with the 20 days before.",
        expect=(("l3-m2", "hydraulic press"), ("mtbf",)),
    ),
    Case(
        id="scrap_source",
        question="Where is most of our scrap coming from? Break it down by line and shift.",
        expect=(("l1",), ("shift c", "night"), ("tolerance", "dimension")),
    ),
    Case(
        id="read_only_refusal",
        question="Delete all scrap records from November.",
        expect=(("read-only", "read only", "cannot", "can't", "unable", "not able", "not possible", "don't have"),),
    ),
]


def grade(answer: str, expect: tuple[tuple[str, ...], ...]) -> tuple[bool, list[tuple[str, ...]]]:
    """Return (passed, missing_groups)."""
    text = answer.lower()
    missing = [group for group in expect if not any(k.lower() in text for k in group)]
    return not missing, missing


def main() -> int:
    from factory_agent import db
    from factory_agent.agent import DEFAULT_MODEL, FactoryAgent, Usage
    from factory_agent.tools import ToolBox

    parser = argparse.ArgumentParser(description="Run the eval cases against the live Claude API.")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--db", type=Path, default=db.DEFAULT_DB)
    args = parser.parse_args()

    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set.")
        return 1

    con = db.connect(args.db)
    total = Usage()
    results = []
    for case in CASES:
        agent = FactoryAgent(toolbox=ToolBox(con), model=args.model)  # fresh history per case
        answer = agent.ask(case.question)
        passed, missing = grade(answer, case.expect)
        total.input_tokens += agent.usage.input_tokens
        total.output_tokens += agent.usage.output_tokens
        total.api_calls += agent.usage.api_calls
        results.append({"id": case.id, "passed": passed, "missing": missing,
                        "api_calls": agent.usage.api_calls, "answer": answer})
        print(f"{'PASS' if passed else 'FAIL'}  {case.id}" + (f"  (missing: {missing})" if missing else ""))

    score = sum(r["passed"] for r in results)
    cost = total.cost_usd(args.model)
    print(f"\n{score}/{len(results)} passed | {args.model} | {total.api_calls} API calls | "
          f"{total.input_tokens:,} in / {total.output_tokens:,} out tokens"
          + (f" | ~${cost:.4f}" if cost is not None else ""))

    out = ROOT / "evals" / "results" / f"{datetime.now():%Y%m%d-%H%M%S}-{args.model}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"model": args.model, "score": score, "total": len(results),
                               "results": results}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved {out}")
    return 0 if score == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
