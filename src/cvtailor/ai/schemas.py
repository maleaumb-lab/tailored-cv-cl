from __future__ import annotations

from typing import Any, List

_TYPE_NAMES = {
    "object": "an object",
    "array": "a list",
    "string": "a string",
    "number": "a number",
    "integer": "a whole number",
    "boolean": "true or false",
}


def _is_type(kind: str, value: Any) -> bool:
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "integer":
        if isinstance(value, bool):
            return False
        return isinstance(value, int) or (
            isinstance(value, float) and value == value and value.is_integer()
        )
    return True


def _join(path: str, key: str) -> str:
    return "%s.%s" % (path, key) if path else key


def _check(schema: dict, value: Any, path: str, errors: List[str]) -> None:
    label = path or "answer"
    kind = schema.get("type")
    if kind and not _is_type(kind, value):
        errors.append("%s: expected %s" % (label, _TYPE_NAMES.get(kind, kind)))
        return
    if "enum" in schema and value not in schema["enum"]:
        options = ", ".join(repr(o) for o in schema["enum"])
        errors.append("%s: must be one of %s" % (label, options))
    if isinstance(value, str) and "maxLength" in schema:
        if len(value) > schema["maxLength"]:
            errors.append(
                "%s: too long (%d characters, at most %d)"
                % (label, len(value), schema["maxLength"])
            )
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                errors.append("%s: is required but missing" % _join(path, key))
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in properties:
                    errors.append("%s: is not an allowed field" % _join(path, str(key)))
        for key, sub in properties.items():
            if key in value:
                _check(sub, value[key], _join(path, key), errors)
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append("%s: needs at least %d items" % (label, schema["minItems"]))
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append("%s: needs at most %d items" % (label, schema["maxItems"]))
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(value):
                _check(item_schema, item, "%s[%d]" % (path, index), errors)


def validate(schema: dict, value: Any) -> List[str]:
    """Return readable error sentences; an empty list means the value is valid."""
    errors: List[str] = []
    _check(schema, value, "", errors)
    return errors
