from __future__ import annotations

import unittest

from persona_runtime.epistemics import EpistemicLedger
from persona_runtime.goals import GoalManager
from persona_runtime.io import PersonaConfigError
from persona_runtime.state import StateManager


class StateTests(unittest.TestCase):
    def test_ordinary_event_is_bounded_and_does_not_change_consent(self) -> None:
        manager = StateManager()
        state = manager.initialize("gu_linling", "test")
        old_stress = state["current_state"]["stress"]["value"]
        next_state = manager.apply_event(
            state,
            {
                "event_id": "TEST-EVENT-1",
                "strength": "ordinary",
                "interpretation": "突发公开发言带来压力",
                "deltas": {"stress": 50},
            },
        )
        self.assertEqual(next_state["current_state"]["stress"]["value"], old_stress + 8)
        self.assertFalse(next_state["consent"]["explicitly_given"])
        self.assertEqual(state["current_state"]["stress"]["value"], old_stress)

    def test_landmark_requires_review(self) -> None:
        manager = StateManager()
        state = manager.initialize("ye_jinyun")
        with self.assertRaises(PersonaConfigError):
            manager.apply_event(
                state,
                {
                    "event_id": "TEST-LANDMARK",
                    "strength": "landmark",
                    "deltas": {"stress": 5},
                },
            )


class GoalTests(unittest.TestCase):
    def test_technical_context_selects_technical_goal(self) -> None:
        goals = GoalManager("gu_linling")
        selected = goals.select(
            {
                "modes": ["technical_collaboration"],
                "intents": ["technical_collaboration"],
                "events": ["project_problem"],
                "facts": [],
                "blockers": [],
            }
        )
        self.assertIsNotNone(selected)
        self.assertEqual(selected["goal_id"], "GL-GOAL-001")

    def test_dormant_reveal_goal_can_activate_only_with_prerequisites(self) -> None:
        goals = GoalManager("gu_linling")
        activated = goals.activate(
            {
                "events": ["identity_reveal_evidence"],
                "modes": ["story_scene"],
                "facts": ["credible_identity_evidence", "explicit_scene_selection"],
                "blockers": [],
            }
        )
        self.assertIn("GL-GOAL-005", activated)

    def test_continuous_goal_cannot_auto_complete(self) -> None:
        goals = GoalManager("gu_linling")
        with self.assertRaises(PersonaConfigError):
            goals.update(
                "GL-GOAL-004",
                status="completed",
                source_event="TEST-EVENT",
            )


class EpistemicTests(unittest.TestCase):
    def test_confirmed_and_unresolved_facts_are_separate(self) -> None:
        ledger = EpistemicLedger()
        self.assertTrue(ledger.can_assert("gu_linling", "TRI-PROP-001"))
        self.assertFalse(ledger.can_assert("gu_linling", "TRI-PROP-005"))
        ids = {item["proposition_id"] for item in ledger.facts_for("gu_linling")}
        self.assertNotIn("TRI-PROP-005", ids)

    def test_private_relationship_cannot_be_disclosed_to_third_party(self) -> None:
        ledger = EpistemicLedger()
        with self.assertRaises(PersonaConfigError):
            ledger.disclose(
                "TRI-PROP-003",
                from_persona="gu_linling",
                to_persona="third_parties",
                source_event="TEST-DISCLOSURE",
            )


if __name__ == "__main__":
    unittest.main()
