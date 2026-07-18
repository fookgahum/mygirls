from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .io import PERSONAS_ROOT, PersonaConfigError, load_yaml


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class StateManager:
    def __init__(self, personas_root: Path = PERSONAS_ROOT) -> None:
        self.personas_root = personas_root.resolve()

    def initialize(self, persona_id: str, session_id: str | None = None) -> dict[str, Any]:
        base = self.personas_root / persona_id
        state_config = load_yaml(base / "state_memory.yaml")
        midterm = load_yaml(base / "midterm_psychology.yaml")
        return {
            "schema_version": 1,
            "persona_id": persona_id,
            "session_id": session_id,
            "initialized_at": _utc_now(),
            "current_state": copy.deepcopy(state_config["current_state_defaults"]),
            "mid_term_state": copy.deepcopy(midterm["mid_term_state"]),
            "consent": {
                "explicitly_given": False,
                "withdrawn": False,
                "scope": None,
                "expires_at_scene_end": True,
                "derived_from_scores": False,
            },
            "journal": [],
        }

    def _rules(self, persona_id: str) -> dict[str, Any]:
        config = load_yaml(self.personas_root / persona_id / "state_memory.yaml")
        return config["state_update_rules"]

    def apply_event(
        self,
        state: dict[str, Any],
        event: Mapping[str, Any],
        *,
        reviewed_landmark: bool = False,
    ) -> dict[str, Any]:
        persona_id = str(state.get("persona_id", ""))
        if not persona_id:
            raise PersonaConfigError("Runtime state has no persona_id")
        rules = self._rules(persona_id)
        strength = str(event.get("strength", "ordinary"))
        if strength == "landmark" and rules.get("landmark_event_requires_review", True):
            if not reviewed_landmark:
                raise PersonaConfigError("Landmark state update requires explicit review")

        if strength == "ordinary":
            max_delta = float(rules["ordinary_event_max_absolute_delta"])
        else:
            max_delta = float(rules["strong_event_max_absolute_delta"])

        result = copy.deepcopy(state)
        changes: dict[str, Any] = {}
        current = result["current_state"]
        for axis, requested_delta in dict(event.get("deltas", {})).items():
            node = current.get(axis)
            if not isinstance(node, dict) or not isinstance(node.get("value"), (int, float)):
                raise PersonaConfigError(f"State axis is not numeric or does not exist: {axis}")
            requested = float(requested_delta)
            applied = max(-max_delta, min(max_delta, requested))
            lower, upper = node.get("bounds", [0, 100])
            old_value = float(node["value"])
            new_value = max(float(lower), min(float(upper), old_value + applied))
            node["value"] = int(new_value) if new_value.is_integer() else new_value
            changes[axis] = {
                "old_value": old_value,
                "requested_delta": requested,
                "applied_delta": applied,
                "new_value": node["value"],
            }

        emotion = event.get("primary_emotion")
        if emotion is not None:
            if not isinstance(emotion, Mapping) or not emotion.get("label"):
                raise PersonaConfigError("primary_emotion requires a label")
            old_emotion = copy.deepcopy(current.get("primary_emotion", {}))
            requested_intensity = float(emotion.get("intensity", 20))
            new_emotion = {
                "label": str(emotion["label"]),
                "intensity": max(0.0, min(100.0, requested_intensity)),
                "target": str(emotion.get("target", "current_event")),
                "cause_event_ref": str(event.get("event_id", "runtime-event")),
                "runtime_must_replace_when_scene_provides_evidence": True,
            }
            if float(new_emotion["intensity"]).is_integer():
                new_emotion["intensity"] = int(new_emotion["intensity"])
            current["primary_emotion"] = new_emotion
            changes["primary_emotion"] = {
                "old_value": old_emotion,
                "new_value": copy.deepcopy(new_emotion),
            }

        event_id = str(event.get("event_id", "runtime-event"))
        metadata = current.setdefault("state_metadata", {})
        refs = metadata.setdefault("source_event_refs", [])
        if event_id not in refs:
            refs.append(event_id)
        metadata["updated_at"] = str(event.get("occurred_at") or _utc_now())
        metadata["confidence"] = float(event.get("confidence", 0.7))

        result["journal"].append(
            {
                "event_id": event_id,
                "strength": strength,
                "interpretation": str(event.get("interpretation", "")),
                "changes": changes,
                "recorded_at": _utc_now(),
            }
        )
        # Consent is deliberately copied but never derived or changed here.
        return result

    def decay(self, state: dict[str, Any], rate: float = 0.25) -> dict[str, Any]:
        if not 0.0 <= rate <= 1.0:
            raise ValueError("Decay rate must be between 0 and 1")
        result = copy.deepcopy(state)
        current = result.get("current_state", {})
        for node in current.values():
            if not isinstance(node, dict) or not isinstance(node.get("value"), (int, float)):
                continue
            decay = str(node.get("decay", ""))
            if decay == "toward_zero":
                baseline = 0.0
            elif decay.startswith("toward_") and isinstance(node.get("baseline"), (int, float)):
                baseline = float(node["baseline"])
            else:
                continue
            value = float(node["value"])
            next_value = value + (baseline - value) * rate
            node["value"] = round(next_value, 3)
        emotion = current.get("primary_emotion")
        if isinstance(emotion, dict) and isinstance(emotion.get("intensity"), (int, float)):
            intensity = float(emotion["intensity"])
            emotion["intensity"] = round(max(0.0, intensity * (1.0 - rate)), 3)
            if emotion["intensity"] < 10:
                persona_id = str(result.get("persona_id", ""))
                baseline_emotion = {}
                if persona_id:
                    baseline_emotion = load_yaml(
                        self.personas_root / persona_id / "state_memory.yaml"
                    ).get("current_state_defaults", {}).get("primary_emotion", {})
                emotion.update(
                    {
                        "label": baseline_emotion.get("label", "neutral_calm"),
                        "target": baseline_emotion.get("target", "none"),
                        "cause_event_ref": "decay",
                    }
                )
        return result

    @staticmethod
    def save(state: Mapping[str, Any], path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporary.replace(path)

    @staticmethod
    def load(path: Path) -> dict[str, Any]:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise PersonaConfigError(f"Runtime state must be a JSON object: {path}")
        return value
