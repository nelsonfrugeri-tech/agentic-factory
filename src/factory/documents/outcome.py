"""Defeito, limite do ambiente e "não rodou": quem decide é o código (contracts.md, seção C). Funções puras.

O agente nunca escolhe o rótulo `Limit`. Ele só roda o comando pelo gravador; o código lê o registro e a conversa
gravada pelo harness e classifica:

| Caso | Prova | Status | Destino |
|---|---|---|---|
| limite conhecido | `needs` no plano e o limite ainda ativo | `blocked` + `limit`, sem rodar | `reservations` |
| passou | todos os registros com a saída esperada | `passed` | `approve` |
| defeito | saída errada, tempo esgotado ou programa que não abriu, sem sinal de ambiente | `failed` | `reject` |
| possível limite | falhou com sinal de ambiente, sem `needs` no plano | `blocked`, sem `limit` | `limit_suspected` |
| não rodou | nenhum registro | `not_run` | `inconclusive`, ou inválido quando é comando |

O sinal de ambiente só encaminha à pessoa; ele nunca absolve, porque um teste pode imprimir o mesmo texto.

Prova de que rodou (B-19): cada registro casa com um comando da conversa gravada que é só o gravador, sem operador de
shell, com o trecho depois de `--` igual ao confirmado, e cuja saída traz o mesmo `attempt` e `exit_code`. O começo do
comando é exatamente o que o código mandou: `/usr/bin/python3 -I <caminho absoluto do gravador da factory>`. Outro
interpretador, ou um arquivo com o mesmo nome em outra pasta, não prova nada.

O interpretador é o `python3` da Apple: existe em todo Mac com as ferramentas de linha de comando, que a instalação já
exige para o git, e fica fora das pastas que a proteção dos agentes não deixa ler. O gravador roda nele (3.9 ou mais).
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from factory.contracts import Decision, EvidenceRecord, Limit, LimitKind, Scenario, ScenarioStatus, ShellRun

RECORDER: Final = "record_scenario.py"
RECORDER_PYTHON: Final = "/usr/bin/python3"
# -I: o Python ignora PYTHONPATH, PYTHONSTARTUP e o site da pessoa. O gravador acha o _common.py ao lado dele sozinho.
RECORDER_FLAGS: Final = ("-I",)
# O começo de cada linha é o que o Go, o sandbox do macOS e a rede da proteção escrevem. Minúsculas.
SIGNALS: Final[tuple[tuple[str, LimitKind], ...]] = (
    ("operation not permitted", LimitKind.LOCAL_PORT),
    ("lookup disabled by goproxy=off", LimitKind.PACKAGES),
    ("not on the allow list", LimitKind.PACKAGES),
)
_OPTIONS: Final = frozenset({"--id", "--out-dir", "--sha", "--cwd", "--timeout", "--max-chars", "--artifact"})
_UNQUOTED: Final = frozenset("|&;<>()`$*?[]{}#~\n\r")
_IN_DOUBLE: Final = frozenset("`$\n\r")


class Outcome(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    KNOWN_LIMIT = "known_limit"
    SUSPECTED = "suspected"
    NOT_RUN = "not_run"


@dataclass(frozen=True, slots=True)
class Attempt:
    record: EvidenceRecord
    output: str  # o que o gravador guardou do stdout e do stderr; só serve para achar o sinal


@dataclass(frozen=True, slots=True)
class Classified:
    outcome: Outcome
    status: ScenarioStatus
    limit: Limit | None
    signal: str | None  # a linha da saída com o sinal de ambiente, para a pessoa ler no form


@dataclass(frozen=True, slots=True)
class RecorderCall:
    """Uma chamada do gravador lida da conversa: o que foi pedido e o que ele respondeu."""

    scenario_id: str
    argv: tuple[str, ...]
    record: str
    attempt: int
    exit_code: int | None


def classify(
    scenario: Scenario, attempts: Sequence[Attempt], active: Mapping[LimitKind, str], accepted: bool
) -> Classified:
    """`active`: limites do ambiente agora, com o motivo. `accepted`: a pessoa disse, para este cenário e este SHA,
    que a falha é limite do ambiente."""
    known = [kind for kind in scenario.needs if kind in active]
    if known:
        return Classified(Outcome.KNOWN_LIMIT, ScenarioStatus.BLOCKED, Limit(known[0], active[known[0]]), None)
    if not attempts:
        return Classified(Outcome.NOT_RUN, ScenarioStatus.NOT_RUN, None, None)
    wrong = [item for item in attempts if not _as_expected(item.record, scenario.expect_exit)]
    if not wrong:
        return Classified(Outcome.PASSED, ScenarioStatus.PASSED, None, None)
    found = next((hit for item in wrong if (hit := environment_signal(_text_of(item))) is not None), None)
    if found is None:
        return Classified(Outcome.FAILED, ScenarioStatus.FAILED, None, None)
    line, kind = found
    if accepted:
        detail = f"a pessoa confirmou que é limite do ambiente: {line}"
        return Classified(Outcome.KNOWN_LIMIT, ScenarioStatus.BLOCKED, Limit(kind, detail), line)
    return Classified(Outcome.SUSPECTED, ScenarioStatus.BLOCKED, None, line)


def decide(outcomes: Iterable[Outcome], reservations: bool) -> Decision:
    """A precedência de `combine`, só com o que um verificador pode concluir."""
    found = set(outcomes)
    if Outcome.FAILED in found:
        return Decision.REJECT
    if Outcome.SUSPECTED in found:
        return Decision.LIMIT_SUSPECTED
    if Outcome.NOT_RUN in found:
        return Decision.INCONCLUSIVE
    if Outcome.KNOWN_LIMIT in found or reservations:
        return Decision.RESERVATIONS
    return Decision.APPROVE


def environment_signal(text: str) -> tuple[str, LimitKind] | None:
    for line in text.splitlines():
        low = line.lower()
        for mark, kind in SIGNALS:
            if mark in low:
                return line.strip()[:300], kind
    return None


def recorder_prefix(recorder: Path) -> tuple[str, ...]:
    """O começo de toda linha do gravador: interpretador e gravador, pelo caminho exato."""
    if not recorder.is_absolute():
        raise ValueError(f"o gravador precisa de caminho absoluto: {recorder}")
    return (RECORDER_PYTHON, *RECORDER_FLAGS, str(recorder))


def recorder_line(recorder: Path, scenario_id: str, out_dir: str, command: Sequence[str]) -> str:
    """A linha pronta que o agente copia. É a mesma forma que `recorder_calls` aceita como prova."""
    return shlex.join([*recorder_prefix(recorder), "--id", scenario_id, "--out-dir", out_dir, "--", *command])


def recorder_calls(runs: Sequence[ShellRun], recorder: Path) -> list[RecorderCall]:
    """Só o que o harness gravou como comando rodado, e só chamada limpa do gravador da factory. O resto não prova."""
    prefix = recorder_prefix(recorder)
    calls = []
    for run in runs:
        if run.failed:
            continue
        asked = _parse(run.command, prefix)
        answer = _answer(run.output)
        if asked is not None and answer is not None:
            calls.append(RecorderCall(asked[0], asked[1], *answer))
    return calls


def proof_problem(
    scenario_id: str,
    confirmed: tuple[str, ...] | None,
    records: Sequence[EvidenceRecord],
    calls: Sequence[RecorderCall],
    out_dir: Path,
) -> str | None:
    """None quando cada registro do cenário casa com uma chamada da conversa, e cada chamada com um registro.

    `confirmed` None: o plano não deu comando a este cenário (teste de segurança); só a execução é conferida.
    """
    mine = [call for call in calls if call.scenario_id == scenario_id]
    attempts = [call.attempt for call in mine]
    if len(set(attempts)) != len(attempts):
        return f"{scenario_id}: uma tentativa foi apagada e refeita"
    by_attempt = {call.attempt: call for call in mine}
    on_disk = {_attempt_of(record.path): record for record in records}
    if set(by_attempt) != set(on_disk):
        missing = sorted(set(on_disk) - set(by_attempt))
        if missing:
            return f"{scenario_id}: a conversa gravada não mostra a tentativa {missing[0]} rodando pelo gravador"
        return f"{scenario_id}: a conversa mostra tentativa que não está na evidência"
    for number, record in on_disk.items():
        call = by_attempt[number]
        if confirmed is not None and call.argv != confirmed:
            return f"{scenario_id}: a tentativa {number} rodou outro comando, e não o confirmado"
        if call.exit_code != record.exit_code:
            return f"{scenario_id}: a saída da tentativa {number} no registro não é a que a conversa mostra"
        expected = (out_dir / scenario_id / f"attempt-{number}.json").resolve()
        if Path(call.record).resolve() != expected:
            return f"{scenario_id}: a tentativa {number} foi gravada fora da pasta de evidência"
    return None


def _as_expected(record: EvidenceRecord, expect_exit: int) -> bool:
    return not record.timed_out and record.spawn_error is None and record.exit_code == expect_exit


def _text_of(item: Attempt) -> str:
    return "\n".join(part for part in (item.record.spawn_error or "", item.output) if part)


def _attempt_of(path: str) -> int:
    return int(path.rsplit("attempt-", 1)[1].removesuffix(".json"))


def _parse(command: str, prefix: tuple[str, ...]) -> tuple[str, tuple[str, ...]] | None:
    if not _plain(command):
        return None
    try:
        tokens = shlex.split(command)
    except ValueError:
        return None
    if tuple(tokens[: len(prefix)]) != prefix or "--" not in tokens[len(prefix) :]:
        return None
    rest = tokens[len(prefix) :]
    split = rest.index("--")
    options, argv = rest[:split], tuple(rest[split + 1 :])
    found: dict[str, str] = {}
    index = 0
    while index < len(options):
        name, equal, value = options[index].partition("=")
        if name not in _OPTIONS:
            return None
        if not equal:
            if index + 1 >= len(options):
                return None
            index += 1
            value = options[index]
        if name in found:  # o argparse fica com a última; aqui, repetir não prova nada
            return None
        found[name] = value
        index += 1
    scenario = found.get("--id")
    return (scenario, argv) if scenario and argv else None


def _plain(command: str) -> bool:
    """Nada que o shell interprete: operador, expansão, glob, comentário ou quebra de linha fora de aspas simples."""
    quote = ""
    escaped = False
    for char in command:
        if escaped:
            escaped = False
            continue
        if quote == "'":
            quote = "" if char == "'" else quote
            continue
        if char == "\\":
            escaped = True
            continue
        if quote == '"':
            if char in _IN_DOUBLE:
                return False
            quote = "" if char == '"' else quote
            continue
        if char in ("'", '"'):
            quote = char
        elif char in _UNQUOTED:
            return False
    return quote == "" and not escaped


def _answer(output: str) -> tuple[str, int, int | None] | None:
    """A linha JSON que o gravador imprime no fim: o registro, a tentativa e a saída do comando."""
    for line in reversed(output.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        record, attempt, code = (data.get(key) for key in ("record", "attempt", "exit_code"))
        if isinstance(record, str) and type(attempt) is int and (code is None or type(code) is int):
            return record, attempt, code
    return None
