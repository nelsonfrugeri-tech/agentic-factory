"""`scenarios.json`: os cenários de aceite e de segurança aprovados com o plano."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path

from factory.contracts import LimitKind, Scenario, ScenarioKind
from factory.documents._io import read_text
from factory.documents._reader import Reader, fail

_REQUIRED = ("id", "criterion", "kind", "title", "steps", "expected")
_OPTIONAL = ("expect_exit", "depends_on", "main", "command", "needs")
# O kind `command` e os ids `CMD-` e `ENV-` são do código, que os monta a partir dos comandos confirmados no form.
_KINDS = (ScenarioKind.ACCEPTANCE, ScenarioKind.SECURITY)
_RESERVED = ("CMD-", "ENV-")
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "fish", "ksh", "csh", "tcsh"})
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_CRITERION = re.compile(r"^AC-\d+$")


def with_dependencies(scenarios: Sequence[Scenario], chosen: Sequence[Scenario]) -> tuple[Scenario, ...]:
    """Os escolhidos e, antes de cada um, os cenários de que ele depende (o build, por exemplo), sem repetir."""
    by_id = {s.id: s for s in scenarios}
    ordered: dict[str, Scenario] = {}

    def add(scenario: Scenario, seen: frozenset[str]) -> None:
        for dep in scenario.depends_on:
            if dep in by_id and dep not in ordered and dep not in seen:
                add(by_id[dep], seen | {scenario.id})
        ordered.setdefault(scenario.id, scenario)

    for scenario in chosen:
        add(scenario, frozenset())
    return tuple(ordered.values())


def load_scenarios(path: Path) -> tuple[Scenario, ...]:
    name = path.name
    text = read_text(path, "o plano aprovado precisa de `scenarios.json`; peça ao architect-factory para gerá-lo.")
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
    if sid.upper().startswith(_RESERVED):
        raise fail(
            reader.file,
            f"{where}.id",
            f"`{sid}` usa um prefixo que é só do código ({', '.join(_RESERVED)}).",
            "dê outro id, como `S-01`. Os comandos do plano já viram cenário sozinhos.",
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
    if not command and kind == ScenarioKind.ACCEPTANCE:
        raise fail(
            reader.file,
            f"{where}.command",
            "o cenário de aceite não tem comando. Só o comando confirmado conta como prova (B-19).",
            'escreva o comando como lista, sem shell, por exemplo `["go", "test", "./..."]`.',
        )
    needs = _needs(reader, data.get("needs", []), f"{where}.needs")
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
        needs=needs,
    )


def _needs(reader: Reader, value: object, field: str) -> tuple[LimitKind, ...]:
    kinds = [kind.value for kind in LimitKind]
    found = []
    for i, item in enumerate(reader.sequence(value, field)):
        name = reader.text(item, f"{field}[{i}]")
        if name not in kinds:
            raise fail(reader.file, f"{field}[{i}]", f"`{name}` não existe.", f"use um destes: {', '.join(kinds)}.")
        found.append(LimitKind(name))
    return tuple(dict.fromkeys(found))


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
