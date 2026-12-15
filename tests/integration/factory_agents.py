"""O que cada agente falso faz. Serve ao mundo em um processo só e ao programa `claude` falso."""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from factory.assets import assets_dir
from tests.git.git_samples import git

RECORDER = assets_dir() / "team-factory" / "skills" / "acceptance-testing" / "scripts" / "record_scenario.py"

GOOD_APP = """#!/usr/bin/env python3
import sys
from pathlib import Path

args = sys.argv[1:]
if args == ["ajuda"]:
    sys.exit(0)
if args[:1] != ["ver"] or any(".." in arg for arg in args):
    print("recusado", file=sys.stderr)
    sys.exit(2)
print(Path("dados/itens.txt").read_text(encoding="utf-8"), end="")
"""
# Mesma coisa, mas sem recusar o caminho: o cenário de segurança S-02 sai com 0.
OPEN_APP = GOOD_APP.replace(' or any(".." in arg for arg in args)', "")


@dataclass
class Cast:
    """Cada teste troca só o papel que interessa."""

    apps: list[str] = field(
        default_factory=lambda: [GOOD_APP]
    )  # uma versão do programa por trabalho do developer-factory
    review: Callable[[str], dict[str, Any]] = lambda sha: approval(sha)
    advice: str = "retry_step"
    leftovers: tuple[str, ...] = ()  # o que instalar e testar deixa no worktree, sem o projeto ignorar
    security_leftovers: tuple[str, ...] = ()
    files: Callable[[Path], None] | None = None  # o que o developer-factory escreve, no lugar de `bin/lista`
    develop: tuple[str, ...] = ()  # comandos que o developer-factory roda antes do commit
    risks: str = "not_happened"  # o que o tester-factory relata de cada risco assumido
    critique: dict[str, Any] = field(
        default_factory=lambda: {
            "schema_version": 1,
            "summary": "A spec cobre os critérios; um achado menor.",
            "findings": [{"severity": "minor", "file": "spec.md", "problem": "AC-02 vago", "suggestion": "dê a saída"}],
        }
    )
    critiques: list[str] = field(default_factory=list)  # o pedido de cada crítica, para o teste ler


Ran = Callable[[str, str], None]  # (comando, saída): o harness grava o par na conversa


@dataclass(frozen=True)
class Shell:
    """O terminal do agente: roda na pasta dele, com o ambiente da tarefa, e a conversa grava cada comando."""

    folder: Path
    env: Mapping[str, str]
    ran: Ran

    def run(self, line: str, check: bool = True) -> str:
        done = subprocess.run(shlex.split(line), cwd=self.folder, env=dict(self.env), capture_output=True, text=True)
        self.ran(line, done.stdout + done.stderr)
        assert not check or done.returncode == 0, f"{line}\n{done.stdout}\n{done.stderr}"
        return done.stdout


def act(cast: Cast, step_id: str, prompt: str, shell: Shell, finish: Callable[[], None]) -> dict[str, Any] | None:
    """O trabalho de uma etapa na pasta dela. Devolve a resposta de quem trabalha sem interação."""
    _, name, _, _, item = step_id.split("/")
    folder = shell.folder
    match name:
        case "build":
            _develop(cast, shell)
            finish()
        case "test":
            _test(cast, shell, prompt, _path_in(prompt, r"scenarios are in (\S+)\. At exactly"))
            finish()
        case "review":
            index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
            return cast.review(index["sha"])
        case "security" if item == "main":
            return _probe_security(cast, shell, _path_in(prompt, r"Read (\S+/input\.json) first"))
        case "security":
            return _read_session(folder)
        case "advise" if item.startswith("spec-"):
            cast.critiques.append(prompt)
            return cast.critique
        case "advise":
            return {"schema_version": 1, "action": cast.advice, "guidance": "Refaça.", "evidence": ["log"]}
    return None


def approval(sha: str) -> dict[str, Any]:
    answer = {"schema_version": 2, "sha": sha, "decision": "approve", "summary": "Sem achados."}
    return answer | {"findings": []}


def _path_in(prompt: str, pattern: str) -> Path:
    found = re.search(pattern, prompt)
    assert found, f"o pedido não diz o caminho: {pattern}"
    return Path(found[1])


def _develop(cast: Cast, shell: Shell) -> None:
    """Escreve o código, roda os comandos do projeto e faz o commit."""
    folder = shell.folder
    if cast.files is not None:
        cast.files(folder)
    else:
        app = folder / "bin" / "lista"
        app.write_text(cast.apps.pop(0), encoding="utf-8")
        app.chmod(0o755)
    for line in cast.develop:
        shell.run(line)
    git(folder, "add", "--all")
    # Sem os hooks do projeto: assim, se um deles rodar, foi um commit da factory que o chamou.
    git(folder, "-c", "core.hooksPath=/dev/null", "commit", "--quiet", "--all", "--message", "feat: lista ver")


