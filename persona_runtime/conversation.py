from __future__ import annotations

import copy
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Protocol
from uuid import uuid4

from .analyzers import SemanticAnalyzer
from .events import EventBus, RuntimeEvent, utc_now
from .io import PERSONAS_ROOT, REPO_ROOT, PersonaConfigError, load_yaml
from .rules import RuleEngine
from .runtime import PersonaRuntime, PreparedTurn
from .variables import VariableStore


SESSION_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}$")
SENSITIVE_TEXT = re.compile(
    r"(?:密码|口令|验证码|身份证|银行卡|精确地址|家庭住址|password|passcode|api[_ -]?key)",
    re.IGNORECASE,
)


class ConversationAdapter(Protocol):
    def respond(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        history: list[dict[str, str]] | None = None,
    ) -> str: ...


@dataclass
class ConversationTurn:
    turn_index: int
    response: str | None
    prepared: PreparedTurn
    events: list[dict[str, Any]]
    pending_memories: list[dict[str, Any]]

    def audit(self) -> dict[str, Any]:
        return {
            "turn_index": self.turn_index,
            "response": self.response,
            "active_goal": (
                self.prepared.active_goal.get("goal_id")
                if self.prepared.active_goal
                else None
            ),
            "context": self.prepared.bundle.audit(),
            "events": copy.deepcopy(self.events),
            "pending_memories": copy.deepcopy(self.pending_memories),
        }


