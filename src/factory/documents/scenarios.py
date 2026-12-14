"""`scenarios.json`: os cenários de aceite e de segurança aprovados com o plano."""

from __future__ import annotations

import json
import re
from pathlib import Path

from factory.contracts import Scenario, ScenarioKind
from factory.documents._io import read_text
from factory.documents._reader import Reader, fail

_REQUIRED = ("id", "criterion", "kind", "title", "steps", "expected")
_OPTIONAL = ("expect_exit", "depends_on", "main", "command")
# `command` é do código, que o monta a partir dos comandos confirmados no form.
_KINDS = (ScenarioKind.ACCEPTANCE, ScenarioKind.SECURITY)
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "fish", "ksh", "csh", "tcsh"})
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_CRITERION = re.compile(r"^AC-\d+$")


def load_scenarios(path: Path) -> tuple[Scenario, ...]:
    name = path.name
    text = read_text(path, "o plano aprovado precisa de `scenarios.json`; peça à discovery para gerá-lo.")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise fail(name, "JSON", f"o JSON é inválido ({exc}).", "corrija a sintaxe do arquivo.") from exc
    reader = Reader(name)
    root = reader.mapping(data, "(raiz)")
    reader.keys(root, "", ("scenarios",))
    items = reader.sequence(root["scenarios"], "scenarios")
    if not items:
        raise fail(name, "scenarios", "a lista está vazia.", "escreva ao menos um cenário por critério.")
    scenarios = tuple(_scenario(reader, item, index) for index, item in enumerate(items))
    _check_links(name, scenarios)
    return scenarios


def _scenario(reader: Reader, item: object, index: int) -> Scenario:
    where = f"scenarios[{index}]"
    data = reader.mapping(item, where)
    reader.keys(data, where, _REQUIRED, _OPTIONAL)
    sid = reader.text(data["id"], f"{where}.id")
    if not _ID.match(sid):
        raise fail(
            reader.file, f"{where}.id", f"`{sid}` tem caracteres não aceitos.", "use letras, números, `.`, `_` ou `-`."
        )
    where = f"scenarios[{sid}]"
    criterion = reader.text(data["criterion"], f"{where}.criterion")
    if not _CRITERION.match(criterion):
        raise fail(
            reader.file, f"{where}.criterion", f"`{criterion}` não tem a forma AC-NN.", "escreva, por exemplo, `AC-01`."
        )
    kinds = [kind.value for kind in _KINDS]
    kind = reader.text(data["kind"], f"{where}.kind")
    if kind not in kinds:
        raise fail(reader.file, f"{where}.kind", f"`{kind}` não existe.", f"use um destes: {', '.join(kinds)}.")
    main = data.get("main", False)
    if not isinstance(main, bool):
        raise fail(reader.file, f"{where}.main", "esperava true ou false.", "escreva `true` ou `false`.")
    command = _command(reader, data.get("command", []), f"{where}.command")
    if main and not command:
        raise fail(
            reader.file,
            f"{where}.command",
            "o cenário `main` não tem comando.",
            "escreva o comando como lista, sem shell.",
        )
    depends = tuple(
        reader.text(dep, f"{where}.depends_on[{i}]")
        for i, dep in enumerate(reader.sequence(data.get("depends_on", []), f"{where}.depends_on"))
    )
    return Scenario(
        id=sid,
        criterion=criterion,
        kind=ScenarioKind(kind),
        title=reader.text(data["title"], f"{where}.title"),
        steps=reader.text(data["steps"], f"{where}.steps"),
        expected=reader.text(data["expected"], f"{where}.expected"),
        expect_exit=reader.integer(data.get("expect_exit", 0), f"{where}.expect_exit"),
        depends_on=depends,
        main=main,
        command=command,
    )


def _command(reader: Reader, value: object, field: str) -> tuple[str, ...]:
    command = tuple(reader.text(part, f"{field}[{i}]") for i, part in enumerate(reader.sequence(value, field)))
    if command and Path(command[0]).name in _SHELLS:
        raise fail(reader.file, field, "o comando chama um shell.", "escreva o programa e os argumentos, sem `sh -c`.")
    return command


def _check_links(file: str, scenarios: tuple[Scenario, ...]) -> None:
    ids: dict[str, Scenario] = {}
    for scenario in scenarios:
        if scenario.id in ids:
            raise fail(
                file, f"scenarios[{scenario.id}].id", "o id aparece duas vezes.", "dê um id único a cada cenário."
            )
        ids[scenario.id] = scenario
    for scenario in scenarios:
        for dep in scenario.depends_on:
            if dep not in ids or dep == scenario.id:
                raise fail(
                    file,
                    f"scenarios[{scenario.id}].depends_on",
                    f"`{dep}` não é outro cenário deste arquivo.",
                    "aponte para o id de outro cenário, ou remova.",
                )
