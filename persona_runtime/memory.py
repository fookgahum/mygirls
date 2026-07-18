from __future__ import annotations

import copy
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .io import PERSONAS_ROOT, PersonaConfigError, load_yaml


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _number(value: Any, default: float) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    return default


class MemoryStore:
    UNKNOWN_KNOWLEDGE = {"unknown", "not_known", "none", "unresolved"}

    def __init__(
        self,
        storage_path: Path | None = None,
        personas_root: Path = PERSONAS_ROOT,
    ) -> None:
        self.personas_root = personas_root.resolve()
        self.storage_path = storage_path
        self.policy = load_yaml(self.personas_root / "_shared" / "memory-policy.yaml")
        self.runtime_records: list[dict[str, Any]] = []
        if storage_path and storage_path.is_file():
            value = json.loads(storage_path.read_text(encoding="utf-8"))
            if not isinstance(value, list):
                raise PersonaConfigError("Runtime memory store must contain a JSON list")
            self.runtime_records = value

    def _persist(self) -> None:
        if self.storage_path is None:
            return
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.storage_path.with_suffix(self.storage_path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(self.runtime_records, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(self.storage_path)

    def authored(self, persona_id: str) -> list[dict[str, Any]]:
        path = self.personas_root / persona_id / "memory" / "timeline.yaml"
        document = load_yaml(path)
        records = []
        for event in document.get("events", []):
            weights = event.get("weights", {})
            records.append(
                {
                    "memory_id": str(event["event_id"]),
                    "persona_id": persona_id,
                    "title": event.get("title", ""),
                    "summary": event.get("world_fact", ""),
                    "interpretation_then": event.get("interpretation_then"),
                    "reinterpretation_now": event.get("reinterpretation_now"),
                    "age_range": event.get("age_range", []),
                    "timeline": document.get("timeline", "main"),
                    "knowledge_scope": event.get("knowledge_scope", {}),
                    "weights": {
                        "importance": _number(weights.get("importance"), 0.5),
                        "emotional_intensity": _number(
                            weights.get("emotional_intensity"), 0.5
                        ),
                        "identity_relevance": _number(
                            weights.get("identity_relevance"), 0.5
                        ),
                        "relationship_relevance": _number(
                            weights.get("relationship_relevance"), 0.5
                        ),
                        "rehearsal": _number(weights.get("rehearsal"), 0.0),
                    },
                    "vividness": _number(event.get("vividness"), 0.5),
                    "confidence": _number(event.get("fact_confidence"), 0.5),
                    "landmark": bool(event.get("landmark", False)),
                    "content_level_ceiling": event.get("content_level_ceiling"),
                    "status": "active",
                    "provenance": {"source": "authored_timeline", "source_ref": str(path)},
                }
            )
        return records

    def add_candidate(
        self,
        candidate: Mapping[str, Any],
        *,
        user_approved: bool = False,
    ) -> dict[str, Any]:
        required = ("memory_id", "persona_id", "summary", "source")
        missing = [field for field in required if not candidate.get(field)]
        if missing:
            raise PersonaConfigError(f"Memory candidate missing: {missing}")
        memory_id = str(candidate["memory_id"])
        all_ids = {record.get("memory_id") for record in self.runtime_records}
        if memory_id in all_ids:
            raise PersonaConfigError(f"Duplicate runtime memory: {memory_id}")
        sensitivity = set(map(str, candidate.get("sensitivity_categories", [])))
        prohibited = {
            "credentials",
            "precise_address",
            "private_identity_documents",
            "financial_secrets",
            "third_party_intimate_information",
        }
        if sensitivity & prohibited:
            raise PersonaConfigError("Sensitive memory category is prohibited")
        if candidate.get("requires_user_approval") and not user_approved:
            raise PersonaConfigError("Memory candidate requires explicit user approval")

        record = copy.deepcopy(dict(candidate))
        record.setdefault("status", "active")
        record.setdefault("created_at", _now())
        record.setdefault("timeline", "main")
        record.setdefault("known_by", [record["persona_id"]])
        record.setdefault("weights", {})
        record.setdefault("vividness", 0.5)
        record.setdefault("confidence", 0.6)
        record.setdefault("landmark", False)
        self.runtime_records.append(record)
        self._persist()
        return copy.deepcopy(record)

    def revise(
        self,
        memory_id: str,
        replacement: Mapping[str, Any],
        *,
        source_event: str,
    ) -> dict[str, Any]:
        if not source_event:
            raise PersonaConfigError("Memory revision requires a source event")
        for record in self.runtime_records:
            if record.get("memory_id") != memory_id:
                continue
            new_id = str(replacement.get("memory_id", ""))
            if not new_id or new_id == memory_id:
                raise PersonaConfigError("Replacement memory requires a new memory_id")
            candidate = dict(replacement)
            candidate.setdefault("persona_id", record["persona_id"])
            candidate.setdefault("source", source_event)
            candidate["supersedes"] = memory_id
            result = self.add_candidate(candidate, user_approved=True)
            record["status"] = "superseded"
            record["superseded_by"] = new_id
            self._persist()
            return result
        raise PersonaConfigError(f"Runtime memory not found: {memory_id}")

    def retract(self, memory_id: str, *, source_event: str) -> None:
        for record in self.runtime_records:
            if record.get("memory_id") == memory_id:
                record["status"] = "retracted"
                record["retracted_by"] = source_event
                self._persist()
                return
        raise PersonaConfigError(f"Runtime memory not found: {memory_id}")

    @staticmethod
    def _terms(text: str) -> set[str]:
        latin = re.findall(r"[a-zA-Z0-9_]{2,}", text.lower())
        cjk_chunks = re.findall(r"[\u4e00-\u9fff]+", text)
        cjk = []
        for chunk in cjk_chunks:
            cjk.extend(chunk[index : index + 2] for index in range(max(1, len(chunk) - 1)))
        return set(latin + cjk)

    def _can_know(self, record: Mapping[str, Any], persona_id: str) -> bool:
        if record.get("persona_id") == persona_id and "knowledge_scope" not in record:
            return persona_id in set(map(str, record.get("known_by", [persona_id])))
        status = str(record.get("knowledge_scope", {}).get(persona_id, "unknown"))
        return status not in self.UNKNOWN_KNOWLEDGE

    def _score(
        self,
        record: Mapping[str, Any],
        *,
        current_age: int,
        query_terms: set[str],
    ) -> float:
        ages = record.get("age_range", [])
        event_age = max(ages) if ages else current_age
        years_ago = max(0.0, current_age - float(event_age))
        half_life = float(self.policy["recency"]["half_life_years"])
        recency = math.exp(-math.log(2) * years_ago / half_life)
        weights = record.get("weights", {})
        components = self.policy["retrieval_weight"]["components"]
        score = (
            float(components["recency"]) * recency
            + float(components["importance"]) * float(weights.get("importance", 0.5))
            + float(components["emotional_intensity"])
            * float(weights.get("emotional_intensity", 0.5))
            + float(components["identity_relevance"])
            * float(weights.get("identity_relevance", 0.5))
            + float(components["relationship_relevance"])
            * float(weights.get("relationship_relevance", 0.5))
            + float(components["rehearsal"]) * float(weights.get("rehearsal", 0.0))
        )
        if record.get("landmark"):
            minimum = float(self.policy["landmarks"]["minimum_retrieval_weight"])
            score = max(score, minimum)
        if query_terms:
            haystack = self._terms(
                f"{record.get('title', '')} {record.get('summary', '')}"
            )
            overlap = len(query_terms & haystack) / max(1, len(query_terms))
            score *= 0.55 + 0.45 * overlap
        return max(0.0, min(1.0, score))

    def retrieve(
        self,
        persona_id: str,
        *,
        query: str = "",
        current_age: int,
        timeline: str = "main",
    ) -> list[dict[str, Any]]:
        records = self.authored(persona_id) + copy.deepcopy(self.runtime_records)
        query_terms = self._terms(query)
        scored = []
        for record in records:
            if record.get("status", "active") != "active":
                continue
            if record.get("timeline", "main") != timeline:
                continue
            if not self._can_know(record, persona_id):
                continue
            score = self._score(record, current_age=current_age, query_terms=query_terms)
            scored.append((score, str(record.get("memory_id")), record))
        scored.sort(key=lambda item: (-item[0], item[1]))

        ordinary_limit = int(
            self.policy["retrieval_budget_per_response"]["ordinary_memories_max"]
        )
        landmark_limit = int(
            self.policy["retrieval_budget_per_response"]["landmarks_max"]
        )
        ordinary = 0
        landmarks = 0
        selected = []
        for score, _, record in scored:
            is_landmark = bool(record.get("landmark"))
            if is_landmark and landmarks >= landmark_limit:
                continue
            if not is_landmark and ordinary >= ordinary_limit:
                continue
            item = copy.deepcopy(record)
            item["retrieval_score"] = round(score, 4)
            selected.append(item)
            landmarks += int(is_landmark)
            ordinary += int(not is_landmark)
        return selected

    def consolidate(
        self,
        persona_id: str,
        *,
        memory_id: str,
        theme: str,
        supporting_ids: list[str],
        reflection: str,
        source: str,
    ) -> dict[str, Any]:
        if len(set(supporting_ids)) < 2:
            raise PersonaConfigError("Consolidation requires at least two memories")
        if not reflection.strip():
            raise PersonaConfigError("Consolidation requires an explicit reflection")
        return self.add_candidate(
            {
                "memory_id": memory_id,
                "persona_id": persona_id,
                "summary": reflection,
                "source": source,
                "event_type": "semantic_reflection",
                "theme": theme,
                "supporting_ids": sorted(set(supporting_ids)),
                "known_by": [persona_id],
                "weights": {
                    "importance": 0.7,
                    "emotional_intensity": 0.4,
                    "identity_relevance": 0.75,
                    "relationship_relevance": 0.5,
                    "rehearsal": 0.3,
                },
                "confidence": 0.65,
                "vividness": 0.25,
                "landmark": False,
            },
            user_approved=True,
        )

    def apply_forgetting(self, *, rehearsal_decay: float = 0.05) -> None:
        if not 0.0 <= rehearsal_decay <= 1.0:
            raise ValueError("rehearsal_decay must be between 0 and 1")
        for record in self.runtime_records:
            if record.get("status", "active") != "active" or record.get("landmark"):
                continue
            weights = record.setdefault("weights", {})
            rehearsal = float(weights.get("rehearsal", 0.0))
            weights["rehearsal"] = round(max(0.0, rehearsal - rehearsal_decay), 4)
            vividness = float(record.get("vividness", 0.5))
            record["vividness"] = round(max(0.05, vividness - rehearsal_decay / 2), 4)
            if weights["rehearsal"] == 0.0 and record["vividness"] <= 0.1:
                record["status"] = "archived"
        self._persist()