class ConversationEngine:
    """Persistent chat loop joining events, state, goals, memory, and frontend hooks."""

    def __init__(
        self,
        persona_id: str,
        session_id: str,
        *,
        personas_root: Path = PERSONAS_ROOT,
        data_root: Path | None = None,
        event_bus: EventBus | None = None,
        analyzer: SemanticAnalyzer | None = None,
    ) -> None:
        if not SESSION_ID.fullmatch(session_id):
            raise PersonaConfigError(f"Invalid session_id: {session_id}")
        self.persona_id = persona_id
        self.session_id = session_id
        self.personas_root = personas_root.resolve()
        self.data_root = (data_root or (REPO_ROOT / "runtime_data")).resolve()
        self.policy = load_yaml(
            self.personas_root / "_shared" / "runtime-interaction-policy.yaml"
        )
        self.rule_engine = RuleEngine(persona_id, personas_root=self.personas_root)
        self.event_bus = event_bus or EventBus(
            max_history=int(self.policy["event_bus"]["in_memory_history_max"])
        )
        self.analyzer = analyzer
        self.session_path = (
            self.data_root / "sessions" / persona_id / f"{session_id}.json"
        )
        self.continuity_path = (
            self.data_root / "personas" / persona_id / "continuity.json"
        )
        memory_path = self.data_root / "memories" / f"{persona_id}.json"
        self.runtime = PersonaRuntime(
            persona_id,
            personas_root=self.personas_root,
            memory_path=memory_path,
        )
        self.session = self._load_or_initialize()
        continuity = self._load_continuity()
        self._continuity_last_turn_at = None
        if continuity is not None:
            existing_consent = copy.deepcopy(
                self.session.get("state", {}).get("consent", {})
            )
            shared_state = copy.deepcopy(continuity["state"])
            shared_state["session_id"] = self.session_id
            shared_state["consent"] = existing_consent or self._default_consent()
            self.session["state"] = shared_state
            self.runtime.goals.restore_runtime(continuity["goal_state"])
            self._continuity_last_turn_at = continuity.get("last_turn_at")
        elif self.session.get("goal_state"):
            self.runtime.goals.restore_runtime(self.session["goal_state"])
        self.variables = VariableStore(
            persona_id,
            self.rule_engine.variables,
            data_root=self.data_root,
            session_values=self.session.get("variables", {}),
        )

    @staticmethod
    def _default_consent() -> dict[str, Any]:
        return {
            "explicitly_given": False,
            "withdrawn": False,
            "scope": None,
            "expires_at_scene_end": True,
            "derived_from_scores": False,
        }

    def _load_continuity(self) -> dict[str, Any] | None:
        if not self.continuity_path.is_file():
            return None
        value = json.loads(self.continuity_path.read_text(encoding="utf-8"))
        if not isinstance(value, dict) or value.get("persona_id") != self.persona_id:
            raise PersonaConfigError("Persona continuity file is invalid")
        if not isinstance(value.get("state"), dict) or not isinstance(
            value.get("goal_state"), dict
        ):
            raise PersonaConfigError("Persona continuity is missing state or goals")
        return value

    def _persist_continuity(self) -> None:
        state = copy.deepcopy(self.session["state"])
        state["session_id"] = None
        # Consent belongs to a scene/session and is never inherited by another chat.
        state["consent"] = self._default_consent()
        value = {
            "schema_version": 1,
            "persona_id": self.persona_id,
            "updated_at": utc_now(),
            "last_turn_at": self.session.get("last_turn_at"),
            "state": state,
            "goal_state": self.runtime.goals.runtime_snapshot(),
        }
        self.continuity_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.continuity_path.with_suffix(
            self.continuity_path.suffix + ".tmp"
        )
        temporary.write_text(
            json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporary.replace(self.continuity_path)

    def _load_or_initialize(self) -> dict[str, Any]:
        if self.session_path.is_file():
            value = json.loads(self.session_path.read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                raise PersonaConfigError("Conversation session must be a JSON object")
            if value.get("persona_id") != self.persona_id:
                raise PersonaConfigError("Conversation session persona mismatch")
            return value
        now = utc_now()
        return {
            "schema_version": 1,
            "persona_id": self.persona_id,
            "session_id": self.session_id,
            "created_at": now,
            "updated_at": now,
            "last_turn_at": None,
            "state": self.runtime.new_session(self.session_id),
            "goal_state": self.runtime.goals.runtime_snapshot(),
            "variables": {},
            "messages": [],
            "events": [],
            "memory_candidates": [],
        }

    def _save(self) -> None:
        self.session["updated_at"] = utc_now()
        self.session["goal_state"] = self.runtime.goals.runtime_snapshot()
        self.session["variables"] = self.variables.snapshot(scope="session")
        maximum = int(self.policy["event_bus"]["persisted_history_max"])
        self.session["events"] = self.session.get("events", [])[-maximum:]
        self._persist_continuity()
        self.session_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.session_path.with_suffix(self.session_path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(self.session, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporary.replace(self.session_path)

    def _publish(
        self,
        event_type: str,
        payload: Mapping[str, Any] | None = None,
        *,
        source_event_id: str | None = None,
    ) -> RuntimeEvent:
        event = RuntimeEvent.create(
            event_type,
            persona_id=self.persona_id,
            session_id=self.session_id,
            payload=payload,
            source_event_id=source_event_id,
        )
        self.event_bus.publish(event)
        self.session.setdefault("events", []).append(event.to_dict())
        return event

    def _dispatch(self, event: RuntimeEvent, *, depth: int = 0) -> list[RuntimeEvent]:
        if depth > int(self.policy["event_bus"]["max_rule_recursion_depth"]):
            raise PersonaConfigError("Runtime event recursion limit exceeded")
        self.event_bus.publish(event)
        self.session.setdefault("events", []).append(event.to_dict())
        emitted = [event]
        outcome = self.rule_engine.process(event, self.variables)
        for change in outcome.variable_changes:
            emitted.append(
                self._publish("variable_changed", change, source_event_id=event.event_id)
            )
        for index, action in enumerate(outcome.state_actions):
            state_event = {
                "event_id": f"{event.event_id}-state-{index}",
                "strength": action.get("strength", "ordinary"),
                "interpretation": action.get("interpretation", ""),
                "deltas": action.get("deltas", {}),
                "primary_emotion": action.get("primary_emotion"),
                "occurred_at": event.occurred_at,
                "confidence": action.get("confidence", 0.7),
            }
            self.session["state"] = self.runtime.commit_event(
                self.session["state"], state_event
            )
            journal = self.session["state"].get("journal", [])
            emitted.append(
                self._publish(
                    "state_changed",
                    {
                        "rule_id": action["rule_id"],
                        "source_event": event.event_id,
                        "journal_entry": copy.deepcopy(journal[-1]) if journal else None,
                    },
                    source_event_id=event.event_id,
                )
            )
        for action in outcome.goal_actions:
            goal = self.runtime.goals.update(
                str(action["target_goal_id"]),
                progress_delta=float(action.get("progress_delta", 0.0)),
                status=action.get("status"),
                source_event=event.event_id,
            )
            emitted.append(
                self._publish(
                    "goal_changed",
                    {"rule_id": action["rule_id"], "goal": goal},
                    source_event_id=event.event_id,
                )
            )
        for action in outcome.memory_actions:
            emitted.extend(self._propose_memory(action, event))
        for action in outcome.emitted_actions:
            inherited = {
                key: copy.deepcopy(event.payload[key])
                for key in (
                    "message_ids",
                    "turn_index",
                    "mode",
                    "channel",
                    "topics",
                    "events",
                )
                if key in event.payload
            }
            child = RuntimeEvent.create(
                str(action["event_type"]),
                persona_id=self.persona_id,
                session_id=self.session_id,
                payload={
                    **inherited,
                    **copy.deepcopy(dict(action.get("payload", {}))),
                    "rule_id": action["rule_id"],
                },
                source_event_id=event.event_id,
            )
            emitted.extend(self._dispatch(child, depth=depth + 1))
        return emitted

    def _propose_memory(
        self, action: Mapping[str, Any], event: RuntimeEvent
    ) -> list[RuntimeEvent]:
        if action.get("summary_template"):
            summary = self.rule_engine.render_summary(
                str(action["summary_template"]), event
            )
        elif action.get("summary_from") == "text":
            summary = str(event.payload.get("text", ""))
            for prefix in action.get("strip_prefixes", []):
                if summary.startswith(str(prefix)):
                    summary = summary[len(str(prefix)) :].lstrip("：:，, ")
                    break
            summary = summary[: int(self.policy["memory_candidates"]["summary_max_chars"])]
        else:
            raise PersonaConfigError("Memory action requires summary_template or summary_from")
        if not summary:
            return []

        candidate_id = f"memcand-{uuid4().hex}"
        memory_id = f"RT-{self.persona_id.upper()}-{uuid4().hex.upper()}"
        requires_approval = bool(action.get("requires_user_approval", False))
        blocked_reason = None
        if SENSITIVE_TEXT.search(summary):
            blocked_reason = "sensitive_text_requires_no_persistence"
        memory = {
            "memory_id": memory_id,
            "persona_id": self.persona_id,
            "summary": summary,
            "source": event.event_id,
            "source_message_ids": list(event.payload.get("message_ids", [])),
            "event_type": str(action.get("memory_kind", event.event_type)),
            "known_by": [self.persona_id],
            "weights": copy.deepcopy(
                action.get(
                    "weights",
                    {
                        "importance": 0.55,
                        "emotional_intensity": 0.45,
                        "identity_relevance": 0.4,
                        "relationship_relevance": 0.55,
                        "rehearsal": 0.1,
                    },
                )
            ),
            "confidence": float(action.get("confidence", 0.7)),
            "vividness": float(action.get("vividness", 0.55)),
            "landmark": False,
            "requires_user_approval": requires_approval,
            "provenance": {
                "source": "conversation_rule",
                "rule_id": action["rule_id"],
                "source_event_id": event.event_id,
            },
        }
        candidate = {
            "candidate_id": candidate_id,
            "status": "blocked" if blocked_reason else "pending",
            "blocked_reason": blocked_reason,
            "requires_user_approval": requires_approval,
            "auto_commit": bool(action.get("auto_commit", False)),
            "created_at": utc_now(),
            "memory": memory,
        }
        self.session.setdefault("memory_candidates", []).append(candidate)
        emitted = [
            self._publish(
                "memory_candidate_created",
                {"candidate": copy.deepcopy(candidate)},
                source_event_id=event.event_id,
            )
        ]
        if candidate["status"] == "pending" and candidate["auto_commit"]:
            if candidate["requires_user_approval"]:
                raise PersonaConfigError("Memory cannot auto-commit when approval is required")
            emitted.append(self._commit_memory_candidate(candidate, user_approved=False))
        return emitted

    def _commit_memory_candidate(
        self, candidate: dict[str, Any], *, user_approved: bool
    ) -> RuntimeEvent:
        record = self.runtime.memories.add_candidate(
            candidate["memory"], user_approved=user_approved
        )
        candidate["status"] = "committed"
        candidate["decided_at"] = utc_now()
        candidate["decision"] = "approved" if user_approved else "policy_auto_commit"
        return self._publish(
            "memory_committed",
            {"candidate_id": candidate["candidate_id"], "memory": record},
            source_event_id=record["source"],
        )

    def approve_memory(self, candidate_id: str) -> dict[str, Any]:
        for candidate in self.session.get("memory_candidates", []):
            if candidate.get("candidate_id") != candidate_id:
                continue
            if candidate.get("status") != "pending":
                raise PersonaConfigError(f"Memory candidate is not pending: {candidate_id}")
            event = self._commit_memory_candidate(candidate, user_approved=True)
            self._save()
            return event.payload
        raise PersonaConfigError(f"Unknown memory candidate: {candidate_id}")

    def reject_memory(self, candidate_id: str, *, reason: str = "user_rejected") -> None:
        for candidate in self.session.get("memory_candidates", []):
            if candidate.get("candidate_id") != candidate_id:
                continue
            if candidate.get("status") != "pending":
                raise PersonaConfigError(f"Memory candidate is not pending: {candidate_id}")
            candidate["status"] = "rejected"
            candidate["decision"] = reason
            candidate["decided_at"] = utc_now()
            self._publish(
                "memory_candidate_rejected",
                {"candidate_id": candidate_id, "reason": reason},
            )
            self._save()
            return
        raise PersonaConfigError(f"Unknown memory candidate: {candidate_id}")

    def pending_memories(self) -> list[dict[str, Any]]:
        return [
            copy.deepcopy(candidate)
            for candidate in self.session.get("memory_candidates", [])
            if candidate.get("status") == "pending"
        ]

    def _apply_elapsed_decay(self, *, now: datetime | None = None) -> RuntimeEvent | None:
        last_turn = self._continuity_last_turn_at or self.session.get("last_turn_at")
        if not last_turn:
            return None
        current = now or datetime.now(timezone.utc)
        previous = datetime.fromisoformat(str(last_turn))
        hours = max(0.0, (current - previous).total_seconds() / 3600.0)
        minimum = float(self.policy["state_decay"]["minimum_elapsed_hours"])
        if hours < minimum:
            return None
        maximum = float(self.policy["state_decay"]["maximum_elapsed_hours"])
        hours = min(maximum, hours)
        half_life = float(self.policy["state_decay"]["default_half_life_hours"])
        rate = 1.0 - math.pow(0.5, hours / half_life)
        self.session["state"] = self.runtime.states.decay(self.session["state"], rate)
        return self._publish(
            "state_decayed",
            {"elapsed_hours": round(hours, 4), "rate": round(rate, 6)},
        )

    def advance_time(self, hours: float) -> dict[str, Any]:
        if hours < 0:
            raise ValueError("Cannot advance conversation time backwards")
        half_life = float(self.policy["state_decay"]["default_half_life_hours"])
        rate = 1.0 - math.pow(0.5, min(hours, 720.0) / half_life)
        self.session["state"] = self.runtime.states.decay(self.session["state"], rate)
        self._publish(
            "state_decayed",
            {"elapsed_hours": round(hours, 4), "rate": round(rate, 6), "manual": True},
        )
        self._save()
        return copy.deepcopy(self.session["state"])

    def _append_message(self, role: str, content: str, turn_index: int) -> dict[str, Any]:
        message = {
            "message_id": f"msg-{uuid4().hex}",
            "role": role,
            "content": content,
            "turn_index": turn_index,
            "created_at": utc_now(),
        }
        self.session.setdefault("messages", []).append(message)
        return message

    def _history_before(self, message_id: str) -> list[dict[str, str]]:
        history = []
        for message in self.session.get("messages", []):
            if message.get("message_id") == message_id:
                break
            if message.get("role") in {"user", "assistant"}:
                history.append(
                    {"role": str(message["role"]), "content": str(message["content"])}
                )
        limit = int(self.policy["conversation"]["model_history_messages_max"])
        return history[-limit:]

    def run_turn(
        self,
        user_message: str,
        *,
        mode: str = "daily_chat",
        channel: str = "text",
        participants: tuple[str, ...] = ("user",),
        topics: tuple[str, ...] = (),
        events: tuple[str, ...] = (),
        blockers: tuple[str, ...] = (),
        adapter: ConversationAdapter | None = None,
    ) -> ConversationTurn:
        if not user_message.strip():
            raise ValueError("user_message cannot be empty")
        initial_event_ids = {
            str(event.get("event_id"))
            for event in self.session.get("events", [])
            if event.get("event_id")
        }
        self._apply_elapsed_decay()
        turn_index = 1 + sum(
            1 for message in self.session.get("messages", []) if message.get("role") == "user"
        )
        user_record = self._append_message("user", user_message, turn_index)
        input_event = RuntimeEvent.create(
            "user_message_received",
            persona_id=self.persona_id,
            session_id=self.session_id,
            payload={
                "text": user_message,
                "mode": mode,
                "channel": channel,
                "participants": list(participants),
                "topics": list(topics),
                "events": list(events),
                "blockers": list(blockers),
                "message_ids": [user_record["message_id"]],
                "turn_index": turn_index,
            },
        )
        self._dispatch(input_event)
        if self.analyzer is not None and self.rule_engine.semantic_event_catalog:
            existing_types = {
                str(item.get("event_type"))
                for item in self.session.get("events", [])
                if item.get("event_id") not in initial_event_ids
            }
            try:
                proposals = self.analyzer.analyze(
                    persona_id=self.persona_id,
                    user_message=user_message,
                    mode=mode,
                    topics=topics,
                    history=self._history_before(user_record["message_id"]),
                    event_catalog=self.rule_engine.semantic_event_catalog,
                )
            except Exception as exc:
                self._publish(
                    "semantic_analysis_failed",
                    {"turn_index": turn_index, "error_type": type(exc).__name__},
                    source_event_id=input_event.event_id,
                )
            else:
                accepted = []
                for proposal in proposals:
                    if proposal.event_type in existing_types:
                        continue
                    semantic_event = RuntimeEvent.create(
                        proposal.event_type,
                        persona_id=self.persona_id,
                        session_id=self.session_id,
                        payload={
                            "confidence": proposal.confidence,
                            "evidence_excerpt": proposal.evidence_excerpt,
                            "source": proposal.source,
                            "message_ids": [user_record["message_id"]],
                            "turn_index": turn_index,
                            "mode": mode,
                            "channel": channel,
                            "topics": list(topics),
                            "events": list(events),
                        },
                        source_event_id=input_event.event_id,
                    )
                    self._dispatch(semantic_event)
                    accepted.append(proposal.event_type)
                self._publish(
                    "semantic_analysis_completed",
                    {"turn_index": turn_index, "accepted_events": accepted},
                    source_event_id=input_event.event_id,
                )
        prepared = self.runtime.prepare_turn(
            user_message,
            state=self.session["state"],
            mode=mode,
            channel=channel,
            participants=participants,
            topics=topics,
            events=events,
            blockers=blockers,
            runtime_variables=self.variables.snapshot(),
        )
        self._publish(
            "turn_prepared",
            {
                "turn_index": turn_index,
                "active_goal": (
                    prepared.active_goal.get("goal_id") if prepared.active_goal else None
                ),
                "context_tokens": prepared.bundle.estimated_tokens,
            },
            source_event_id=input_event.event_id,
        )
        self._save()

        response = None
        try:
            if adapter is not None:
                response = adapter.respond(
                    system_prompt=prepared.bundle.render(),
                    user_prompt=user_message,
                    history=self._history_before(user_record["message_id"]),
                )
                assistant_record = self._append_message("assistant", response, turn_index)
                assistant_event = RuntimeEvent.create(
                    "assistant_message_generated",
                    persona_id=self.persona_id,
                    session_id=self.session_id,
                    payload={
                        "text": response,
                        "mode": mode,
                        "channel": channel,
                        "topics": list(topics),
                        "events": list(events),
                        "message_ids": [assistant_record["message_id"]],
                        "turn_index": turn_index,
                    },
                    source_event_id=input_event.event_id,
                )
                self._dispatch(assistant_event)
        except Exception as exc:
            self._publish(
                "turn_failed",
                {"turn_index": turn_index, "error_type": type(exc).__name__},
                source_event_id=input_event.event_id,
            )
            self._save()
            raise

        self._publish(
            "turn_completed",
            {"turn_index": turn_index, "response_generated": response is not None},
            source_event_id=input_event.event_id,
        )
        self.session["last_turn_at"] = utc_now()
        self._continuity_last_turn_at = self.session["last_turn_at"]
        self._save()
        new_events = [
            event
            for event in self.session.get("events", [])
            if event.get("event_id") not in initial_event_ids
        ]
        return ConversationTurn(
            turn_index=turn_index,
            response=response,
            prepared=prepared,
            events=copy.deepcopy(new_events),
            pending_memories=self.pending_memories(),
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "persona_id": self.persona_id,
            "session_id": self.session_id,
            "state": copy.deepcopy(self.session["state"]),
            "goals": self.runtime.goals.runtime_snapshot(),
            "variables": self.variables.snapshot(),
            "frontend_variables": self.variables.snapshot(frontend_only=True),
            "message_count": len(self.session.get("messages", [])),
            "pending_memories": self.pending_memories(),
        }
