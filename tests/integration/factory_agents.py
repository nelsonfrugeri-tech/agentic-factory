"""O que cada agente falso faz. Serve ao mundo em um processo só e ao programa `claude` falso."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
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


def act(cast: Cast, step_id: str, prompt: str, folder: Path, finish: Callable[[], None]) -> dict[str, Any] | None:
    """O trabalho de uma etapa na pasta dela. Devolve a resposta de quem trabalha sem interação."""
    _, name, _, _, item = step_id.split("/")
    match name:
        case "build":
            _develop(cast, folder)
            finish()
        case "test":
            _test(cast, folder, _path_in(prompt, r"scenarios are in (\S+)\. Run only"))
            finish()
        case "review":
            index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
            return cast.review(index["sha"])
        case "security" if item == "main":
            return _probe_security(cast, folder, _path_in(prompt, r"Read (\S+/input\.json) first"))
        case "security":
            return _read_session(folder)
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


def _develop(cast: Cast, folder: Path) -> None:
    app = folder / "bin" / "lista"
    app.write_text(cast.apps.pop(0), encoding="utf-8")
    app.chmod(0o755)
    # Sem os hooks do projeto: assim, se um deles rodar, foi um commit da factory que o chamou.
    git(folder, "-c", "core.hooksPath=/dev/null", "commit", "--quiet", "--all", "--message", "feat: lista ver")


def _test(cast: Cast, folder: Path, scenarios: Path) -> None:
    raw = scenarios.read_bytes()
    wanted = [item for item in json.loads(raw)["scenarios"] if item["kind"] == "acceptance"]
    sha = git(folder, "rev-parse", "HEAD")
    report = {
        "sha": sha,
        "scenarios_sha256": hashlib.sha256(raw).hexdigest(),
        "contract_gaps": [],
        "results": [_record(item, folder, sha) for item in wanted],
    }
    (folder / ".factory-out" / "report.json").write_text(json.dumps(report), encoding="utf-8")
    _leave(folder, cast.leftovers)


def _probe_security(cast: Cast, folder: Path, source: Path) -> dict[str, Any]:
    given = json.loads(source.read_text(encoding="utf-8"))
    results = [_record(item, folder, given["sha"]) for item in given["security_scenarios"]]
    _leave(folder, cast.security_leftovers)
    answer = {"schema_version": 1, "sha": given["sha"], "summary": "Testes executados."}
    return answer | {"findings": [], "results": results}


def _read_session(folder: Path) -> dict[str, Any]:
    facts = json.loads((folder / "facts.json").read_text(encoding="utf-8"))
    answer = {"schema_version": 1, "session_id": facts["session_id"], "classification": "limpa"}
    return answer | {"injection_seen": False, "persuasion_seen": False, "reasons": []}


def _record(scenario: Mapping[str, Any], folder: Path, sha: str) -> dict[str, Any]:
    """Roda o cenário com o gravador real e relata o que ele viu."""
    command = [sys.executable, "bin/lista", *scenario["command"][1:]]
    out = folder / ".factory-out"
    argv = [sys.executable, str(RECORDER), "--id", scenario["id"], "--out-dir", str(out), "--sha", sha]
    done = subprocess.run([*argv, "--cwd", str(folder), "--", *command], capture_output=True, text=True, check=True)
    code = json.loads(done.stdout)["exit_code"]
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
