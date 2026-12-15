"""Mundo falso e determinístico para os testes dos verificadores. Só pasta temporária e git local descartável."""

from __future__ import annotations

import hashlib
import json
import shlex
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from factory.assets import assets_dir
from factory.contracts import (
    AgentChoice,
    AgentOutcome,
    AgentRole,
    Run,
    RunState,
    Scenario,
    ScenarioKind,
    ShaPair,
    ShellRun,
    StepMeasurement,
    StepName,
    TokenUsage,
    TurnEnd,
    VerificationContext,
)
from factory.documents.commands import recorder_python

HEAD = "3f1c9a7e5b2d4f6081a3c5e7092b4d6f8e1a3c5b"
BASE = "0a1b2c3d4e5f60718293a4b5c6d7e8f901234567"
OTHER = "b" * 40
RUN_ID = "r-20261212-7k3m9q"
NOW = datetime(2026, 12, 12, 14, 0, tzinfo=UTC)
CHANGED = ("src/app/runs.py", "tests/test_runs.py")

SCENARIOS = (
    Scenario(
        "S-01",
        "AC-01",
        ScenarioKind.ACCEPTANCE,
        "Lista",
        "pedir a lista",
        "mostra 3 runs",
        0,
        (),
        True,
        ("app", "runs"),
    ),
    Scenario(
        "S-02", "AC-02", ScenarioKind.ACCEPTANCE, "Recusa", "pedir lista vazia", "sai com 2", 2, ("S-01",), False, ()
    ),
    Scenario("S-03", "AC-03", ScenarioKind.SECURITY, "Sem segredo", "ler o log", "nenhum segredo", 0, (), False, ()),
)


class FakeRedactor:
    """Esconde o valor SECRET-<letras>. Idempotente."""

    def redact(self, text: str) -> str:
        import re

        return re.sub(r"SECRET-[A-Za-z0-9]+", "[REDACTED]", text)

    def learn(self, text: str) -> None:
        return None


class FakeGit:
    def __init__(self, head: str = HEAD, clean: bool = True) -> None:
        self.head_value, self.clean = head, clean
        self.ignored: list[tuple[Path, list[str]]] = []

    def head(self, worktree: Path) -> str:
        return self.head_value

    def is_clean(self, worktree: Path, ignore: Any) -> bool:
        self.ignored.append((worktree, list(ignore)))
        return self.clean


def measurement(step_id: str) -> StepMeasurement:
    return StepMeasurement(
        "factory.measurement/1", step_id, AgentRole.REVIEWER, None, 1, "claude-code", "sonnet", None, "high",
        None, None, TokenUsage(None, None, None, None), None,
    )  # fmt: skip


@dataclass
class World:
    root: Path
    attempt: int = 1
    scenarios: tuple[Scenario, ...] = SCENARIOS

    @property
    def snapshot(self) -> Path:
        return self.root / "work"

    @property
    def frozen(self) -> Path:
        return self.root / "frozen"

    @property
    def input(self) -> Path:
        return self.root / "input"

    @property
    def evidence(self) -> Path:
        return self.root / "evidence"

    @property
    def scenarios_bytes(self) -> bytes:
        return self.frozen.joinpath("scenarios.json").read_bytes()

    def build(self) -> World:
        for d in (self.snapshot / "files" / "src/app", self.snapshot / "files" / "tests", self.frozen, self.evidence):
            d.mkdir(parents=True, exist_ok=True)
        (self.snapshot / "pr.diff").write_text("--- a/src/app/runs.py\n+++ b/src/app/runs.py\n+x = 1\n")
        (self.snapshot / "files/src/app/runs.py").write_text("def runs():\n    return []\n")
        (self.snapshot / "files/tests/test_runs.py").write_text("def test_runs():\n    assert True\n")
        (self.frozen / "spec.md").write_text("# Spec\n- AC-01: lista os runs.\n- AC-02: recusa lista vazia.\n")
        rows = [
            {"id": s.id, "criterion": s.criterion, "kind": s.kind.value, "title": s.title, "steps": s.steps,
             "expected": s.expected, "expect_exit": s.expect_exit, "depends_on": list(s.depends_on),
             "main": s.main, "command": list(s.command)}
            for s in self.scenarios
        ]  # fmt: skip
        (self.frozen / "scenarios.json").write_text(json.dumps({"scenarios": rows}, indent=2))
        return self

    def ctx(self, **changes: Any) -> VerificationContext:
        run = Run(
            RUN_ID, "p-1", self.root, "003-listar-runs", "listar os runs", "main", RunState.VERIFYING, None, None, None,
            f"factory/{RUN_ID}", ShaPair(HEAD, BASE), 1, 0, 0, 0, 0, NOW, NOW,
        )  # fmt: skip
        base = VerificationContext(
            run=run,
            shas=ShaPair(HEAD, BASE),
            attempt=self.attempt,
            choice=AgentChoice("claude-code", "sonnet", "high"),
            frozen_dir=self.frozen,
            input_dir=self.input,
            work_dir=self.snapshot,
            evidence_dir=self.evidence,
            scenarios=self.scenarios,
            scenarios_sha256=hashlib.sha256(self.scenarios_bytes).hexdigest(),
            changed_paths=CHANGED,
            ended_sessions=(),
            other_verifiers_ended=False,
            accepted_alerts=(),
        )
        return replace(base, **changes)

    def step_id(self, name: StepName, run_id: str = RUN_ID) -> str:
        return f"{run_id}/{name.value}/1/{self.attempt}/main"

    def outcome(self, name: StepName, output: Any = None, **changes: Any) -> AgentOutcome:
        step_id = changes.pop("step_id", self.step_id(name))
        base = AgentOutcome(
            step_id, "main", "s", TurnEnd.COMPLETED, output, None, None, None, (), (), measurement(step_id), ()
        )  # fmt: skip
        return replace(base, **changes)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def write_attempt(
    out: Path,
    sid: str,
    n: int,
    *,
    sha: str = HEAD,
    exit_code: int | None = 0,
    timed_out: bool = False,
    stdout: str = "ok\n",
    command: tuple[str, ...] = ("app", "runs"),
) -> str:
    """Grava um registro no formato do `record_scenario.py` da skill acceptance-testing. Devolve o caminho relativo."""
    folder = out / sid
    folder.mkdir(parents=True, exist_ok=True)
    streams: dict[str, Any] = {}
    for name, text in (("stdout", stdout), ("stderr", "")):
        (folder / f"{name}-{n}.log").write_text(text)
        streams[name] = {
            "excerpt": text, "excerpt_truncated": False, "path": f"{sid}/{name}-{n}.log",
            "sha256": sha256_text(text), "chars": len(text),
        }  # fmt: skip
    record = {
        "schema": 1, "scenario_id": sid, "attempt": n, "sha": sha, "command": list(command), "cwd": str(out.parent),
        "started_at": "2026-12-12T14:05:00.000+00:00", "ended_at": "2026-12-12T14:05:01.200+00:00", "duration_s": 1.2,
        "exit_code": exit_code, "timed_out": timed_out, "spawn_error": None, "capture_truncated": False,
        **streams, "artifacts": [], "redactions": 0,
    }  # fmt: skip
    (folder / f"attempt-{n}.json").write_text(json.dumps(record, indent=2))
    return f"{sid}/attempt-{n}.json"


