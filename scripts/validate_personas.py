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
EXPECTED_PERSONA_VERSION = "0.6.0-draft"
DEFINITION_ID_KEYS = {
    "candidate_id",
    "chain_id",
    "event_id",
    "item_id",
    "landmark_id",
    "memory_id",
    "node_id",
    "period_id",
    "scene_id",
    "stage_id",
    "thread_id",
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
                "state_memory.yaml",
                "expression_behavior.yaml",
                "scenes.yaml",
            }
            if not required_loads <= load_order:
                self.fail(f"Incomplete runtime load order for {persona_id}")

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
        duplicates = [value for value, count in collections.Counter(test_ids).items() if count > 1]
        if duplicates:
            self.fail(f"Duplicate test IDs: {duplicates}")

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

        if self.errors:
            print(f"FAIL: {len(self.errors)} validation error(s)")
            for error in self.errors:
                print(f"- {error}")
            return 1

        print(f"PASS: {len(self.yaml_files)} YAML files parsed")
        print("PASS: references, manifests, weights, IDs, appearance, tests, and audits")
        return 0


if __name__ == "__main__":
    sys.exit(Validator().run())
