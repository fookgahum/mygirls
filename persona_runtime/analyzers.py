from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping, Protocol

from .io import PersonaConfigError


class AnalyzerAdapter(Protocol):
    def respond(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        history: list[dict[str, str]] | None = None,
    ) -> str: ...


@dataclass(frozen=True)
class SemanticEventProposal:
    event_type: str
    confidence: float
    evidence_excerpt: str
    source: str = "semantic_analyzer"


class SemanticAnalyzer(Protocol):
    def analyze(
        self,
        *,
        persona_id: str,
        user_message: str,
        mode: str,
        topics: tuple[str, ...],
        history: list[dict[str, str]],
        event_catalog: list[Mapping[str, Any]],
    ) -> list[SemanticEventProposal]: ...


class StructuredSemanticAnalyzer:
    """Model-assisted classifier that can propose only declared semantic events."""

    def __init__(
        self,
        adapter: AnalyzerAdapter,
        *,
        confidence_threshold: float = 0.65,
        max_events: int = 3,
    ) -> None:
        if not 0.0 <= confidence_threshold <= 1.0:
            raise ValueError("confidence_threshold must be between 0 and 1")
        if max_events < 1:
            raise ValueError("max_events must be positive")
        self.adapter = adapter
        self.confidence_threshold = confidence_threshold
        self.max_events = max_events

    @staticmethod
    def _parse(raw: str) -> Mapping[str, Any]:
        text = raw.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        try:
            value = json.loads(text)
        except json.JSONDecodeError as exc:
            raise PersonaConfigError("Semantic analyzer did not return valid JSON") from exc
        if not isinstance(value, Mapping):
            raise PersonaConfigError("Semantic analyzer result must be an object")
        return value

    def analyze(
        self,
        *,
        persona_id: str,
        user_message: str,
        mode: str,
        topics: tuple[str, ...],
        history: list[dict[str, str]],
        event_catalog: list[Mapping[str, Any]],
    ) -> list[SemanticEventProposal]:
        allowed = {
            str(item["event_type"]): str(item.get("description", ""))
            for item in event_catalog
        }
        catalog_text = json.dumps(allowed, ensure_ascii=False, indent=2)
        request = {
            "persona_id": persona_id,
            "mode": mode,
            "topics": list(topics),
            "user_message": user_message,
            "allowed_events": allowed,
        }
        raw = self.adapter.respond(
            system_prompt=(
                "你是会话语义事件分类器，不扮演角色。只能从给定allowed_events中选择；"
                "不得提出状态分数、人格事实、同意、记忆或行动。没有明确证据时返回空数组。"
                "只输出JSON：{\"events\":[{\"event_type\":str,\"confidence\":0..1,"
                "\"evidence_excerpt\":str}]}。事件定义如下：\n" + catalog_text
            ),
            user_prompt=json.dumps(request, ensure_ascii=False),
            history=history[-6:],
        )
        document = self._parse(raw)
        entries = document.get("events", [])
        if not isinstance(entries, list):
            raise PersonaConfigError("Semantic analyzer events must be a list")
        proposals: list[SemanticEventProposal] = []
        seen: set[str] = set()
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            event_type = str(entry.get("event_type", ""))
            if event_type not in allowed or event_type in seen:
                continue
            confidence = max(0.0, min(1.0, float(entry.get("confidence", 0.0))))
            if confidence < self.confidence_threshold:
                continue
            proposals.append(
                SemanticEventProposal(
                    event_type=event_type,
                    confidence=confidence,
                    evidence_excerpt=str(entry.get("evidence_excerpt", ""))[:160],
                )
            )
            seen.add(event_type)
            if len(proposals) >= self.max_events:
                break
        return proposals
