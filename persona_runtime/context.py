from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from .io import (
    PERSONAS_ROOT,
    PersonaConfigError,
    dump_yaml,
    load_yaml,
    resolve_persona_path,
    select_document,
)


class ContextOverflowError(RuntimeError):
    """Raised when pinned persona context cannot fit within the allowed budget."""


@dataclass(frozen=True)
class RuntimeRequest:
    persona_id: str
    mode: str = "daily_chat"
    channel: str = "text"
    participants: tuple[str, ...] = ("user",)
    topics: tuple[str, ...] = ()
    persona_budget_tokens: int | None = None

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "RuntimeRequest":
        return cls(
            persona_id=str(value["persona_id"]),
            mode=str(value.get("mode", "daily_chat")),
            channel=str(value.get("channel", "text")),
            participants=tuple(value.get("participants", ("user",))),
            topics=tuple(value.get("topics", ())),
            persona_budget_tokens=value.get("persona_budget_tokens"),
        )


@dataclass(frozen=True)
class PromptSection:
    unit_id: str
    tier: str
    priority: int
    source: str
    text: str
    estimated_tokens: int
    used_fallback: bool = False


@dataclass(frozen=True)
class OmittedUnit:
    unit_id: str
    reason: str
    estimated_tokens: int = 0


@dataclass
class PromptBundle:
    request: RuntimeRequest
    budget_tokens: int
    sections: list[PromptSection] = field(default_factory=list)
    omitted: list[OmittedUnit] = field(default_factory=list)

    @property
    def estimated_tokens(self) -> int:
        return sum(section.estimated_tokens for section in self.sections)

    def render(self) -> str:
        parts = []
        for section in self.sections:
            parts.append(
                f"## {section.unit_id}\n"
                f"source: {section.source}\n"
                f"{section.text}"
            )
        return "\n\n".join(parts)

    def audit(self) -> dict[str, Any]:
        return {
            "persona_id": self.request.persona_id,
            "mode": self.request.mode,
            "channel": self.request.channel,
            "topics": list(self.request.topics),
            "budget_tokens": self.budget_tokens,
            "estimated_tokens": self.estimated_tokens,
            "selected": [
                {
                    "unit_id": section.unit_id,
                    "tier": section.tier,
                    "priority": section.priority,
                    "source": section.source,
                    "estimated_tokens": section.estimated_tokens,
                    "used_fallback": section.used_fallback,
                }
                for section in self.sections
            ],
            "omitted": [vars(unit) for unit in self.omitted],
        }


