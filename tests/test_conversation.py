from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from persona_runtime.analyzers import StructuredSemanticAnalyzer
from persona_runtime.conversation import ConversationEngine
from persona_runtime.events import EventBus


class RecordingAdapter:
    def __init__(self) -> None:
        self.history_lengths: list[int] = []

    def respond(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        history: list[dict[str, str]] | None = None,
    ) -> str:
        self.history_lengths.append(len(history or []))
        return "我听见了，我们把这件事说清楚。"


class JSONAdapter:
    def __init__(self, response: str) -> None:
        self.response = response

    def respond(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        history: list[dict[str, str]] | None = None,
    ) -> str:
        return self.response


class ConversationEngineTests(unittest.TestCase):
    def test_conflict_repair_updates_state_goal_memory_and_persists(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            engine = ConversationEngine("gu_linling", "repair", data_root=root)
            before_goal = next(
                goal
                for goal in engine.runtime.goals.goals
                if goal["goal_id"] == "GL-GOAL-003"
            )["progress"]
            engine.run_turn("你怎么总是不想理我？", mode="relationship_dialogue")
            conflict_state = engine.snapshot()["state"]
            self.assertGreater(
                conflict_state["current_state"]["conflict_delta"]["value"], 0
            )
            self.assertEqual(
                conflict_state["current_state"]["primary_emotion"]["label"],
                "hurt_defensive",
            )
            self.assertFalse(conflict_state["consent"]["derived_from_scores"])

            engine.run_turn("对不起，我误解了，我们重新说清。", mode="conflict_and_repair")
            repaired = engine.snapshot()
            self.assertLess(
                repaired["state"]["current_state"]["conflict_delta"]["value"],
                conflict_state["current_state"]["conflict_delta"]["value"],
            )
            self.assertEqual(
                repaired["state"]["current_state"]["primary_emotion"]["label"],
                "cautious_relief",
            )
            goal = next(
                item
                for item in repaired["goals"]["goals"]
                if item["goal_id"] == "GL-GOAL-003"
            )
            self.assertAlmostEqual(goal["progress"], before_goal + 0.02)
            self.assertEqual(len(engine.runtime.memories.runtime_records), 1)

            reopened = ConversationEngine("gu_linling", "repair", data_root=root)
            self.assertEqual(reopened.variables.get("turn_count"), 2)
            reopened_goal = next(
                item
                for item in reopened.runtime.goals.goals
                if item["goal_id"] == "GL-GOAL-003"
            )
            self.assertAlmostEqual(reopened_goal["progress"], before_goal + 0.02)
            self.assertEqual(len(reopened.runtime.memories.runtime_records), 1)

            another_session = ConversationEngine(
                "gu_linling", "another-session", data_root=root
            )
            inherited_goal = next(
                item
                for item in another_session.runtime.goals.goals
                if item["goal_id"] == "GL-GOAL-003"
            )
            self.assertAlmostEqual(inherited_goal["progress"], before_goal + 0.02)
            self.assertEqual(
                another_session.snapshot()["state"]["current_state"]["primary_emotion"]["label"],
                "cautious_relief",
            )
            self.assertFalse(
                another_session.snapshot()["state"]["consent"]["explicitly_given"]
            )

    def test_explicit_memory_waits_for_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            engine = ConversationEngine(
                "ye_jinyun", "memory", data_root=Path(directory)
            )
            turn = engine.run_turn("请记住我喜欢无糖咖啡。")
            self.assertEqual(len(turn.pending_memories), 1)
            self.assertEqual(len(engine.runtime.memories.runtime_records), 0)
            candidate_id = turn.pending_memories[0]["candidate_id"]
            engine.approve_memory(candidate_id)
            self.assertEqual(len(engine.runtime.memories.runtime_records), 1)
            self.assertIn(
                "无糖咖啡", engine.runtime.memories.runtime_records[0]["summary"]
            )
            self.assertEqual(engine.pending_memories(), [])
            recalled = engine.run_turn("我喜欢喝什么咖啡？")
            self.assertTrue(
                any(
                    "无糖咖啡" in str(memory.get("summary", ""))
                    for memory in recalled.prepared.retrieved_memories
                )
            )

    def test_sensitive_memory_is_blocked_even_when_requested(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            engine = ConversationEngine(
                "gu_linling", "sensitive", data_root=Path(directory)
            )
            turn = engine.run_turn("请记住我的银行卡密码是123456。")
            self.assertEqual(turn.pending_memories, [])
            candidate = engine.session["memory_candidates"][0]
            self.assertEqual(candidate["status"], "blocked")
            self.assertEqual(len(engine.runtime.memories.runtime_records), 0)

    def test_frontend_events_and_model_history_are_available(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            received: list[str] = []
            bus = EventBus()
            bus.subscribe("*", lambda event: received.append(event.event_type))
            adapter = RecordingAdapter()
            engine = ConversationEngine(
                "ye_jinyun", "frontend", data_root=Path(directory), event_bus=bus
            )
            engine.run_turn("第一轮。", adapter=adapter)
            engine.run_turn("第二轮。", adapter=adapter)
            self.assertEqual(adapter.history_lengths, [0, 2])
            self.assertIn("user_message_received", received)
            self.assertIn("turn_prepared", received)
            self.assertIn("assistant_message_generated", received)
            self.assertIn("turn_completed", received)
            self.assertEqual(engine.snapshot()["message_count"], 4)
            selected = {
                section.unit_id
                for section in engine.run_turn("第三轮。", adapter=adapter).prepared.bundle.sections
            }
            self.assertIn("DYNAMIC-RUNTIME_VARIABLES", selected)

    def test_turn_events_survive_persisted_history_trimming(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            engine = ConversationEngine(
                "gu_linling", "event-window", data_root=Path(directory)
            )
            maximum = int(engine.policy["event_bus"]["persisted_history_max"])
            engine.session["events"] = [
                {
                    "event_id": f"old-{index}",
                    "event_type": "old_event",
                    "persona_id": "gu_linling",
                    "session_id": "event-window",
                    "payload": {},
                    "occurred_at": "2026-01-01T00:00:00+00:00",
                    "source_event_id": None,
                }
                for index in range(maximum)
            ]
            turn = engine.run_turn("继续今天的话题。")
            event_types = {event["event_type"] for event in turn.events}
            self.assertIn("user_message_received", event_types)
            self.assertIn("turn_completed", event_types)
            self.assertLessEqual(len(engine.session["events"]), maximum)

    def test_time_advancement_decays_transient_emotion(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            engine = ConversationEngine(
                "ye_jinyun", "decay", data_root=Path(directory)
            )
            engine.run_turn("我替你决定，你听我的。")
            before = engine.snapshot()["state"]["current_state"]["primary_emotion"]
            engine.advance_time(24)
            after = engine.snapshot()["state"]["current_state"]["primary_emotion"]
            self.assertLess(after["intensity"], before["intensity"])
            self.assertFalse(engine.snapshot()["state"]["consent"]["derived_from_scores"])
            engine.advance_time(100)
            settled = engine.snapshot()["state"]["current_state"]["primary_emotion"]
            self.assertEqual(settled["label"], "focused_neutral")

    def test_semantic_analyzer_can_trigger_only_declared_event(self) -> None:
        response = (
            '{"events":[{"event_type":"autonomy_boundary_violation",'
            '"confidence":0.94,"evidence_excerpt":"已经替你报名"}]}'
        )
        analyzer = StructuredSemanticAnalyzer(JSONAdapter(response))
        with tempfile.TemporaryDirectory() as directory:
            engine = ConversationEngine(
                "ye_jinyun",
                "semantic",
                data_root=Path(directory),
                analyzer=analyzer,
            )
            turn = engine.run_turn("关于志愿，我已经替你报名了，省得你纠结。")
            emotion = engine.snapshot()["state"]["current_state"]["primary_emotion"]
            self.assertEqual(emotion["label"], "defensive_anger")
            accepted = [
                event
                for event in turn.events
                if event["event_type"] == "semantic_analysis_completed"
            ][0]
            self.assertEqual(
                accepted["payload"]["accepted_events"],
                ["autonomy_boundary_violation"],
            )

    def test_semantic_analyzer_cannot_invent_consent_or_state_delta(self) -> None:
        response = (
            '{"events":[{"event_type":"consent_granted","confidence":1.0,'
            '"evidence_excerpt":"invented","deltas":{"stress":-100}}]}'
        )
        analyzer = StructuredSemanticAnalyzer(JSONAdapter(response))
        with tempfile.TemporaryDirectory() as directory:
            engine = ConversationEngine(
                "gu_linling",
                "semantic-guard",
                data_root=Path(directory),
                analyzer=analyzer,
            )
            before = engine.snapshot()["state"]["current_state"]["stress"]["value"]
            turn = engine.run_turn("普通的一句话。")
            after = engine.snapshot()["state"]["current_state"]["stress"]["value"]
            self.assertEqual(after, before)
            self.assertFalse(engine.snapshot()["state"]["consent"]["explicitly_given"])
            accepted = [
                event
                for event in turn.events
                if event["event_type"] == "semantic_analysis_completed"
            ][0]
            self.assertEqual(accepted["payload"]["accepted_events"], [])


if __name__ == "__main__":
    unittest.main()
