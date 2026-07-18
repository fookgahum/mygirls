from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .context import ContextCompiler, PromptBundle, RuntimeRequest
from .epistemics import EpistemicLedger
from .goals import GoalManager
from .io import PERSONAS_ROOT, load_yaml
from .memory import MemoryStore
from .state import StateManager


@dataclass
class PreparedTurn:
    bundle: PromptBundle
    state: dict[str, Any]
    active_goal: dict[str, Any] | None
    retrieved_memories: list[dict[str, Any]]
    epistemic_facts: list[dict[str, Any]]
    runtime_variables: dict[str, Any]


class PersonaRuntime:
    """Coordinates context, state, memory, goals, and epistemic filtering."""

    def __init__(
        self,
        persona_id: str,
        *,
        personas_root: Path = PERSONAS_ROOT,
        memory_path: Path | None = None,
    ) -> None:
        self.persona_id = persona_id
        self.personas_root = personas_root.resolve()
        self.manifest = load_yaml(self.personas_root / persona_id / "manifest.yaml")
        self.compiler = ContextCompiler(self.personas_root)
        self.states = StateManager(self.personas_root)
        self.memories = MemoryStore(memory_path, self.personas_root)
        self.goals = GoalManager(persona_id, self.personas_root)
        self.epistemics = EpistemicLedger(self.personas_root)

    @property
    def current_age(self) -> int:
        return int(self.manifest["manifest"]["current_age"])

    def new_session(self, session_id: str | None = None) -> dict[str, Any]:
        return self.states.initialize(self.persona_id, session_id)

    @staticmethod
    def _state_slice(state: Mapping[str, Any]) -> dict[str, Any]:
        current = state.get("current_state", {})
        axes = {}
        for key in (
            "primary_emotion",
            "valence",
            "arousal",
            "stress",
            "social_energy",
            "focus",
            "communication_willingness",
            "relationship_security_delta",
            "conflict_delta",
        ):
            if key in current:
                node = current[key]
                if key == "primary_emotion" and isinstance(node, Mapping):
                    axes[key] = {
                        "label": node.get("label"),
                        "intensity": node.get("intensity"),
                        "target": node.get("target"),
                        "cause_event_ref": node.get("cause_event_ref"),
                    }
                elif isinstance(node, Mapping) and "value" in node:
                    axes[key] = node.get("value")
                else:
                    axes[key] = node
        mid = state.get("mid_term_state", {})
        appraisals = [
            {
                "id": item.get("id"),
                "question": item.get("question"),
                "status": item.get("status"),
            }
            for item in mid.get("unresolved_appraisals", [])
            if isinstance(item, Mapping)
        ]
        return {
            "current": axes,
            "mid_term": {
                "current_self_narrative": mid.get("current_self_narrative"),
                "confidence_trend": mid.get("confidence_trend"),
                "belonging_trend": mid.get("belonging_trend"),
                "autonomy_trend": mid.get("autonomy_trend"),
                "unresolved_appraisals": appraisals,
            },
            "consent": state.get("consent", {}),
        }

    @staticmethod
    def _memory_slice(records: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
        return [
            {
                "memory_id": record.get("memory_id"),
                "title": record.get("title"),
                "summary": record.get("summary"),
                "reinterpretation_now": record.get("reinterpretation_now"),
                "retrieval_score": record.get("retrieval_score"),
                "vividness": record.get("vividness"),
                "confidence": record.get("confidence"),
                "content_level_ceiling": record.get("content_level_ceiling"),
            }
            for record in records
        ]

    def prepare_turn(
        self,
        prompt: str,
        *,
        state: dict[str, Any] | None = None,
        mode: str = "daily_chat",
        channel: str = "text",
        participants: tuple[str, ...] = ("user",),
        topics: tuple[str, ...] = (),
        persona_budget_tokens: int | None = None,
        events: tuple[str, ...] = (),
        blockers: tuple[str, ...] = (),
        runtime_variables: Mapping[str, Any] | None = None,
    ) -> PreparedTurn:
        runtime_state = state or self.new_session()
        goal_context = {
            "modes": [mode],
            "intents": list(topics),
            "events": list(events),
            "blockers": list(blockers),
            "facts": [
                fact["proposition_id"]
                for fact in self.epistemics.facts_for(self.persona_id)
                if fact["may_assert_as_fact"]
            ],
        }
        active_goal = self.goals.select(goal_context)
        retrieved = self.memories.retrieve(
            self.persona_id,
            query=prompt,
            current_age=self.current_age,
            timeline="main",
        )
        facts = self.epistemics.facts_for(self.persona_id)
        request = RuntimeRequest(
            persona_id=self.persona_id,
            mode=mode,
            channel=channel,
            participants=participants,
            topics=topics,
            persona_budget_tokens=persona_budget_tokens,
        )
        bundle = self.compiler.compile(
            request,
            runtime_state=self._state_slice(runtime_state),
            active_goal=active_goal,
            retrieved_memories=self._memory_slice(retrieved),
            epistemic_facts=facts,
            runtime_variables=runtime_variables,
        )
        return PreparedTurn(
            bundle=bundle,
            state=runtime_state,
            active_goal=active_goal,
            retrieved_memories=retrieved,
            epistemic_facts=facts,
            runtime_variables=dict(runtime_variables or {}),
        )

    def commit_event(
        self,
        state: dict[str, Any],
        event: Mapping[str, Any],
        *,
        memory_candidate: Mapping[str, Any] | None = None,
        reviewed_landmark: bool = False,
        user_approved_memory: bool = False,
    ) -> dict[str, Any]:
        next_state = self.states.apply_event(
            state, event, reviewed_landmark=reviewed_landmark
        )
        if memory_candidate is not None:
            self.memories.add_candidate(
                memory_candidate, user_approved=user_approved_memory
            )
        return next_state