def result(sid: str, status: str, expected: str, records: list[str], **changes: Any) -> dict[str, Any]:
    base = {"id": sid, "status": status, "expected": expected, "observed": "3 linhas, saída 0", "reason": None,
            "records": records}  # fmt: skip
    return {**base, **changes}


CMD_TEST = Scenario(
    "CMD-test-1",
    "test",
    ScenarioKind.COMMAND,
    "comando confirmado",
    "rodar",
    "sai com 0",
    0,
    (),
    False,
    ("app", "test"),
)


def recorder_line(sid: str, command: Sequence[str]) -> str:
    """A linha que o prompt do tester-factory manda rodar, como o harness a grava."""
    recorder = assets_dir() / "team-factory/skills/acceptance-testing/scripts/record_scenario.py"
    return shlex.join([recorder_python(), str(recorder), "--id", sid, "--out-dir", ".factory-out", "--", *command])


def conversation(out: Path) -> tuple[ShellRun, ...]:
    """O que a conversa gravada mostraria se cada registro em disco tivesse sido feito pelo gravador."""
    runs = []
    for path in sorted(out.glob("*/attempt-*.json")):
        data = json.loads(path.read_text())
        answer = {"record": str(path), "exit_code": data["exit_code"], "timed_out": data["timed_out"],
                  "attempt": data["attempt"]}  # fmt: skip
        runs.append(ShellRun(recorder_line(data["scenario_id"], data["command"]), json.dumps(answer), False))
    return tuple(runs)


class OutWorld:
    """Worktree do tester-factory com `.factory-out/` completo e aprovado: S-01, S-02 e o comando de teste passaram."""

    def __init__(self, world: World, sha: str = HEAD) -> None:
        self.world = world
        self.sha = sha
        self.wt = world.root / "wt"
        self.out = self.wt / ".factory-out"
        self.out.mkdir(parents=True, exist_ok=True)
        s1, s2 = SCENARIOS[0], SCENARIOS[1]
        self.report: dict[str, Any] = {
            "sha": sha,
            "scenarios_sha256": hashlib.sha256(world.scenarios_bytes).hexdigest(),
            "contract_gaps": [],
            "results": [
                result("S-01", "passed", s1.expected, [write_attempt(self.out, "S-01", 1, sha=sha, exit_code=0)]),
                result("S-02", "passed", s2.expected, [write_attempt(self.out, "S-02", 1, sha=sha, exit_code=2)]),
            ],
        }  # fmt: skip
        write_attempt(self.out, "CMD-test-1", 1, sha=sha, command=CMD_TEST.command)

    def runs(self) -> tuple[ShellRun, ...]:
        return conversation(self.out)

    def save(self) -> None:
        (self.out / "report.json").write_text(json.dumps(self.report, indent=2))

    def ctx(self, **changes: Any) -> VerificationContext:
        return self.world.ctx(work_dir=self.wt, **({"commands": (CMD_TEST,)} | changes))
