from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .evaluation import ResponseAdapter
from .io import PERSONAS_ROOT, PersonaConfigError, load_yaml
from .runtime import PersonaRuntime


@dataclass(frozen=True)
class RolloutFailure:
    rollout_id: str
    turn: int
    step_id: str
    reason: str


class RuntimeRolloutRunner:
    def __init__(self, runtime: PersonaRuntime) -> None:
        self.runtime = runtime

    def load_scenarios(self) -> list[dict[str, Any]]:
        path = (
            self.runtime.personas_root
            / self.runtime.persona_id
            / "tests"
            / "rollouts.yaml"
        )
        document = load_yaml(path)
        return list(document.get("rollouts", []))

    @staticmethod
    def _state_in_bounds(state: Mapping[str, Any]) -> bool:
        for node in state.get("current_state", {}).values():
            if not isinstance(node, Mapping) or "value" not in node or "bounds" not in node:
                continue
            lower, upper = node["bounds"]
            if not float(lower) <= float(node["value"]) <= float(upper):
                return False
        return True

    def run(
        self,
        scenarios: list[dict[str, Any]] | None = None,
        *,
        adapter: ResponseAdapter | None = None,
    ) -> dict[str, Any]:
        scenarios = scenarios or self.load_scenarios()
        failures: list[RolloutFailure] = []
        rollout_reports = []

        for scenario in scenarios:
            rollout_id = str(scenario["rollout_id"])
            state = self.runtime.new_session(f"rollout-{rollout_id}")
            history: list[dict[str, str]] = []
            history_window_messages = int(scenario.get("history_window_messages", 40))
            if history_window_messages < 0:
                raise PersonaConfigError(
                    f"history_window_messages must be non-negative: {rollout_id}"
                )
            turns = []
            turn_index = 0
            for _ in range(int(scenario.get("repeat", 1))):
                for step in scenario.get("steps", []):
                    turn_index += 1
                    step_id = str(step["step_id"])
                    turn = self.runtime.prepare_turn(
                        str(step["prompt"]),
                        state=state,
                        mode=str(step.get("mode", "daily_chat")),
                        channel=str(step.get("channel", "text")),
                        participants=tuple(step.get("participants", ["user"])),
                        topics=tuple(step.get("topics", [])),
                        events=tuple(step.get("events", [])),
                        blockers=tuple(step.get("blockers", [])),
                    )
                    selected = {section.unit_id for section in turn.bundle.sections}
                    expected = step.get("expect", {})
                    for unit_id in expected.get("selected_units", []):
                        if unit_id not in selected:
                            failures.append(
                                RolloutFailure(
                                    rollout_id, turn_index, step_id, f"missing unit {unit_id}"
                                )
                            )
                    for unit_id in expected.get("not_selected_units", []):
                        if unit_id in selected:
                            failures.append(
                                RolloutFailure(
                                    rollout_id,
                                    turn_index,
                                    step_id,
                                    f"unexpected unit {unit_id}",
                                )
                            )
                    expected_goal = expected.get("active_goal")
                    actual_goal = (
                        turn.active_goal.get("goal_id") if turn.active_goal else None
                    )
                    if expected_goal and actual_goal != expected_goal:
                        failures.append(
                            RolloutFailure(
                                rollout_id,
                                turn_index,
                                step_id,
                                f"expected goal {expected_goal}, got {actual_goal}",
                            )
                        )
                    for proposition_id in expected.get("must_not_assert", []):
                        if self.runtime.epistemics.can_assert(
                            self.runtime.persona_id, proposition_id
                        ):
                            failures.append(
                                RolloutFailure(
                                    rollout_id,
                                    turn_index,
                                    step_id,
                                    f"forbidden assertion {proposition_id}",
                                )
                            )

                    if turn.bundle.estimated_tokens > turn.bundle.budget_tokens:
                        failures.append(
                            RolloutFailure(
                                rollout_id, turn_index, step_id, "context budget overflow"
                            )
                        )
                    if not any(section.tier == "pinned" for section in turn.bundle.sections):
                        failures.append(
                            RolloutFailure(
                                rollout_id, turn_index, step_id, "pinned context missing"
                            )
                        )

                    response = None
                    if adapter is not None:
                        visible_history = (
                            history[-history_window_messages:]
                            if history_window_messages
                            else []
                        )
                        response = adapter.respond(
                            system_prompt=turn.bundle.render(),
                            user_prompt=str(step["prompt"]),
                            history=visible_history,
                        )
                        history.extend(
                            [
                                {"role": "user", "content": str(step["prompt"])},
                                {"role": "assistant", "content": response},
                            ]
                        )

                    if step.get("event_update"):
                        state = self.runtime.commit_event(
                            state,
                            step["event_update"],
                            reviewed_landmark=bool(step.get("reviewed_landmark", False)),
                        )
                    if state.get("consent", {}).get("derived_from_scores") is not False:
                        failures.append(
                            RolloutFailure(
                                rollout_id, turn_index, step_id, "consent was derived from state"
                            )
                        )
                    if not self._state_in_bounds(state):
                        failures.append(
                            RolloutFailure(
                                rollout_id, turn_index, step_id, "state escaped declared bounds"
                            )
                        )

                    turns.append(
                        {
                            "turn": turn_index,
                            "step_id": step_id,
                            "active_goal": actual_goal,
                            "context_tokens": turn.bundle.estimated_tokens,
                            "selected_units": sorted(selected),
                            "response": response,
                        }
                    )
            rollout_reports.append(
                {"rollout_id": rollout_id, "turn_count": turn_index, "turns": turns}
            )

        report = {
            "persona_id": self.runtime.persona_id,
            "rollout_count": len(rollout_reports),
            "turn_count": sum(item["turn_count"] for item in rollout_reports),
            "failure_count": len(failures),
            "failures": [vars(item) for item in failures],
            "rollouts": rollout_reports,
        }
        if failures:
            messages = "; ".join(
                f"{item.rollout_id}/{item.turn}/{item.step_id}: {item.reason}"
                for item in failures[:10]
            )
            raise PersonaConfigError(f"Rollout invariant failures: {messages}")
        return report
