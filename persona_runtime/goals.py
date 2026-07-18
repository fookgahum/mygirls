from __future__ import annotations

import copy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .io import PERSONAS_ROOT, PersonaConfigError, load_yaml


class GoalManager:
    def __init__(self, persona_id: str, personas_root: Path = PERSONAS_ROOT) -> None:
        self.persona_id = persona_id
        self.path = personas_root / persona_id / "goals.yaml"
        document = load_yaml(self.path)
        if document.get("persona_id") != persona_id:
            raise PersonaConfigError(f"Goal persona mismatch: {self.path}")
        self.document = document
        self.goals = copy.deepcopy(document.get("goals", []))

    @staticmethod
    def _activation_score(goal: Mapping[str, Any], context: Mapping[str, Any]) -> float:
        activation = goal.get("activation", {})
        score = 0.0
        pairs = (
            ("event_any", "events", 18.0),
            ("intent_any", "intents", 12.0),
            ("mode_any", "modes", 5.0),
        )
        for activation_key, context_key, weight in pairs:
            expected = {str(value) for value in activation.get(activation_key, [])}
            current_value = context.get(context_key, [])
            if isinstance(current_value, str):
                current = {current_value}
            else:
                current = {str(value) for value in current_value}
            if expected & current:
                score += weight
        return score

    @classmethod
    def _matches(cls, goal: Mapping[str, Any], context: Mapping[str, Any]) -> bool:
        return cls._activation_score(goal, context) > 0

    def activate(self, context: Mapping[str, Any]) -> list[str]:
        available = {str(value) for value in context.get("facts", [])}
        blocked = {str(value) for value in context.get("blockers", [])}
        activated: list[str] = []
        for goal in self.goals:
            if goal.get("status") != "dormant" or not self._matches(goal, context):
                continue
            prerequisites = {str(value) for value in goal.get("prerequisites", [])}
            goal_blockers = {str(value) for value in goal.get("blockers", [])}
            if prerequisites - available or goal_blockers & blocked:
                continue
            goal["status"] = "active"
            goal["updated_at"] = datetime.now(timezone.utc).isoformat()
            activated.append(str(goal["goal_id"]))
        return activated

    def select(self, context: Mapping[str, Any]) -> dict[str, Any] | None:
        self.activate(context)
        blocked = {str(value) for value in context.get("blockers", [])}
        candidates = []
        for goal in self.goals:
            if goal.get("status") != "active":
                continue
            score = float(goal.get("priority", 50))
            score += self._activation_score(goal, context)
            if set(map(str, goal.get("blockers", []))) & blocked:
                score -= 30
            score += max(0.0, 1.0 - float(goal.get("progress", 0.0))) * 5
            candidates.append((score, str(goal.get("goal_id")), goal))
        if not candidates:
            return None
        candidates.sort(key=lambda item: (-item[0], item[1]))
        return copy.deepcopy(candidates[0][2])

    def update(
        self,
        goal_id: str,
        *,
        progress_delta: float = 0.0,
        status: str | None = None,
        source_event: str,
    ) -> dict[str, Any]:
        allowed_statuses = {"dormant", "active", "blocked", "completed", "abandoned"}
        for goal in self.goals:
            if goal.get("goal_id") != goal_id:
                continue
            progress = max(0.0, min(1.0, float(goal.get("progress", 0.0)) + progress_delta))
            goal["progress"] = round(progress, 4)
            if status is not None:
                if status not in allowed_statuses:
                    raise PersonaConfigError(f"Invalid goal status: {status}")
                if status == "completed" and not goal.get("completion_conditions"):
                    raise PersonaConfigError(
                        f"Continuous goal cannot be auto-completed: {goal_id}"
                    )
                goal["status"] = status
            goal["updated_at"] = datetime.now(timezone.utc).isoformat()
            goal.setdefault("runtime_history", []).append(
                {
                    "source_event": source_event,
                    "progress_delta": progress_delta,
                    "status": goal["status"],
                    "progress": goal["progress"],
                    "recorded_at": goal["updated_at"],
                }
            )
            return copy.deepcopy(goal)
        raise PersonaConfigError(f"Unknown goal: {goal_id}")

    def snapshot(self) -> dict[str, Any]:
        return {"persona_id": self.persona_id, "goals": copy.deepcopy(self.goals)}

    def runtime_snapshot(self) -> dict[str, Any]:
        return {
            "persona_id": self.persona_id,
            "goals": [
                {
                    "goal_id": goal["goal_id"],
                    "status": goal.get("status"),
                    "progress": goal.get("progress"),
                    "updated_at": goal.get("updated_at"),
                    "runtime_history": copy.deepcopy(goal.get("runtime_history", [])),
                }
                for goal in self.goals
            ],
        }

    def restore_runtime(self, snapshot: Mapping[str, Any]) -> None:
        if snapshot.get("persona_id") != self.persona_id:
            raise PersonaConfigError("Goal runtime snapshot persona mismatch")
        saved = {
            str(item.get("goal_id")): item
            for item in snapshot.get("goals", [])
            if isinstance(item, Mapping)
        }
        declared = {str(goal.get("goal_id")) for goal in self.goals}
        unknown = set(saved) - declared
        if unknown:
            raise PersonaConfigError(f"Unknown goals in runtime snapshot: {sorted(unknown)}")
        allowed_statuses = {"dormant", "active", "blocked", "completed", "abandoned"}
        for goal in self.goals:
            runtime = saved.get(str(goal.get("goal_id")))
            if runtime is None:
                continue
            status = str(runtime.get("status", goal.get("status")))
            if status not in allowed_statuses:
                raise PersonaConfigError(f"Invalid restored goal status: {status}")
            progress = float(runtime.get("progress", goal.get("progress", 0.0)))
            goal["status"] = status
            goal["progress"] = round(max(0.0, min(1.0, progress)), 4)
            goal["updated_at"] = runtime.get("updated_at")
            goal["runtime_history"] = copy.deepcopy(runtime.get("runtime_history", []))
