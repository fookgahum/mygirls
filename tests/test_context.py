from __future__ import annotations

import unittest

from persona_runtime.context import ContextCompiler, ContextOverflowError, RuntimeRequest
from persona_runtime.runtime import PersonaRuntime


class ContextCompilerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.compiler = ContextCompiler()

    def test_routes_technical_text_context(self) -> None:
        runtime = PersonaRuntime("gu_linling")
        turn = runtime.prepare_turn(
            "手机上帮我检查这段代码",
            mode="technical_collaboration",
            channel="text",
            topics=("programming",),
        )
        selected = {section.unit_id for section in turn.bundle.sections}
        self.assertIn("GL-CTX-TECHNICAL", selected)
        self.assertIn("GL-CTX-TEXT-VOICE", selected)
        self.assertNotIn("GL-CTX-FACE-VOICE", selected)
        self.assertLessEqual(turn.bundle.estimated_tokens, turn.bundle.budget_tokens)

    def test_scene_selector_keeps_only_matching_mode(self) -> None:
        bundle = self.compiler.compile(
            RuntimeRequest(
                persona_id="gu_linling",
                mode="conflict_and_repair",
                channel="text",
                participants=("user",),
            )
        )
        scene = next(section for section in bundle.sections if section.unit_id == "GL-CTX-SCENE")
        self.assertIn("conflict_and_repair", scene.text)
        self.assertNotIn("GL-SCENE-TECH", scene.text)

    def test_pinned_context_never_silently_overflows(self) -> None:
        with self.assertRaises(ContextOverflowError):
            self.compiler.compile(
                RuntimeRequest(
                    persona_id="gu_linling",
                    persona_budget_tokens=1000,
                )
            )

    def test_optional_appearance_is_routed(self) -> None:
        bundle = self.compiler.compile(
            RuntimeRequest(
                persona_id="ye_jinyun",
                mode="story_scene",
                channel="face_to_face",
                topics=("appearance",),
            )
        )
        selected = {section.unit_id for section in bundle.sections}
        self.assertIn("YJ-CTX-APPEARANCE", selected)

    def test_user_alias_and_policy_budget_are_normalized(self) -> None:
        bundle = self.compiler.compile(
            RuntimeRequest(
                persona_id="gu_linling",
                participants=("{{user}}",),
                persona_budget_tokens=999999,
            )
        )
        selected = {section.unit_id for section in bundle.sections}
        self.assertIn("GL-CTX-RELATIONSHIP", selected)
        self.assertEqual(bundle.budget_tokens, 12000)


if __name__ == "__main__":
    unittest.main()
