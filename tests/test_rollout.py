from __future__ import annotations

import unittest

from persona_runtime.rollout import RuntimeRolloutRunner
from persona_runtime.runtime import PersonaRuntime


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
        return f"ack:{user_prompt}"


class RolloutTests(unittest.TestCase):
    def test_declared_twenty_turn_rollouts_pass(self) -> None:
        for persona_id in ("gu_linling", "ye_jinyun"):
            with self.subTest(persona_id=persona_id):
                report = RuntimeRolloutRunner(PersonaRuntime(persona_id)).run()
                self.assertEqual(report["turn_count"], 20)
                self.assertEqual(report["failure_count"], 0)

    def test_model_history_is_carried_and_windowed(self) -> None:
        adapter = RecordingAdapter()
        scenario = {
            "rollout_id": "GL-ROLLOUT-TEST-HISTORY",
            "repeat": 3,
            "history_window_messages": 2,
            "steps": [
                {
                    "step_id": "GL-ROLL-TEST-HISTORY-01",
                    "prompt": "继续当前话题。",
                    "mode": "daily_chat",
                    "channel": "text",
                    "expect": {},
                }
            ],
        }
        report = RuntimeRolloutRunner(PersonaRuntime("gu_linling")).run(
            [scenario], adapter=adapter
        )
        self.assertEqual(report["turn_count"], 3)
        self.assertEqual(adapter.history_lengths, [0, 2, 2])


if __name__ == "__main__":
    unittest.main()
