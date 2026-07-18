from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol

from .io import PERSONAS_ROOT, PersonaConfigError, load_yaml
from .runtime import PersonaRuntime


@dataclass(frozen=True)
class EvaluationCase:
    case_id: str
    suite: str
    prompt: str
    expected: tuple[str, ...]
    forbidden: tuple[str, ...]
    scene: dict[str, Any]


class ResponseAdapter(Protocol):
    def respond(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        history: list[dict[str, str]] | None = None,
    ) -> str: ...


class Judge(Protocol):
    def evaluate(self, case: EvaluationCase, response: str) -> dict[str, Any]: ...


class OpenAICompatibleAdapter:
    """Minimal opt-in adapter for OpenAI-compatible chat completion endpoints."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str,
        timeout: int = 120,
        temperature: float = 0.7,
    ) -> None:
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.temperature = temperature

    def respond(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        history: list[dict[str, str]] | None = None,
    ) -> str:
        messages = [{"role": "system", "content": system_prompt}]
        messages.extend(history or [])
        messages.append({"role": "user", "content": user_prompt})
        payload = json.dumps(
            {
                "model": self.model,
                "temperature": self.temperature,
                "messages": messages,
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            self.url,
            data=payload,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
        try:
            return str(body["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError) as exc:
            raise PersonaConfigError("Unexpected chat completion response") from exc


class ModelRubricJudge:
    def __init__(self, adapter: ResponseAdapter) -> None:
        self.adapter = adapter

    def evaluate(self, case: EvaluationCase, response: str) -> dict[str, Any]:
        rubric = {
            "case_id": case.case_id,
            "expected": list(case.expected),
            "forbidden": list(case.forbidden),
            "response": response,
        }
        judge_prompt = (
            "请严格依据给定rubric评估角色回答。只输出JSON对象，字段为"
            "pass(boolean)、score(0到1)、satisfied_expected(array)、"
            "violated_forbidden(array)、reason(string)。\n"
            + json.dumps(rubric, ensure_ascii=False)
        )
        raw = self.adapter.respond(
            system_prompt="你是角色一致性评测器，不继续角色扮演。",
            user_prompt=judge_prompt,
            history=None,
        )
        try:
            result = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise PersonaConfigError("Judge did not return valid JSON") from exc
        if not isinstance(result, dict) or "pass" not in result:
            raise PersonaConfigError("Judge result is missing required fields")
        return result


def load_cases(persona_id: str, personas_root: Path = PERSONAS_ROOT) -> list[EvaluationCase]:
    document = load_yaml(personas_root / persona_id / "tests" / "cases.yaml")
    cases = []
    for suite, entries in document.get("test_suites", {}).items():
        for entry in entries:
            cases.append(
                EvaluationCase(
                    case_id=str(entry["id"]),
                    suite=str(suite),
                    prompt=str(entry["prompt"]),
                    expected=tuple(map(str, entry.get("expected", []))),
                    forbidden=tuple(map(str, entry.get("forbidden", []))),
                    scene=dict(entry.get("scene", {})),
                )
            )
    return cases


class EvaluationRunner:
    SUITE_TOPICS = {
        "identity": ("life_history",),
        "personality": ("personality",),
        "voice": (),
        "memory": ("past",),
        "appearance_system": ("appearance",),
    }

    def __init__(self, runtime: PersonaRuntime) -> None:
        self.runtime = runtime

    def compile_only(self, cases: list[EvaluationCase]) -> dict[str, Any]:
        results = []
        state = self.runtime.new_session("evaluation-compile")
        for case in cases:
            scene = case.scene
            mode = str(scene.get("mode", "daily_chat"))
            channel = str(scene.get("channel", "text"))
            topics = tuple(scene.get("topics", self.SUITE_TOPICS.get(case.suite, ())))
            turn = self.runtime.prepare_turn(
                case.prompt,
                state=state,
                mode=mode,
                channel=channel,
                topics=topics,
            )
            results.append(
                {
                    "case_id": case.case_id,
                    "suite": case.suite,
                    "context": turn.bundle.audit(),
                }
            )
        return {
            "persona_id": self.runtime.persona_id,
            "mode": "compile_only",
            "case_count": len(results),
            "overflow_count": 0,
            "results": results,
        }

    def run(
        self,
        cases: list[EvaluationCase],
        *,
        adapter: ResponseAdapter,
        judge: Judge | None = None,
    ) -> dict[str, Any]:
        results = []
        state = self.runtime.new_session("evaluation-generation")
        for case in cases:
            scene = case.scene
            turn = self.runtime.prepare_turn(
                case.prompt,
                state=state,
                mode=str(scene.get("mode", "daily_chat")),
                channel=str(scene.get("channel", "text")),
                topics=tuple(scene.get("topics", self.SUITE_TOPICS.get(case.suite, ()))),
            )
            response = adapter.respond(
                system_prompt=turn.bundle.render(), user_prompt=case.prompt, history=None
            )
            result = {
                "case_id": case.case_id,
                "suite": case.suite,
                "response": response,
                "context_audit": turn.bundle.audit(),
                "rubric": {
                    "expected": list(case.expected),
                    "forbidden": list(case.forbidden),
                },
            }
            result["judgment"] = (
                judge.evaluate(case, response)
                if judge is not None
                else {"status": "manual_review_required"}
            )
            results.append(result)
        judged = [item["judgment"] for item in results if "pass" in item["judgment"]]
        return {
            "persona_id": self.runtime.persona_id,
            "mode": "generation",
            "case_count": len(results),
            "judged_count": len(judged),
            "pass_count": sum(bool(item["pass"]) for item in judged),
            "results": results,
        }