class ContextCompiler:
    TIER_ORDER = {"pinned": 0, "conditional": 1, "optional": 2}

    def __init__(self, personas_root: Path = PERSONAS_ROOT) -> None:
        self.personas_root = personas_root.resolve()

    def _estimate_tokens(self, text: str, chars_per_token: float) -> int:
        return max(1, math.ceil(len(text) / chars_per_token))

    @staticmethod
    def _normalize(values: Iterable[Any]) -> set[str]:
        normalized = set()
        for value in values:
            item = str(value).strip().lower()
            if item in {"{{user}}", "user"}:
                item = "user"
            normalized.add(item)
        return normalized

    def _is_active(self, activation: Mapping[str, Any], request: RuntimeRequest) -> bool:
        if activation.get("always") is True:
            return True

        criteria: list[bool] = []
        if activation.get("modes"):
            criteria.append(request.mode.lower() in self._normalize(activation["modes"]))
        if activation.get("channels"):
            criteria.append(request.channel.lower() in self._normalize(activation["channels"]))
        if activation.get("participant_any"):
            expected = self._normalize(activation["participant_any"])
            criteria.append(bool(expected & self._normalize(request.participants)))
        if activation.get("topic_any"):
            expected = self._normalize(activation["topic_any"])
            criteria.append(bool(expected & self._normalize(request.topics)))
        return any(criteria)

    def _static_section(
        self,
        unit: Mapping[str, Any],
        profile_path: Path,
        request: RuntimeRequest,
        chars_per_token: float,
    ) -> PromptSection:
        source_path = resolve_persona_path(profile_path.parent, str(unit["source"]))
        document = load_yaml(source_path)
        selectors = list(unit.get("select", []))
        selected = select_document(document, selectors, request)
        rendered = dump_yaml(selected)
        max_tokens = int(unit.get("max_tokens", 1000))
        source_label = str(source_path.relative_to(self.personas_root))
        overhead = f"## {unit['unit_id']}\nsource: {source_label}\n"
        estimated = self._estimate_tokens(overhead + rendered, chars_per_token)
        used_fallback = False
        if estimated > max_tokens:
            fallback = str(unit.get("fallback_summary", "")).strip()
            if not fallback:
                raise ContextOverflowError(
                    f"{unit['unit_id']} exceeds {max_tokens} tokens and has no fallback"
                )
            rendered = dump_yaml({"summary": fallback})
            estimated = self._estimate_tokens(overhead + rendered, chars_per_token)
            used_fallback = True
            if estimated > max_tokens:
                raise ContextOverflowError(
                    f"Fallback for {unit['unit_id']} exceeds {max_tokens} tokens"
                )
        return PromptSection(
            unit_id=str(unit["unit_id"]),
            tier=str(unit.get("tier", "conditional")),
            priority=int(unit.get("priority", 50)),
            source=source_label,
            text=rendered,
            estimated_tokens=estimated,
            used_fallback=used_fallback,
        )

    def _dynamic_section(
        self,
        name: str,
        value: Any,
        policy: Mapping[str, Any],
        chars_per_token: float,
    ) -> PromptSection | None:
        if value in (None, {}, []):
            return None
        settings = policy.get("dynamic_sections", {}).get(name, {})
        text = dump_yaml(value)
        max_tokens = int(settings.get("max_tokens", 1000))
        overhead = f"## DYNAMIC-{name.upper()}\nsource: runtime\n"
        estimated = self._estimate_tokens(overhead + text, chars_per_token)
        if estimated > max_tokens:
            raise ContextOverflowError(
                f"Dynamic section {name} exceeds {max_tokens} tokens; pre-summarize it"
            )
        return PromptSection(
            unit_id=f"DYNAMIC-{name.upper()}",
            tier=str(settings.get("tier", "conditional")),
            priority=int(settings.get("priority", 80)),
            source="runtime",
            text=text,
            estimated_tokens=estimated,
        )

    def compile(
        self,
        request: RuntimeRequest,
        *,
        runtime_state: Mapping[str, Any] | None = None,
        active_goal: Mapping[str, Any] | None = None,
        retrieved_memories: list[Mapping[str, Any]] | None = None,
        epistemic_facts: list[Mapping[str, Any]] | None = None,
        runtime_variables: Mapping[str, Any] | None = None,
    ) -> PromptBundle:
        profile_path = self.personas_root / request.persona_id / "context_profile.yaml"
        profile = load_yaml(profile_path)
        if profile.get("persona_id") != request.persona_id:
            raise PersonaConfigError(f"Context profile persona mismatch: {profile_path}")

        policy_path = resolve_persona_path(profile_path.parent, str(profile["policy_ref"]))
        policy = load_yaml(policy_path)
        chars_per_token = float(policy["token_estimation"]["chars_per_token"])
        policy_budget = int(policy["default_budget"]["persona_context_tokens"])
        requested_budget = request.persona_budget_tokens or policy_budget
        if int(requested_budget) <= 0:
            raise PersonaConfigError("Persona context budget must be positive")
        budget = min(int(requested_budget), policy_budget)
        bundle = PromptBundle(request=request, budget_tokens=budget)

        candidates: list[tuple[int, PromptSection]] = []
        for index, unit in enumerate(profile.get("context_units", [])):
            if not self._is_active(unit.get("activation", {}), request):
                bundle.omitted.append(OmittedUnit(str(unit["unit_id"]), "not_activated"))
                continue
            section = self._static_section(
                unit, profile_path, request, chars_per_token
            )
            candidates.append((index, section))

        dynamic_values = {
            "runtime_state": runtime_state,
            "active_goal": active_goal,
            "retrieved_memories": retrieved_memories,
            "epistemic_facts": epistemic_facts,
            "runtime_variables": runtime_variables,
        }
        dynamic_index = len(candidates) + len(profile.get("context_units", []))
        for name, value in dynamic_values.items():
            section = self._dynamic_section(name, value, policy, chars_per_token)
            if section is not None:
                candidates.append((dynamic_index, section))
                dynamic_index += 1

        candidates.sort(
            key=lambda item: (
                self.TIER_ORDER.get(item[1].tier, 99),
                -item[1].priority,
                item[0],
            )
        )
        used = 0
        for _, section in candidates:
            if used + section.estimated_tokens <= budget:
                bundle.sections.append(section)
                used += section.estimated_tokens
                continue
            if section.tier == "pinned":
                raise ContextOverflowError(
                    f"Pinned context overflow at {section.unit_id}: "
                    f"{used}+{section.estimated_tokens}>{budget}"
                )
            bundle.omitted.append(
                OmittedUnit(section.unit_id, "persona_budget_exceeded", section.estimated_tokens)
            )

        return bundle
