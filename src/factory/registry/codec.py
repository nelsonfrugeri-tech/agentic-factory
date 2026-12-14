"""Contratos em JSON, e de volta. Campo desconhecido, ausente ou de tipo errado é erro."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import types
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Union, cast, get_args, get_origin, get_type_hints

from factory.contracts import InvalidContractError


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="milliseconds")


def parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text)


def to_plain(value: object) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {field.name: to_plain(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, datetime):
        return iso(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): to_plain(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, str):
        return [to_plain(item) for item in value]
    return value


def dump(value: object) -> str:
    """O formato que define o hash do veredito: chaves ordenadas, recuo 2 e quebra de linha final."""
    return json.dumps(to_plain(value), sort_keys=True, ensure_ascii=False, indent=2) + "\n"


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def load[T](kind: type[T], text: str) -> T:
    return cast(T, _decode(kind, json.loads(text), kind.__name__))


def _decode(kind: Any, value: Any, where: str) -> Any:
    origin = get_origin(kind)
    if origin in (Union, types.UnionType):
        options = get_args(kind)
        if value is None and type(None) in options:
            return None
        return _decode(next(option for option in options if option is not type(None)), value, where)
    if origin is tuple:
        items = _expect(value, list, where)
        inner = get_args(kind)
        each = [inner[0]] * len(items) if inner[-1] is Ellipsis else list(inner)
        if len(each) != len(items):
            raise InvalidContractError(f"{where}: quantidade errada de itens")
        return tuple(
            _decode(kind, item, f"{where}[{n}]") for n, (kind, item) in enumerate(zip(each, items, strict=True))
        )
    if origin in (Mapping, dict):
        key_kind, item_kind = get_args(kind)
        mapping = _expect(value, dict, where)
        return {_decode(key_kind, k, where): _decode(item_kind, v, f"{where}.{k}") for k, v in mapping.items()}
    if kind is object:
        return value
    if dataclasses.is_dataclass(kind):
        return _decode_dataclass(kind, _expect(value, dict, where), where)
    if kind is datetime:
        return parse_time(_expect(value, str, where))
    if kind is date:
        return date.fromisoformat(_expect(value, str, where))
    if kind is Path:
        return Path(_expect(value, str, where))
    if issubclass(kind, StrEnum):
        try:
            return kind(value)
        except ValueError as error:
            raise InvalidContractError(f"{where}: valor fora da lista") from error
    return _expect(value, kind, where)


def _decode_dataclass(kind: Any, value: dict[str, Any], where: str) -> Any:
    hints = get_type_hints(kind)
    names = {field.name for field in dataclasses.fields(kind)}
    if names != set(value):
        raise InvalidContractError(f"{where}: campos diferentes do contrato: {sorted(names ^ set(value))}")
    return kind(**{name: _decode(hints[name], value[name], f"{where}.{name}") for name in names})


def _expect(value: Any, kind: type, where: str) -> Any:
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise InvalidContractError(f"{where}: esperado {kind.__name__}")
    return value
