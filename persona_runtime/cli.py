from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .analyzers import StructuredSemanticAnalyzer
from .conversation import ConversationEngine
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

    chat_parser = subparsers.add_parser(
        "chat", help="Run one persistent conversation turn"
    )
    chat_parser.add_argument("--persona", required=True)
    chat_parser.add_argument("--session", required=True)
    chat_parser.add_argument("--message", required=True)
    chat_parser.add_argument("--mode", default="daily_chat")
    chat_parser.add_argument("--channel", default="text")
    chat_parser.add_argument("--topic", action="append", default=[])
    chat_parser.add_argument("--event", action="append", default=[])
    chat_parser.add_argument("--blocker", action="append", default=[])
    chat_parser.add_argument("--data-root", default="runtime_data")
    chat_parser.add_argument("--output")
    chat_parser.add_argument("--base-url")
    chat_parser.add_argument("--model")
    chat_parser.add_argument("--api-key-env", default="OPENAI_API_KEY")
    chat_parser.add_argument("--analyze-events", action="store_true")

    approve_parser = subparsers.add_parser(
        "memory-approve", help="Approve a pending conversation memory"
    )
    approve_parser.add_argument("--persona", required=True)
    approve_parser.add_argument("--session", required=True)
    approve_parser.add_argument("--candidate", required=True)
    approve_parser.add_argument("--data-root", default="runtime_data")

    reject_parser = subparsers.add_parser(
        "memory-reject", help="Reject a pending conversation memory"
    )
    reject_parser.add_argument("--persona", required=True)
    reject_parser.add_argument("--session", required=True)
    reject_parser.add_argument("--candidate", required=True)
    reject_parser.add_argument("--data-root", default="runtime_data")

    show_parser = subparsers.add_parser(
        "session-show", help="Show persistent conversation state"
    )
    show_parser.add_argument("--persona", required=True)
    show_parser.add_argument("--session", required=True)
    show_parser.add_argument("--data-root", default="runtime_data")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.command in {"memory-approve", "memory-reject", "session-show"}:
        engine = ConversationEngine(
            args.persona, args.session, data_root=Path(args.data_root)
        )
        if args.command == "memory-approve":
            _write_report(engine.approve_memory(args.candidate), None)
        elif args.command == "memory-reject":
            engine.reject_memory(args.candidate)
            _write_report({"candidate_id": args.candidate, "status": "rejected"}, None)
        else:
            _write_report(engine.snapshot(), None)
        return 0

    if args.command == "chat":
        adapter = None
        analyzer = None
        if args.model:
            if not args.base_url:
                raise SystemExit("--base-url is required when --model is provided")
            api_key = os.environ.get(args.api_key_env, "")
            if not api_key:
                raise SystemExit(f"Environment variable {args.api_key_env} is empty")
            adapter = OpenAICompatibleAdapter(
                base_url=args.base_url, model=args.model, api_key=api_key
            )
            if args.analyze_events:
                analysis_adapter = OpenAICompatibleAdapter(
                    base_url=args.base_url,
                    model=args.model,
                    api_key=api_key,
                    temperature=0.0,
                )
                analyzer = StructuredSemanticAnalyzer(analysis_adapter)
        elif args.analyze_events:
            raise SystemExit("--analyze-events requires --model and --base-url")
        engine = ConversationEngine(
            args.persona,
            args.session,
            data_root=Path(args.data_root),
            analyzer=analyzer,
        )
        turn = engine.run_turn(
            args.message,
            mode=args.mode,
            channel=args.channel,
            topics=tuple(args.topic),
            events=tuple(args.event),
            blockers=tuple(args.blocker),
            adapter=adapter,
        )
        _write_report(turn.audit(), args.output)
        return 0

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
