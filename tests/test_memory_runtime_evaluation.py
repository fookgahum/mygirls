from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from persona_runtime.evaluation import EvaluationRunner, load_cases
from persona_runtime.io import PersonaConfigError
from persona_runtime.memory import MemoryStore
from persona_runtime.runtime import PersonaRuntime


class MemoryTests(unittest.TestCase):
    def test_authored_retrieval_obeys_budget(self) -> None:
        store = MemoryStore()
        records = store.retrieve(
            "gu_linling",
            query="高中 文字 表达",
            current_age=19,
        )
        self.assertLessEqual(len(records), 6)
        self.assertTrue(records)
        self.assertTrue(all("retrieval_score" in item for item in records))

    def test_sensitive_runtime_memory_is_rejected(self) -> None:
        store = MemoryStore()
        with self.assertRaises(PersonaConfigError):
            store.add_candidate(
                {
                    "memory_id": "TEST-MEM-SENSITIVE",
                    "persona_id": "gu_linling",
                    "summary": "敏感内容",
                    "source": "test",
                    "sensitivity_categories": ["credentials"],
                }
            )

    def test_runtime_memory_can_be_superseded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.json"
            store = MemoryStore(path)
            store.add_candidate(
                {
                    "memory_id": "TEST-MEM-OLD",
                    "persona_id": "gu_linling",
                    "summary": "旧理解",
                    "source": "TEST-EVENT-1",
                }
            )
            replacement = store.revise(
                "TEST-MEM-OLD",
                {"memory_id": "TEST-MEM-NEW", "summary": "修订后的理解"},
                source_event="TEST-EVENT-2",
            )
            self.assertEqual(replacement["supersedes"], "TEST-MEM-OLD")
            self.assertEqual(store.runtime_records[0]["status"], "superseded")

    def test_failed_revision_keeps_old_memory_active(self) -> None:
        store = MemoryStore()
        for memory_id in ("TEST-MEM-A", "TEST-MEM-B"):
            store.add_candidate(
                {
                    "memory_id": memory_id,
                    "persona_id": "gu_linling",
                    "summary": memory_id,
                    "source": "TEST-EVENT",
                }
            )
        with self.assertRaises(PersonaConfigError):
            store.revise(
                "TEST-MEM-A",
                {"memory_id": "TEST-MEM-B", "summary": "duplicate"},
                source_event="TEST-REVISION",
            )
        old = next(item for item in store.runtime_records if item["memory_id"] == "TEST-MEM-A")
        self.assertEqual(old["status"], "active")


class RuntimeAndEvaluationTests(unittest.TestCase):
    def test_prepare_turn_combines_all_runtime_layers(self) -> None:
        runtime = PersonaRuntime("ye_jinyun")
        turn = runtime.prepare_turn(
            "我们一起讨论志愿和最近的复习安排",
            mode="daily_chat",
            channel="text",
            topics=("admissions", "study"),
        )
        selected = {section.unit_id for section in turn.bundle.sections}
        self.assertIn("DYNAMIC-RUNTIME_STATE", selected)
        self.assertIn("DYNAMIC-ACTIVE_GOAL", selected)
        self.assertIn("DYNAMIC-RETRIEVED_MEMORIES", selected)
        self.assertIn("DYNAMIC-EPISTEMIC_FACTS", selected)

    def test_all_existing_cases_compile_without_overflow(self) -> None:
        counts = {}
        for persona_id in ("gu_linling", "ye_jinyun"):
            runtime = PersonaRuntime(persona_id)
            report = EvaluationRunner(runtime).compile_only(load_cases(persona_id))
            counts[persona_id] = report["case_count"]
            self.assertEqual(report["overflow_count"], 0)
        self.assertEqual(counts, {"gu_linling": 34, "ye_jinyun": 41})


if __name__ == "__main__":
    unittest.main()
