"""Schema da saída do reviewer-factory, versão 2, e o validador mínimo que o confere.

Mudanças sobre a versão 1 (docs/contracts.md, seção 3.2): `criterion` obrigatório, `AC-NN` ou `none`, e
`request_changes` vira `reject`. A decisão é conferida por código; o campo existe só para o agente declarar o que
concluiu, e qualquer divergência invalida a saída.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Final

from factory.verify.verdict import Invalid

REVIEW_SCHEMA_VERSION: Final = 2
MAX_FINDINGS: Final = 20

_REVIEW_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["schema_version", "pr", "sha", "decision", "summary", "findings"],
    "properties": {
        "schema_version": {"type": "integer", "enum": [REVIEW_SCHEMA_VERSION]},
        "pr": {"type": ["integer", "null"], "minimum": 1},  # null: run sem PR
        "sha": {"type": "string", "pattern": "^[0-9a-f]{40}$"},
        "decision": {"type": "string", "enum": ["approve", "reject"]},
        "summary": {"type": "string", "minLength": 1, "maxLength": 1500},
        "findings": {
            "type": "array",
            "maxItems": MAX_FINDINGS,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["file", "line", "severity", "criterion", "title", "body"],
                "properties": {
                    "file": {"type": "string", "minLength": 1, "maxLength": 300},
                    "line": {"type": "integer", "minimum": 1},
                    "severity": {"type": "string", "enum": ["blocking", "non_blocking"]},
                    "criterion": {"type": "string", "pattern": "^(AC-[0-9]{1,3}|none)$"},
                    "title": {"type": "string", "minLength": 1, "maxLength": 120},
                    "body": {"type": "string", "minLength": 1, "maxLength": 1500},
                },
            },
        },
    },
}


def review_schema() -> dict[str, Any]:
    return copy.deepcopy(_REVIEW_SCHEMA)


def _type_ok(value: object, expected: str) -> bool:
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    if expected == "null":
        return value is None
    raise Invalid(f"o schema usa o tipo {expected}, que o validador não conhece")


def check_schema(value: object, schema: dict[str, Any], path: str = "$") -> None:
    """Subconjunto de JSON Schema: type, enum, pattern, tamanhos, minimum, maxItems, required e properties."""
    expected = schema.get("type", [])
    types = expected if isinstance(expected, list) else [expected]
    if types and not any(_type_ok(value, name) for name in types):
        raise Invalid(f"{path}: esperava {' ou '.join(types)}")
    if "enum" in schema and value not in schema["enum"]:
        raise Invalid(f"{path}: valor fora de {schema['enum']}")
    if isinstance(value, str):
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            raise Invalid(f"{path}: formato inválido")
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 10**9):
            raise Invalid(f"{path}: tamanho fora do limite")
    if isinstance(value, int) and not isinstance(value, bool) and value < schema.get("minimum", value):
        raise Invalid(f"{path}: abaixo do mínimo")
    if isinstance(value, list):
        if len(value) > schema.get("maxItems", 10**9):
            raise Invalid(f"{path}: itens demais")
        for i, item in enumerate(value):
            check_schema(item, schema.get("items", {}), f"{path}[{i}]")
    if isinstance(value, dict):
        _check_object(value, schema, path)


def _check_object(value: dict[str, Any], schema: dict[str, Any], path: str) -> None:
    for key in schema.get("required", []):
        if key not in value:
            raise Invalid(f"{path}: falta o campo {key}")
    props: dict[str, Any] = schema.get("properties", {})
    if schema.get("additionalProperties") is False and (extra := set(value) - set(props)):
        raise Invalid(f"{path}: campo desconhecido {sorted(extra)}")
    for key, sub in props.items():
        if key in value:
            check_schema(value[key], sub, f"{path}.{key}")
