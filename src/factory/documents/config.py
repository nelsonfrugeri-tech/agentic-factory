"""`factory.yml`: como instalar, subir, testar e entregar o projeto."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from factory.contracts import FACTORY_CONFIG_SCHEMA, DeliveryConfig, FactoryConfig
from factory.documents._io import parse_yaml, read_text
from factory.documents._reader import Reader, fail

_TEXT_FIELDS = (
    "language",
    "base_branch",
    "install",
    "start",
    "health",
    "test",
    "stop",
    "lockfile",
    "coverage_artifact",
)
_FIELDS = ("schema", *_TEXT_FIELDS, "checks", "protected_paths", "delivery")
_DELIVERY = ("install", "smoke", "uninstall")
_HINT = '`""` quer dizer "não há"; campo ausente é erro.'


def load_factory_config(path: Path) -> FactoryConfig:
    name = path.name
    data = parse_yaml(read_text(path, "crie o arquivo na raiz do projeto (a preparação do projeto faz isso)."), name)
    reader = Reader(name)
    reader.keys(data, "", _FIELDS)
    schema = reader.integer(data["schema"], "schema", minimum=1)
    if schema > FACTORY_CONFIG_SCHEMA:
        raise fail(
            name,
            "schema",
            f"a versão {schema} é maior que a conhecida ({FACTORY_CONFIG_SCHEMA}).",
            "atualize a factory.",
        )
    for field in _TEXT_FIELDS:
        _require_text(reader, data, field)
    delivery = reader.mapping(data["delivery"], "delivery")
    reader.keys(delivery, "delivery", _DELIVERY)
    for field in _DELIVERY:
        _require_text(reader, delivery, field, prefix="delivery.")
    return FactoryConfig(
        schema=schema,
        language=str(data["language"]),
        base_branch=str(data["base_branch"]),
        install=str(data["install"]),
        start=str(data["start"]),
        health=str(data["health"]),
        test=str(data["test"]),
        stop=str(data["stop"]),
        checks=_texts(reader, data["checks"], "checks"),
        lockfile=str(data["lockfile"]),
        coverage_artifact=str(data["coverage_artifact"]),
        protected_paths=_texts(reader, data["protected_paths"], "protected_paths"),
        delivery=DeliveryConfig(
            install=str(delivery["install"]), smoke=str(delivery["smoke"]), uninstall=str(delivery["uninstall"])
        ),
    )


def _require_text(reader: Reader, data: Mapping[str, object], field: str, prefix: str = "") -> None:
    value = data[field]
    if value is None:
        raise fail(reader.file, prefix + field, "o valor é nulo.", _HINT)
    reader.text(value, prefix + field, allow_empty=True)


def _texts(reader: Reader, value: object, field: str) -> tuple[str, ...]:
    return tuple(reader.text(item, f"{field}[{i}]") for i, item in enumerate(reader.sequence(value, field)))
