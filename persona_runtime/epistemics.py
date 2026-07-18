from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from .io import PERSONAS_ROOT, PersonaConfigError, load_yaml


class EpistemicLedger:
    ALLOWED_BELIEF_STATES = {
        "believes_true",
        "believes_false",
        "suspects",
        "unknown",
        "retracted",
    }

    def __init__(self, personas_root: Path = PERSONAS_ROOT) -> None:
        self.path = personas_root / "_shared" / "epistemic-ledger.yaml"
        self.document = load_yaml(self.path)
        self.propositions = {
            str(item["proposition_id"]): copy.deepcopy(item)
            for item in self.document.get("propositions", [])
        }

    def get(self, proposition_id: str) -> dict[str, Any]:
        try:
            return copy.deepcopy(self.propositions[proposition_id])
        except KeyError as exc:
            raise PersonaConfigError(f"Unknown proposition: {proposition_id}") from exc

    def can_assert(self, persona_id: str, proposition_id: str) -> bool:
        proposition = self.propositions.get(proposition_id)
        if not proposition or proposition.get("world_status") != "confirmed":
            return False
        if proposition.get("revision", {}).get("retracted"):
            return False
        belief = proposition.get("beliefs", {}).get(persona_id, {})
        known_by = set(map(str, proposition.get("disclosure", {}).get("known_by", [])))
        return belief.get("status") == "believes_true" and persona_id in known_by

    def facts_for(self, persona_id: str) -> list[dict[str, Any]]:
        facts = []
        for proposition_id, proposition in self.propositions.items():
            belief = proposition.get("beliefs", {}).get(persona_id, {})
            status = str(belief.get("status", "unknown"))
            if status == "unknown":
                continue
            facts.append(
                {
                    "proposition_id": proposition_id,
                    "belief_status": status,
                    "confidence": float(belief.get("confidence", 0.0)),
                    "statement": proposition.get("statement"),
                    "world_status": proposition.get("world_status"),
                    "may_assert_as_fact": self.can_assert(persona_id, proposition_id),
                }
            )
        return facts

    def revise_belief(
        self,
        proposition_id: str,
        persona_id: str,
        *,
        status: str,
        confidence: float,
        source_event: str,
    ) -> dict[str, Any]:
        if status not in self.ALLOWED_BELIEF_STATES:
            raise PersonaConfigError(f"Invalid belief status: {status}")
        if not source_event:
            raise PersonaConfigError("Belief revision requires a source event")
        proposition = self.propositions.get(proposition_id)
        if proposition is None:
            raise PersonaConfigError(f"Unknown proposition: {proposition_id}")
        proposition.setdefault("beliefs", {})[persona_id] = {
            "status": status,
            "confidence": max(0.0, min(1.0, confidence)),
            "source": source_event,
        }
        if status != "unknown":
            known_by = proposition.setdefault("disclosure", {}).setdefault("known_by", [])
            if persona_id not in known_by:
                known_by.append(persona_id)
        return copy.deepcopy(proposition)

    def disclose(
        self,
        proposition_id: str,
        *,
        from_persona: str,
        to_persona: str,
        source_event: str,
    ) -> dict[str, Any]:
        proposition = self.propositions.get(proposition_id)
        if proposition is None:
            raise PersonaConfigError(f"Unknown proposition: {proposition_id}")
        disclosure = proposition.get("disclosure", {})
        if from_persona not in set(map(str, disclosure.get("known_by", []))):
            raise PersonaConfigError(f"Discloser does not know {proposition_id}")
        forbidden = set(map(str, disclosure.get("must_not_disclose_to", [])))
        allowed = set(map(str, disclosure.get("may_disclose_to", [])))
        if to_persona in forbidden or (allowed and to_persona not in allowed):
            raise PersonaConfigError(f"Disclosure is not permitted: {proposition_id}")
        source_belief = proposition.get("beliefs", {}).get(from_persona, {})
        return self.revise_belief(
            proposition_id,
            to_persona,
            status=str(source_belief.get("status", "suspects")),
            confidence=min(0.95, float(source_belief.get("confidence", 0.5))),
            source_event=source_event,
        )
