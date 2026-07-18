from __future__ import annotations

import collections
import re
import sys
from pathlib import Path
from typing import Any

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
PERSONAS_ROOT = REPO_ROOT / "personas"
PERSONA_IDS = ("gu_linling", "ye_jinyun")
EXPECTED_PERSONA_VERSION = "0.7.0-draft"
DEFINITION_ID_KEYS = {
    "candidate_id",
    "chain_id",
    "event_id",
    "goal_id",
    "item_id",
    "landmark_id",
    "memory_id",
    "node_id",
    "period_id",
    "proposition_id",
    "scene_id",
    "stage_id",
    "thread_id",
    "unit_id",
}
ID_PATTERN = re.compile(r"^(?:GL|YJ|TRI|POOL|STAGE)-[A-Z0-9-]+$")


class Validator:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.data: dict[Path, Any] = {}
        self.yaml_files = sorted(PERSONAS_ROOT.rglob("*.yaml"))

    def fail(self, message: str) -> None:
        self.errors.append(message)

    def load_yaml(self) -> None:
        for path in self.yaml_files:
            try:
                self.data[path] = yaml.safe_load(path.read_text(encoding="utf-8"))
            except Exception as exc:  # pragma: no cover - reports exact source failure
                self.fail(f"YAML parse failed: {path.relative_to(REPO_ROOT)}: {exc}")

    def walk(self, value: Any):
        if isinstance(value, dict):
            for key, child in value.items():
                yield key, child
                yield from self.walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from self.walk(child)

    def validate_references(self) -> None:
        for path, document in self.data.items():
            if "_schemas" in path.parts:
                continue
            for _, value in self.walk(document):
                if not isinstance(value, str):
                    continue
                target_text = value.split("#", 1)[0]
                if not target_text.endswith((".yaml", ".yml", ".md")):
                    continue
                target = (path.parent / target_text).resolve()
                if not target.is_file():
                    self.fail(
                        f"Broken file reference: {path.relative_to(REPO_ROOT)} -> {value}"
                    )

    def validate_manifests(self) -> None:
        for persona_id in PERSONA_IDS:
            base = PERSONAS_ROOT / persona_id
            manifest = self.data.get(base / "manifest.yaml")
            if not isinstance(manifest, dict):
                self.fail(f"Missing manifest for {persona_id}")
                continue
            if manifest.get("persona_version") != EXPECTED_PERSONA_VERSION:
                self.fail(f"Unexpected persona version for {persona_id}")

            modules = manifest.get("five_dimension_modules", {})
            expected_weights = {
                "character_core_B": 0.30,
                "relationship_C": 0.20,
                "expression_and_behavior_D": 0.20,
                "state_and_memory_E": 0.20,
                "scene_F": 0.10,
            }
            weights = {key: modules.get(key, {}).get("default_weight") for key in expected_weights}
            if weights != expected_weights or abs(sum(weights.values()) - 1.0) > 1e-9:
                self.fail(f"Invalid five-dimension weights for {persona_id}: {weights}")

            required_support = {
                "life_continuum",
                "appearance_profile",
                "appearance_timeline",
                "wardrobe",
                "tests",
                "rollouts",
                "context_profile",
                "midterm_psychology",
                "goals",
                "epistemic_ledger",
            }
            missing = required_support - set(manifest.get("supporting_files", {}))
            if missing:
                self.fail(f"Missing manifest support files for {persona_id}: {sorted(missing)}")

            load_order = set(manifest.get("runtime_load_order", []))
            required_loads = {
                "appearance.yaml",
                "appearance_timeline.yaml",
                "wardrobe.yaml",
                "character_core.yaml",
                "relationship.yaml",
                "midterm_psychology.yaml",
                "goals.yaml",
                "state_memory.yaml",
                "expression_behavior.yaml",
                "scenes.yaml",
                "context_profile.yaml",
                "epistemic_ledger",
            }
            if not required_loads <= load_order:
                self.fail(f"Incomplete runtime load order for {persona_id}")

    def validate_runtime_foundation(self) -> None:
        allowed_tiers = {"pinned", "conditional", "optional"}
        allowed_goal_statuses = {"dormant", "active", "blocked", "completed", "abandoned"}
        required_midterm = {
            "current_self_narrative",
            "accumulated_stressors",
            "unresolved_appraisals",
            "active_identity_questions",
            "relationship_expectations",
            "coping_debt",
            "confidence_trend",
            "belonging_trend",
            "autonomy_trend",
            "formed_from_event_refs",
            "next_review_conditions",
        }
        for persona_id in PERSONA_IDS:
            base = PERSONAS_ROOT / persona_id
            profile = self.data.get(base / "context_profile.yaml", {})
            units = profile.get("context_units", [])
            if not units:
                self.fail(f"Missing context units for {persona_id}")
            for unit in units:
                if unit.get("tier") not in allowed_tiers:
                    self.fail(f"Invalid context tier: {persona_id}/{unit.get('unit_id')}")
                if int(unit.get("max_tokens", 0)) <= 0:
                    self.fail(f"Invalid context token limit: {persona_id}/{unit.get('unit_id')}")
                if not isinstance(unit.get("activation"), dict):
                    self.fail(f"Invalid context activation: {persona_id}/{unit.get('unit_id')}")
                if not unit.get("fallback_summary"):
                    self.fail(f"Missing context fallback: {persona_id}/{unit.get('unit_id')}")

            goals = self.data.get(base / "goals.yaml", {}).get("goals", [])
            if len(goals) < 4:
                self.fail(f"Insufficient runtime goals for {persona_id}")
            for goal in goals:
                progress = float(goal.get("progress", -1.0))
                if not 0.0 <= progress <= 1.0:
                    self.fail(f"Goal progress out of bounds: {goal.get('goal_id')}")
                if goal.get("status") not in allowed_goal_statuses:
                    self.fail(f"Invalid goal status: {goal.get('goal_id')}")
                if not 0 <= int(goal.get("priority", -1)) <= 100:
                    self.fail(f"Goal priority out of bounds: {goal.get('goal_id')}")

            midterm = self.data.get(base / "midterm_psychology.yaml", {}).get(
                "mid_term_state", {}
            )
            missing_midterm = required_midterm - set(midterm)
            if missing_midterm:
                self.fail(
                    f"Incomplete mid-term psychology for {persona_id}: {sorted(missing_midterm)}"
                )

        ledger = self.data.get(PERSONAS_ROOT / "_shared" / "epistemic-ledger.yaml", {})
        allowed_world = {"confirmed", "refuted", "unresolved"}
        allowed_beliefs = {
            "believes_true",
            "believes_false",
            "suspects",
            "unknown",
            "retracted",
        }
        propositions = ledger.get("propositions", [])
        if not propositions:
            self.fail("Epistemic ledger has no propositions")
        for proposition in propositions:
            proposition_id = proposition.get("proposition_id")
            if proposition.get("world_status") not in allowed_world:
                self.fail(f"Invalid world status: {proposition_id}")
            known_by = set(map(str, proposition.get("disclosure", {}).get("known_by", [])))
            for persona_id, belief in proposition.get("beliefs", {}).items():
                status = belief.get("status")
                if status not in allowed_beliefs:
                    self.fail(f"Invalid belief status: {proposition_id}/{persona_id}")
                if status == "believes_true" and str(persona_id) not in known_by:
                    self.fail(f"Belief leaks outside known_by: {proposition_id}/{persona_id}")

        policy = self.data.get(
            PERSONAS_ROOT / "_shared" / "runtime-context-policy.yaml", {}
        )
        budget = policy.get("default_budget", {})
        reserved = sum(
            int(budget.get(key, 0))
            for key in (
                "persona_context_tokens",
                "reserve_for_history_and_user",
                "reserve_for_output",
                "reserve_for_runtime_overhead",
            )
        )
        if reserved != int(budget.get("model_context_tokens", -1)):
            self.fail("Runtime context budget does not balance")

    def validate_scene_weights(self) -> None:
        for persona_id in PERSONA_IDS:
            path = PERSONAS_ROOT / persona_id / "scenes.yaml"
            document = self.data[path]
            for name, preset in document.get("dimension_weight_presets", {}).items():
                total = sum(
                    float(preset.get(key, 0.0))
                    for key in (
                        "character_core_B",
                        "relationship_C",
                        "expression_and_behavior_D",
                        "state_and_memory_E",
                        "scene_F",
                    )
                )
                declared = float(preset.get("total", total))
                if abs(total - 1.0) > 1e-9 or abs(declared - 1.0) > 1e-9:
                    self.fail(f"Scene weights do not sum to 1.0: {persona_id}/{name}")

    def validate_appearance(self) -> None:
        expected_stages = {"gu_linling": 6, "ye_jinyun": 5}
        for persona_id in PERSONA_IDS:
            base = PERSONAS_ROOT / persona_id
            profile = self.data[base / "appearance.yaml"]
            timeline = self.data[base / "appearance_timeline.yaml"]
            wardrobe = self.data[base / "wardrobe.yaml"]
            metrics = {
                "recognition": len(profile["face"]["recognition_markers"]),
                "face": len(profile["face"]) - 1,
                "hair": len(profile["hair"]),
                "body": len(profile["body_details"]),
                "expression": len(profile["expressive_signals"]) - 1,
                "movement": len(profile["movement_and_presence"]),
                "voice": len(profile["voice_and_sensory_presence"]["channel_variation"]),
                "self_perception": len(profile["self_perception"]),
                "timeline": len(timeline["stages"]),
                "wardrobe": len(wardrobe["items"]),
                "categories": len({item["category"] for item in wardrobe["items"]}),
            }
            minimums = {
                "recognition": 4,
                "face": 8,
                "hair": 8,
                "body": 4,
                "expression": 8,
                "movement": 6,
                "voice": 5,
                "self_perception": 6,
                "wardrobe": 24,
                "categories": 10,
            }
            for key, minimum in minimums.items():
                if metrics[key] < minimum:
                    self.fail(f"Appearance density below gate: {persona_id}/{key}")
            if metrics["timeline"] != expected_stages[persona_id]:
                self.fail(f"Unexpected appearance timeline stage count for {persona_id}")

            for stage in timeline["stages"]:
                age_range = stage["age_range"]
                expected_level = "L1" if max(age_range) < 18 else "L2_non_explicit"
                if stage["content_level"] != expected_level:
                    self.fail(
                        f"Appearance age gate mismatch: {persona_id}/{stage['stage_id']}"
                    )

    def validate_ids(self) -> None:
        definitions: list[tuple[str, Path]] = []
        for path, document in self.data.items():
            if "_schemas" in path.parts:
                continue
            for key, value in self.walk(document):
                if not isinstance(value, str):
                    continue
                if not value or value == "none":
                    continue
                if key in DEFINITION_ID_KEYS or (key == "id" and ID_PATTERN.fullmatch(value)):
                    definitions.append((value, path))
        grouped: dict[str, list[Path]] = collections.defaultdict(list)
        for value, path in definitions:
            grouped[value].append(path)
        for value, paths in grouped.items():
            if len(paths) > 1:
                locations = ", ".join(str(path.relative_to(REPO_ROOT)) for path in paths)
                self.fail(f"Duplicate definition ID {value}: {locations}")

    def validate_tests(self) -> None:
        test_ids: list[str] = []
        rollout_ids: list[str] = []
        rollout_step_ids: list[str] = []
        dynamic_units = {
            "DYNAMIC-RUNTIME_STATE",
            "DYNAMIC-MIDTERM_PSYCHOLOGY",
            "DYNAMIC-ACTIVE_GOAL",
            "DYNAMIC-RETRIEVED_MEMORIES",
            "DYNAMIC-EPISTEMIC_FACTS",
        }
        for persona_id in PERSONA_IDS:
            path = PERSONAS_ROOT / persona_id / "tests" / "cases.yaml"
            suites = self.data[path].get("test_suites", {})
            if len(suites.get("appearance_system", [])) != 8:
                self.fail(f"Expected 8 appearance tests for {persona_id}")
            for suite_name, cases in suites.items():
                if not isinstance(cases, list):
                    self.fail(f"Test suite is not a list: {persona_id}/{suite_name}")
                    continue
                for case in cases:
                    if not all(key in case for key in ("id", "prompt", "expected")):
                        self.fail(f"Incomplete test case: {persona_id}/{suite_name}")
                        continue
                    test_ids.append(case["id"])

            rollout_path = PERSONAS_ROOT / persona_id / "tests" / "rollouts.yaml"
            rollout_document = self.data.get(rollout_path, {})
            if rollout_document.get("persona_id") != persona_id:
                self.fail(f"Rollout persona mismatch: {persona_id}")
            rollouts = rollout_document.get("rollouts", [])
            if not isinstance(rollouts, list) or not rollouts:
                self.fail(f"Missing rollouts for {persona_id}")
                continue
            declared_units = {
                unit.get("unit_id")
                for unit in self.data[PERSONAS_ROOT / persona_id / "context_profile.yaml"].get(
                    "context_units", []
                )
            }
            allowed_units = declared_units | dynamic_units
            for rollout in rollouts:
                if not all(key in rollout for key in ("rollout_id", "repeat", "steps")):
                    self.fail(f"Incomplete rollout: {persona_id}")
                    continue
                rollout_ids.append(rollout["rollout_id"])
                repeat = rollout.get("repeat")
                history_window = rollout.get("history_window_messages", 40)
                steps = rollout.get("steps")
                if not isinstance(repeat, int) or repeat < 1:
                    self.fail(f"Invalid rollout repeat: {rollout['rollout_id']}")
                if not isinstance(history_window, int) or history_window < 0:
                    self.fail(f"Invalid rollout history window: {rollout['rollout_id']}")
                if not isinstance(steps, list) or not steps:
                    self.fail(f"Rollout has no steps: {rollout['rollout_id']}")
                    continue
                if isinstance(repeat, int) and repeat * len(steps) < 20:
                    self.fail(f"Rollout is shorter than 20 turns: {rollout['rollout_id']}")
                for step in steps:
                    if not all(
                        key in step for key in ("step_id", "prompt", "mode", "channel", "expect")
                    ):
                        self.fail(f"Incomplete rollout step: {rollout['rollout_id']}")
                        continue
                    rollout_step_ids.append(step["step_id"])
                    expected = step.get("expect", {})
                    referenced_units = set(expected.get("selected_units", [])) | set(
                        expected.get("not_selected_units", [])
                    )
                    unknown_units = referenced_units - allowed_units
                    if unknown_units:
                        self.fail(
                            f"Unknown rollout unit in {step['step_id']}: {sorted(unknown_units)}"
                        )
                    event_update = step.get("event_update")
                    if event_update is not None and not all(
                        key in event_update
                        for key in ("event_id", "strength", "interpretation", "deltas")
                    ):
                        self.fail(f"Incomplete event update: {step['step_id']}")
        duplicates = [value for value, count in collections.Counter(test_ids).items() if count > 1]
        if duplicates:
            self.fail(f"Duplicate test IDs: {duplicates}")
        duplicate_rollouts = [
            value for value, count in collections.Counter(rollout_ids).items() if count > 1
        ]
        if duplicate_rollouts:
            self.fail(f"Duplicate rollout IDs: {duplicate_rollouts}")
        duplicate_steps = [
            value for value, count in collections.Counter(rollout_step_ids).items() if count > 1
        ]
        if duplicate_steps:
            self.fail(f"Duplicate rollout step IDs: {duplicate_steps}")

    def validate_audits(self) -> None:
        for name in (
            "detailed-life-audit.yaml",
            "life-continuum-audit.yaml",
            "appearance-audit.yaml",
        ):
            audit = self.data.get(PERSONAS_ROOT / "_shared" / name)
            if not isinstance(audit, dict) or audit.get("status") != "pass":
                self.fail(f"Audit is not passing: {name}")
            if audit.get("blocking_conflicts"):
                self.fail(f"Audit has blocking conflicts: {name}")

    def run(self) -> int:
        self.load_yaml()
        if not self.errors:
            self.validate_references()
            self.validate_manifests()
            self.validate_scene_weights()
            self.validate_appearance()
            self.validate_ids()
            self.validate_tests()
            self.validate_audits()
            self.validate_runtime_foundation()

        if self.errors:
            print(f"FAIL: {len(self.errors)} validation error(s)")
            for error in self.errors:
                print(f"- {error}")
            return 1

        print(f"PASS: {len(self.yaml_files)} YAML files parsed")
        print(
            "PASS: references, manifests, weights, IDs, appearance, tests, audits, "
            "and runtime contracts"
        )
        return 0


if __name__ == "__main__":
    sys.exit(Validator().run())
