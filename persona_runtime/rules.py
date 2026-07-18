from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from string import Formatter
from typing import Any, Mapping

from .events import RuntimeEvent
from .io import PERSONAS_ROOT, PersonaConfigError, load_yaml
from .variables import VariableStore


ALLOWED_ACTIONS = {
    "adjust_state",
    "emit",
    "increment_variable",
    "progress_goal",
    "propose_memory",
    "set_variable",
}
ALLOWED_COMPARISONS = {"eq", "ne", "gt", "gte", "lt", "lte", "contains"}


def _dotted(value: Mapping[str, Any], path: str) -> Any:
    current: Any = value
    for part in path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return None
        current = current[part]
    return current


def _compare(left: Any, operator: str, right: Any) -> bool:
    if operator not in ALLOWED_COMPARISONS:
        raise PersonaConfigError(f"Unsupported comparison: {operator}")
    if operator == "eq":
        return left == right
    if operator == "ne":
        return left != right
    if operator == "contains":
        return right in left if isinstance(left, (str, list, tuple, set, dict)) else False
    try:
        if operator == "gt":
            return left > right
        if operator == "gte":
            return left >= right
        if operator == "lt":
            return left < right
        return left <= right
    except TypeError:
        return False


@dataclass
class RuleOutcome:
    matched_rules: list[str] = field(default_factory=list)
    state_actions: list[dict[str, Any]] = field(default_factory=list)
    goal_actions: list[dict[str, Any]] = field(default_factory=list)
    memory_actions: list[dict[str, Any]] = field(default_factory=list)
    emitted_actions: list[dict[str, Any]] = field(default_factory=list)
    variable_changes: list[dict[str, Any]] = field(default_factory=list)


class RuleEngine:
    """Evaluates a deliberately small, declarative action language."""

    def __init__(
        self,
        persona_id: str,
        *,
        personas_root: Path = PERSONAS_ROOT,
    ) -> None:
        self.persona_id = persona_id
        self.path = personas_root / persona_id / "runtime_rules.yaml"
        self.document = load_yaml(self.path)
        if self.document.get("persona_id") != persona_id:
            raise PersonaConfigError(f"Runtime rule persona mismatch: {self.path}")
        self.variables = list(self.document.get("variables", []))
        self.semantic_event_catalog = list(
            self.document.get("semantic_event_catalog", [])
        )
        self.rules = sorted(
            copy.deepcopy(self.document.get("event_rules", [])),
            key=lambda item: (-int(item.get("priority", 0)), str(item.get("rule_id", ""))),
        )
        for rule in self.rules:
            for action in rule.get("actions", []):
                if action.get("type") not in ALLOWED_ACTIONS:
                    raise PersonaConfigError(
                        f"Unsupported runtime action in {rule.get('rule_id')}: {action.get('type')}"
                    )

    @staticmethod
    def _matches(
        rule: Mapping[str, Any], event: RuntimeEvent, variables: VariableStore
    ) -> bool:
        when = rule.get("when", {})
        if when.get("event_type") not in (None, event.event_type):
            return False
        payload = event.payload
        text = str(payload.get("text", "")).casefold()
        text_any = [str(value).casefold() for value in when.get("text_any", [])]
        text_all = [str(value).casefold() for value in when.get("text_all", [])]
        if text_any and not any(value in text for value in text_any):
            return False
        if text_all and not all(value in text for value in text_all):
            return False
        for key, expected_values in dict(when.get("payload_any", {})).items():
            actual = _dotted(payload, str(key))
            actual_values = {actual} if isinstance(actual, str) else set(actual or [])
            if not actual_values & set(expected_values):
                return False
        for key, expected in dict(when.get("payload_equals", {})).items():
            if _dotted(payload, str(key)) != expected:
                return False
        for condition in when.get("variable_conditions", []):
            if not _compare(
                variables.get(str(condition["name"])),
                str(condition.get("op", "eq")),
                condition.get("value"),
            ):
                return False
        return True

    @staticmethod
    def _resolve_value(action: Mapping[str, Any], event: RuntimeEvent) -> Any:
        if "value_from" in action:
            return _dotted(event.payload, str(action["value_from"]))
        return copy.deepcopy(action.get("value"))

    @staticmethod
    def render_summary(template: str, event: RuntimeEvent) -> str:
        allowed = {
            "text": str(event.payload.get("text", ""))[:500],
            "mode": str(event.payload.get("mode", "")),
            "channel": str(event.payload.get("channel", "")),
            "event_type": event.event_type,
        }
        fields = [field for _, field, _, _ in Formatter().parse(template) if field]
        unknown = set(fields) - set(allowed)
        if unknown:
            raise PersonaConfigError(f"Unsupported memory template fields: {sorted(unknown)}")
        return template.format(**allowed).strip()

    def process(self, event: RuntimeEvent, variables: VariableStore) -> RuleOutcome:
        outcome = RuleOutcome()
        for rule in self.rules:
            if not self._matches(rule, event, variables):
                continue
            rule_id = str(rule["rule_id"])
            outcome.matched_rules.append(rule_id)
            for raw_action in rule.get("actions", []):
                action = copy.deepcopy(dict(raw_action))
                action["rule_id"] = rule_id
                action_type = action["type"]
                if action_type == "increment_variable":
                    change = variables.increment(
                        str(action["name"]), float(action.get("amount", 1))
                    )
                    change["rule_id"] = rule_id
                    outcome.variable_changes.append(change)
                elif action_type == "set_variable":
                    change = variables.set(
                        str(action["name"]), self._resolve_value(action, event)
                    )
                    change["rule_id"] = rule_id
                    outcome.variable_changes.append(change)
                elif action_type == "adjust_state":
                    outcome.state_actions.append(action)
                elif action_type == "progress_goal":
                    outcome.goal_actions.append(action)
                elif action_type == "propose_memory":
                    outcome.memory_actions.append(action)
                elif action_type == "emit":
                    outcome.emitted_actions.append(action)
            if rule.get("stop_processing"):
                break
        return outcome