def _test(cast: Cast, shell: Shell, prompt: str, scenarios: Path) -> None:
    """Faz o que o pedido manda: cada linha pronta, uma por vez, e depois o relatório e os riscos."""
    folder = shell.folder
    raw = scenarios.read_bytes()
    wanted = {item["id"]: item for item in json.loads(raw)["scenarios"] if item["kind"] == "acceptance"}
    answers = {
        sid: json.loads(shell.run(line)) for sid, line in re.findall(r"^- ((?:CMD|S)-[\w-]+): `([^`]+)`$", prompt, re.M)
    }
    report = {
        "sha": git(folder, "rev-parse", "HEAD"),
        "scenarios_sha256": hashlib.sha256(raw).hexdigest(),
        "contract_gaps": [],
        "results": [_result(item, answers[sid]["exit_code"]) for sid, item in wanted.items()],
    }
    (folder / ".factory-out" / "report.json").write_text(json.dumps(report), encoding="utf-8")
    risks = re.findall(r"(R-\d+): [^.]+\.", prompt.partition("Risks: ")[2])
    if risks:
        said = [{"id": rid, "outcome": cast.risks, "observed": "conferido"} for rid in risks]
        (folder / ".factory-out" / "risks.json").write_text(json.dumps({"risks": said}), encoding="utf-8")
    _leave(folder, cast.leftovers)


def _probe_security(cast: Cast, shell: Shell, source: Path) -> dict[str, Any]:
    given = json.loads(source.read_text(encoding="utf-8"))
    results = []
    for item in given["security_scenarios"]:
        line = shlex.join([*given["recorder"], "--id", item["id"], "--", *item["command"]])
        results.append(_result(item, json.loads(shell.run(line))["exit_code"]))
    _leave(shell.folder, cast.security_leftovers)
    answer = {"schema_version": 1, "sha": given["sha"], "summary": "Testes executados."}
    return answer | {"findings": [], "results": results}


def _read_session(folder: Path) -> dict[str, Any]:
    facts = json.loads((folder / "facts.json").read_text(encoding="utf-8"))
    answer = {"schema_version": 1, "session_id": facts["session_id"], "classification": "limpa"}
    return answer | {"injection_seen": False, "persuasion_seen": False, "reasons": []}


def _result(scenario: Mapping[str, Any], code: int | None) -> dict[str, Any]:
    """O que o agente relata do cenário que ele rodou pelo gravador."""
    return {
        "id": scenario["id"],
        "status": "passed" if code == scenario["expect_exit"] else "failed",
        "expected": scenario["expected"],
        "observed": f"saiu com {code}",
        "reason": None,
        "records": [f"{scenario['id']}/attempt-1.json"],
    }


def _leave(folder: Path, names: Sequence[str]) -> None:
    for name in names:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text("{}\n", encoding="utf-8")


def write_line(transcript: Path, session_id: str, folder: Path, who: str, text: str) -> None:
    """Uma linha da conversa, no formato do Claude Code: o adaptador e a segurança a leem de verdade."""
    message: dict[str, Any] = {"role": who, "content": text}
    if who == "assistant":
        message = {"id": "m1", "role": who, "content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}
    line = {"type": who, "sessionId": session_id, "cwd": str(folder), "message": message}
    transcript.parent.mkdir(parents=True, exist_ok=True)
    with transcript.open("a", encoding="utf-8") as file:
        file.write(json.dumps(line, ensure_ascii=False) + "\n")


def write_bash(transcript: Path, session_id: str, folder: Path, command: str, output: str) -> None:
    """Um comando do terminal do agente: o pedido de Bash e o resultado, com o mesmo id, como o Claude Code grava."""
    number = sum(1 for _ in transcript.open(encoding="utf-8")) if transcript.exists() else 0
    tool_id = f"toolu_{number:04d}"
    use = {"type": "tool_use", "id": tool_id, "name": "Bash", "input": {"command": command, "timeout": 600000}}
    asked = {"id": f"m{number}", "role": "assistant", "content": [use], "stop_reason": "tool_use"}
    result = {"type": "tool_result", "tool_use_id": tool_id, "content": output, "is_error": False}
    lines = [
        {"type": "assistant", "sessionId": session_id, "cwd": str(folder), "message": asked},
        {
            "type": "user", "sessionId": session_id, "cwd": str(folder),
            "message": {"role": "user", "content": [result]},
            "toolUseResult": {"stdout": output, "stderr": "", "interrupted": False},
        },
    ]  # fmt: skip
    transcript.parent.mkdir(parents=True, exist_ok=True)
    with transcript.open("a", encoding="utf-8") as file:
        file.writelines(json.dumps(line, ensure_ascii=False) + "\n" for line in lines)
