from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Mapping

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
PERSONAS_ROOT = REPO_ROOT / "personas"


class PersonaConfigError(ValueError):
    """Raised when persona configuration is missing, malformed, or unsafe to load."""


def load_yaml(path: Path) -> dict[str, Any]:
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise PersonaConfigError(f"Missing configuration: {path}") from exc
    except yaml.YAMLError as exc:
        raise PersonaConfigError(f"Invalid YAML: {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise PersonaConfigError(f"Expected mapping at document root: {path}")
    return value


def resolve_persona_path(base: Path, value: str) -> Path:
    target = (base / value).resolve()
    root = PERSONAS_ROOT.resolve()
    if target != root and root not in target.parents:
        raise PersonaConfigError(f"Refusing to load outside personas root: {target}")
    if not target.is_file():
        raise PersonaConfigError(f"Referenced file does not exist: {target}")
    return target


def get_dotted(document: Any, dotted_path: str) -> Any:
    current = document
    for part in dotted_path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            raise PersonaConfigError(f"Selected key does not exist: {dotted_path}")
        current = current[part]
    return copy.deepcopy(current)


def set_dotted(document: dict[str, Any], dotted_path: str, value: Any) -> None:
    current = document
    parts = dotted_path.split(".")
    for part in parts[:-1]:
        child = current.get(part)
        if not isinstance(child, dict):
            child = {}
            current[part] = child
        current = child
    current[parts[-1]] = value


def _request_value(request: Any, field: str) -> Any:
    if isinstance(request, Mapping):
        return request.get(field)
    return getattr(request, field, None)


def select_document(
    document: dict[str, Any], selectors: list[Any], request: Any
) -> dict[str, Any]:
    if not selectors:
        return copy.deepcopy(document)

    selected: dict[str, Any] = {}
    for selector in selectors:
        if isinstance(selector, str):
            set_dotted(selected, selector, get_dotted(document, selector))
            continue
        if not isinstance(selector, Mapping) or "path" not in selector:
            raise PersonaConfigError(f"Invalid selector: {selector!r}")

        dotted_path = str(selector["path"])
        value = get_dotted(document, dotted_path)
        where = selector.get("where", {})
        where_from_request = selector.get("where_from_request", {})
        if where or where_from_request:
            if not isinstance(value, list):
                raise PersonaConfigError(
                    f"Selector filter requires a list: {dotted_path}"
                )
            expected = dict(where)
            for item_key, request_field in dict(where_from_request).items():
                expected[item_key] = _request_value(request, str(request_field))
            value = [
                item
                for item in value
                if isinstance(item, Mapping)
                and all(item.get(key) == expected_value for key, expected_value in expected.items())
            ]
        set_dotted(selected, dotted_path, value)
    return selected


def dump_yaml(value: Any) -> str:
    return yaml.safe_dump(
        value,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    ).strip()
