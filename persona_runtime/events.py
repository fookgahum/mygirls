from __future__ import annotations

import copy
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping
from uuid import uuid4


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class RuntimeEvent:
    event_id: str
    event_type: str
    persona_id: str
    session_id: str
    payload: dict[str, Any]
    occurred_at: str
    source_event_id: str | None = None

    @classmethod
    def create(
        cls,
        event_type: str,
        *,
        persona_id: str,
        session_id: str,
        payload: Mapping[str, Any] | None = None,
        source_event_id: str | None = None,
    ) -> "RuntimeEvent":
        return cls(
            event_id=f"evt-{uuid4().hex}",
            event_type=str(event_type),
            persona_id=str(persona_id),
            session_id=str(session_id),
            payload=copy.deepcopy(dict(payload or {})),
            occurred_at=utc_now(),
            source_event_id=source_event_id,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


EventSubscriber = Callable[[RuntimeEvent], None]


class EventBus:
    """Synchronous event bus for runtimes, frontends, and audit subscribers."""

    def __init__(self, *, max_history: int = 1000) -> None:
        if max_history < 1:
            raise ValueError("max_history must be positive")
        self.max_history = max_history
        self._subscribers: dict[str, list[EventSubscriber]] = {}
        self._history: list[RuntimeEvent] = []

    def subscribe(self, event_type: str, subscriber: EventSubscriber) -> None:
        listeners = self._subscribers.setdefault(str(event_type), [])
        if subscriber not in listeners:
            listeners.append(subscriber)

    def unsubscribe(self, event_type: str, subscriber: EventSubscriber) -> None:
        listeners = self._subscribers.get(str(event_type), [])
        if subscriber in listeners:
            listeners.remove(subscriber)

    def publish(self, event: RuntimeEvent) -> RuntimeEvent:
        self._history.append(event)
        if len(self._history) > self.max_history:
            del self._history[: len(self._history) - self.max_history]
        for subscriber in tuple(self._subscribers.get(event.event_type, [])):
            subscriber(event)
        for subscriber in tuple(self._subscribers.get("*", [])):
            subscriber(event)
        return event

    def history(self, event_type: str | None = None) -> list[dict[str, Any]]:
        events = self._history
        if event_type is not None:
            events = [event for event in events if event.event_type == event_type]
        return [event.to_dict() for event in events]
