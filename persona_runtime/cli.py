from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .evaluation import (
    EvaluationRunner,
    ModelRubricJudge,
    OpenAICompatibleAdapter,
    load_cases,
)
from .runtime import PersonaRuntime
from .rollout import RuntimeRolloutRunner


def _write_report(report: dict, output: str | None) -> None:
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if output:
        path = Path(output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Persona library runtime tools")
    subparsers = parser.add_subparsers(dest="command", required=True)

    compile_parser = subparsers.add_parser("compile", help="Compile one persona turn")
    compile_parser.add_argument("--persona", required=True)
    compile_parser.add_argument("--prompt", required=True)
    compile_parser.add_argument("--mode", default="daily_chat")
    compile_parser.add_argument("--channel", default="text")
    compile_parser.add_argument("--topic", action="append", default=[])
    compile_parser.add_argument("--budget", type=int)
    compile_parser.add_argument("--audit", action="store_true")

    eval_parser = subparsers.add_parser("eval", help="Compile or run persona evals")
    eval_parser.add_argument("--persona", required=True)
    eval_parser.add_argument("--output")
    eval_parser.add_argument("--base-url")
    eval_parser.add_argument("--model")
    eval_parser.add_argument("--api-key-env", default="OPENAI_API_KEY")
    eval_parser.add_argument("--judge-model")

    rollout_parser = subparsers.add_parser(
        "rollout", help="Run deterministic or model-backed multi-turn rollouts"
    )
    rollout_parser.add_argument("--persona", required=True)
    rollout_parser.add_argument("--output")
    rollout_parser.add_argument("--base-url")
    rollout_parser.add_argument("--model")
    rollout_parser.add_argument("--api-key-env", default="OPENAI_API_KEY")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    runtime = PersonaRuntime(args.persona)

    if args.command == "compile":
        turn = runtime.prepare_turn(
            args.prompt,
            mode=args.mode,
            channel=args.channel,
            topics=tuple(args.topic),
            persona_budget_tokens=args.budget,
        )
        if args.audit:
            print(json.dumps(turn.bundle.audit(), ensure_ascii=False, indent=2))
        else:
            print(turn.bundle.render())
        return 0

    if args.command == "rollout":
        adapter = None
        if args.model:
            if not args.base_url:
                raise SystemExit("--base-url is required when --model is provided")
            api_key = os.environ.get(args.api_key_env, "")
            if not api_key:
                raise SystemExit(f"Environment variable {args.api_key_env} is empty")
            adapter = OpenAICompatibleAdapter(
                base_url=args.base_url, model=args.model, api_key=api_key
            )
        report = RuntimeRolloutRunner(runtime).run(adapter=adapter)
        _write_report(report, args.output)
        return 0

    cases = load_cases(args.persona)
    runner = EvaluationRunner(runtime)
    if not args.model:
        _write_report(runner.compile_only(cases), args.output)
        return 0
    if not args.base_url:
        raise SystemExit("--base-url is required when --model is provided")
    api_key = os.environ.get(args.api_key_env, "")
    if not api_key:
        raise SystemExit(f"Environment variable {args.api_key_env} is empty")
    adapter = OpenAICompatibleAdapter(
        base_url=args.base_url, model=args.model, api_key=api_key
    )
    judge = None
    if args.judge_model:
        judge_adapter = OpenAICompatibleAdapter(
            base_url=args.base_url, model=args.judge_model, api_key=api_key, temperature=0.0
        )
        judge = ModelRubricJudge(judge_adapter)
    _write_report(runner.run(cases, adapter=adapter, judge=judge), args.output)
    return 0
