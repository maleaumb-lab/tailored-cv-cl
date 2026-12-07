from __future__ import annotations

from cvtailor.ai import schemas

SCHEMA = {
    "type": "object",
    "required": ["name"],
    "additionalProperties": False,
    "properties": {
        "name": {"type": "string", "maxLength": 3},
        "n": {"type": "integer"},
        "x": {"type": "number"},
        "flag": {"type": "boolean"},
        "kind": {"enum": ["a", "b"]},
        "tags": {
            "type": "array",
            "minItems": 1,
            "maxItems": 2,
            "items": {"type": "object", "required": ["id"], "properties": {"id": {"type": "string"}}},
        },
    },
}


def test_valid():
    assert schemas.validate(SCHEMA, {"name": "ab", "n": 1, "x": 1.5, "flag": True, "kind": "a"}) == []


def test_type_messages_with_path():
    assert schemas.validate(SCHEMA, {"name": 5}) == ["name: expected a string"]
    assert schemas.validate(SCHEMA, []) == ["answer: expected an object"]


def test_bool_is_not_number():
    assert schemas.validate(SCHEMA, {"name": "a", "n": True})
    assert schemas.validate(SCHEMA, {"name": "a", "x": False})
    assert schemas.validate(SCHEMA, {"name": "a", "flag": 1})


def test_required_extra_enum_maxlength():
    assert any("name" in e for e in schemas.validate(SCHEMA, {}))
    assert any("zzz" in e for e in schemas.validate(SCHEMA, {"name": "a", "zzz": 1}))
    assert any("kind" in e for e in schemas.validate(SCHEMA, {"name": "a", "kind": "c"}))
    assert any("name" in e and "too long" in e for e in schemas.validate(SCHEMA, {"name": "abcd"}))


def test_array_bounds_and_nested_paths():
    assert any("tags" in e for e in schemas.validate(SCHEMA, {"name": "a", "tags": []}))
    assert any("tags" in e for e in schemas.validate(SCHEMA, {"name": "a", "tags": [{"id": "1"}] * 3}))
    errs = schemas.validate(SCHEMA, {"name": "a", "tags": [{"id": "1"}, {"id": 2}]})
    assert errs == ["tags[1].id: expected a string"]
    errs = schemas.validate(SCHEMA, {"name": "a", "tags": [{}]})
    assert errs == ["tags[0].id: is required but missing"]
