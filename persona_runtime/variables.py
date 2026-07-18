from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any, Mapping

from .io import PersonaConfigError


VARIABLE_NAME = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
SCOPES = {"session", "persona", "shared"}
TYPES = {"boolean", "integer", "number", "string", "list", "object"}
PROTECTED_PREFIXES = ("consent", "permission", "authorization")


class VariableStore:
    """Typed declarative variables; never evaluates stored values as code."""

    def __init__(
        self,
        persona_id: str,
        definitions: list[Mapping[str, Any]],
        *,
        data_root: Path,
        session_values: Mapping[str, Any] | None = None,
    ) -> None:
        self.persona_id = persona_id
        self.data_root = data_root.resolve()
        self.definitions: dict[str, dict[str, Any]] = {}
        for raw in definitions:
            definition = copy.deepcopy(dict(raw))
            name = str(definition.get("name", ""))
            scope = str(definition.get("scope", ""))
            value_type = str(definition.get("type", ""))
            if not VARIABLE_NAME.fullmatch(name):
                raise PersonaConfigError(f"Invalid variable name: {name}")
            if name.startswith(PROTECTED_PREFIXES):
                raise PersonaConfigError(f"Protected concept cannot be a variable: {name}")
            if name in self.definitions:
                raise PersonaConfigError(f"Duplicate variable definition: {name}")
            if scope not in SCOPES or value_type not in TYPES:
                raise PersonaConfigError(f"Invalid variable definition: {name}")
            self.definitions[name] = definition

        self.values: dict[str, dict[str, Any]] = {
            "session": {},
            "persona": self._load_scope("persona"),
            "shared": self._load_scope("shared"),
        }
        supplied_session = dict(session_values or {})
        for name, definition in self.definitions.items():
            scope = definition["scope"]
            if scope == "session" and name in supplied_session:
                value = supplied_session[name]
            elif name in self.values[scope]:
                value = self.values[scope][name]
            else:
                value = copy.deepcopy(definition.get("default"))
            self.values[scope][name] = self._validate(name, value)
        self._persist_scope("persona")
        self._persist_scope("shared")

    def _scope_path(self, scope: str) -> Path:
        if scope == "persona":
            return self.data_root / "personas" / self.persona_id / "variables.json"
        if scope == "shared":
            return self.data_root / "shared" / "variables.json"
        raise PersonaConfigError(f"Session variables are stored with the session: {scope}")

    def _load_scope(self, scope: str) -> dict[str, Any]:
        path = self._scope_path(scope)
        if not path.is_file():
            return {}
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise PersonaConfigError(f"Variable file must be an object: {path}")
        return value

    def _persist_scope(self, scope: str) -> None:
        if scope == "session":
            return
        path = self._scope_path(scope)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(self.values[scope], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(path)

    def _validate(self, name: str, value: Any) -> Any:
        definition = self.definitions.get(name)
        if definition is None:
            raise PersonaConfigError(f"Undeclared variable: {name}")
        value_type = definition["type"]
        valid = {
            "boolean": isinstance(value, bool),
            "integer": isinstance(value, int) and not isinstance(value, bool),
            "number": isinstance(value, (int, float)) and not isinstance(value, bool),
            "string": isinstance(value, str),
            "list": isinstance(value, list),
            "object": isinstance(value, dict),
        }[value_type]
        if not valid:
            raise PersonaConfigError(
                f"Variable {name} requires {value_type}, got {type(value).__name__}"
            )
        if value_type in {"integer", "number"}:
            minimum = definition.get("min")
            maximum = definition.get("max")
            number = float(value)
            if minimum is not None:
                number = max(float(minimum), number)
            if maximum is not None:
                number = min(float(maximum), number)
            return int(number) if value_type == "integer" else number
        max_length = definition.get("max_length")
        if value_type == "string" and max_length is not None:
            return value[: int(max_length)]
        return copy.deepcopy(value)

    def get(self, name: str) -> Any:
        definition = self.definitions.get(name)
        if definition is None:
            raise PersonaConfigError(f"Undeclared variable: {name}")
        return copy.deepcopy(self.values[definition["scope"]][name])

    def set(self, name: str, value: Any) -> dict[str, Any]:
        definition = self.definitions.get(name)
        if definition is None:
            raise PersonaConfigError(f"Undeclared variable: {name}")
        scope = definition["scope"]
        old_value = copy.deepcopy(self.values[scope][name])
        new_value = self._validate(name, value)
        self.values[scope][name] = new_value
        self._persist_scope(scope)
        return {
            "name": name,
            "scope": scope,
            "old_value": old_value,
            "new_value": copy.deepcopy(new_value),
            "frontend_visible": bool(definition.get("frontend_visible", False)),
        }

    def increment(self, name: str, amount: float = 1.0) -> dict[str, Any]:
        definition = self.definitions.get(name)
        if definition is None or definition["type"] not in {"integer", "number"}:
            raise PersonaConfigError(f"Variable is not numeric: {name}")
        next_value = self.get(name) + amount
        if definition["type"] == "integer":
            if not float(next_value).is_integer():
                raise PersonaConfigError(
                    f"Integer variable cannot receive fractional increment: {name}"
                )
            next_value = int(next_value)
        return self.set(name, next_value)

    def snapshot(
        self, *, scope: str | None = None, frontend_only: bool = False
    ) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for name, definition in self.definitions.items():
            if scope is not None and definition["scope"] != scope:
                continue
            if frontend_only and not definition.get("frontend_visible", False):
                continue
            result[name] = self.get(name)
        return result
