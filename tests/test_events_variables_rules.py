from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from persona_runtime.events import EventBus, RuntimeEvent
from persona_runtime.io import PersonaConfigError
from persona_runtime.rules import RuleEngine
from persona_runtime.variables import VariableStore


class EventAndVariableTests(unittest.TestCase):
    def test_event_bus_notifies_specific_and_wildcard_subscribers(self) -> None:
        bus = EventBus(max_history=2)
        received: list[str] = []
        bus.subscribe("state_changed", lambda event: received.append(event.event_type))
        bus.subscribe("*", lambda event: received.append(f"all:{event.event_type}"))
        event = RuntimeEvent.create(
            "state_changed", persona_id="gu_linling", session_id="test"
        )
        bus.publish(event)
        self.assertEqual(received, ["state_changed", "all:state_changed"])
        self.assertEqual(bus.history()[0]["event_id"], event.event_id)

    def test_typed_variables_are_bounded_and_persisted(self) -> None:
        definitions = [
            {
                "name": "mood_pressure",
                "scope": "persona",
                "type": "number",
                "default": 10,
                "min": 0,
                "max": 100,
            },
            {
                "name": "turn_count",
                "scope": "session",
                "type": "integer",
                "default": 0,
                "min": 0,
                "max": 100,
            },
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = VariableStore("gu_linling", definitions, data_root=root)
            store.increment("mood_pressure", 500)
            store.increment("turn_count")
            self.assertEqual(store.get("mood_pressure"), 100.0)
            self.assertEqual(store.get("turn_count"), 1)
            reopened = VariableStore("gu_linling", definitions, data_root=root)
            self.assertEqual(reopened.get("mood_pressure"), 100.0)
            self.assertEqual(reopened.get("turn_count"), 0)

    def test_consent_cannot_be_declared_as_runtime_variable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(PersonaConfigError):
                VariableStore(
                    "gu_linling",
                    [
                        {
                            "name": "consent_score",
                            "scope": "session",
                            "type": "number",
                            "default": 0,
                        }
                    ],
                    data_root=Path(directory),
                )

    def test_rule_engine_only_returns_declared_actions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            engine = RuleEngine("gu_linling")
            variables = VariableStore(
                "gu_linling", engine.variables, data_root=Path(directory)
            )
            event = RuntimeEvent.create(
                "user_message_received",
                persona_id="gu_linling",
                session_id="test",
                payload={
                    "text": "帮我检查这个程序",
                    "mode": "technical_collaboration",
                    "channel": "text",
                    "topics": ["programming"],
                    "events": [],
                },
            )
            outcome = engine.process(event, variables)
            self.assertIn("GL-RULE-TURN-TRACKING", outcome.matched_rules)
            self.assertIn("GL-RULE-TECHNICAL-ENGAGEMENT", outcome.matched_rules)
            self.assertEqual(variables.get("turn_count"), 1)
            self.assertTrue(outcome.state_actions)
            self.assertTrue(outcome.goal_actions)


if __name__ == "__main__":
    unittest.main()
