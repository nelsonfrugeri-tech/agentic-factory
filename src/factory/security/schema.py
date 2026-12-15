"""Confere a saída do agente contra o JSON Schema. Cobre só o que os dois schemas desta pasta usam."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Any, Final

_TYPES: Final[Mapping[str, type]] = {
    "object": Mapping, "array": list, "string": str, "integer": int, "null": type(None), "boolean": bool,
}  # fmt: skip


@cache
def load_schema(name: str) -> dict[str, Any]:
    path = Path(__file__).with_name("schemas") / f"{name}.schema.json"
    schema: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return schema


def problems(value: object, schema: Mapping[str, Any], where: str = "saída") -> list[str]:
    """Lista vazia: a saída segue o schema. A mensagem cita o campo, e nunca o valor."""
    types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
    if not any(_is(value, name) for name in types):
        return [f"{where}: esperava {' ou '.join(types)}"]
    found = []
    if "enum" in schema and value not in schema["enum"]:
        found.append(f"{where}: valor fora da lista")
    if isinstance(value, str):
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", len(value)):
            found.append(f"{where}: tamanho fora do limite")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            found.append(f"{where}: formato errado")
    elif isinstance(value, int) and value < schema.get("minimum", value):
        found.append(f"{where}: abaixo do mínimo")
    elif isinstance(value, list):
        if len(value) > schema.get("maxItems", len(value)):
            found.append(f"{where}: itens demais")
        for index, item in enumerate(value):
            found += problems(item, schema["items"], f"{where}[{index}]")
    elif isinstance(value, Mapping):
        found += [f"{where}: falta {key}" for key in schema["required"] if key not in value]
        if set(value) - set(schema["properties"]):
            found.append(f"{where}: há campo a mais")
        for key, item in schema["properties"].items():
            if key in value:
                found += problems(value[key], item, f"{where}.{key}")
    return found


def _is(value: object, name: str) -> bool:
    return isinstance(value, _TYPES[name]) and (name == "boolean" or not isinstance(value, bool))
