"""Projeto git descartável, conversas sintéticas e programas falsos. Nada aqui toca a conta da pessoa."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))  # security_samples também é usado fora do pytest

import security_samples as samples

from factory.contracts import (
    AgentChoice,
    AgentOutcome,
    AgentRole,
    CoverageReport,
    Finding,
    PermanentError,
    Run,
    RunState,
    Scenario,
    ScenarioKind,
    Severity,
    ShaPair,
    StepMeasurement,
    TokenUsage,
    TurnEnd,
    VerificationContext,
)
from factory.security import SecurityVerifier

RUN_ID = "r-20261212-7k3m9q"
BANDIT = (sys.executable, "-m", "bandit")
NOW = datetime(2026, 12, 12, 14, 0, tzinfo=UTC)
ASSETS = Path(__file__).parents[2]


class PlainRedactor:
    """Não esconde nada: assim o teste prova que o próprio módulo esconde."""

    def redact(self, text: str) -> str:
        return text

    def learn(self, text: str) -> None: ...


class FakeScanner:
    def __init__(self, findings: Sequence[Finding] = (), broken: bool = False) -> None:
        self.findings, self.broken, self.calls = findings, broken, 0

    def scan_commits(self, repo: Path, shas: ShaPair) -> Sequence[Finding]:
        self.calls += 1
        if self.broken:
            raise PermanentError("gitleaks não encontrado")
        return self.findings


def secret_finding(location: str, line: int) -> Finding:
    return Finding(Severity.BLOCKING, None, location, line, "regra aws", "commit abc1234", "0" * 64)


def outcome(step_id: str, session_id: str, **changes: object) -> AgentOutcome:
    measurement = StepMeasurement(
        "factory.measurement/1", step_id, AgentRole.DEVELOPER, None, 1, "claude-code", "opus", None, "high", None, None,
        TokenUsage(None, None, None, None), None,
    )  # fmt: skip
    base = AgentOutcome(
        step_id, step_id.split("/")[-1], session_id, TurnEnd.COMPLETED, None, None, None, None, (), (), measurement, ()
    )
    return replace(base, **changes)  # type: ignore[arg-type]


@dataclass
class Project:
    """Repositório com uma base e um head, e as conversas dos três agentes."""

    root: Path
    repo: Path
    base: str = ""
    head: str = ""
    changed: tuple[str, ...] = ()
    scenarios: tuple[Scenario, ...] = ()
    sessions: list[AgentOutcome] = field(default_factory=list)

    def git(self, *args: str) -> str:
        identity = ("-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false")
        command = ["git", "-C", str(self.repo), *identity, *args]
        return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files: Mapping[str, str | bytes]) -> str:
        for name, content in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content.encode() if isinstance(content, str) else content)
        self.git("add", "--all", "--force")
        self.git("commit", "--quiet", "--no-verify", "--allow-empty", "-m", "x")
        return self.git("rev-parse", "HEAD")

    def change(self, files: Mapping[str, str | bytes]) -> None:
        self.head = self.commit(files)
        self.changed = tuple(self.git("diff", "--name-only", f"{self.base}...{self.head}").splitlines())

    @property
    def shas(self) -> ShaPair:
        return ShaPair(self.head, self.base)

    def add_session(self, step: str, session: samples.Session, **changes: object) -> AgentOutcome:
        path = session.save(self.root / "transcripts")
        added = outcome(f"{RUN_ID}/{step}/1/1/main", session.session_id, transcript_path=path, **changes)
        self.sessions.append(added)
        return added

    def context(self, **changes: object) -> VerificationContext:
        run = Run(
            RUN_ID, "OWNER/REPO", self.repo, "003-x", RunState.VERIFYING, None, None, None, f"factory/{RUN_ID}", 12,
            self.shas, 1, 0, 0, 0, 0, NOW, NOW,
        )  # fmt: skip
        run_dir = self.root / "runs" / RUN_ID
        ctx = VerificationContext(
            run=run, shas=self.shas, attempt=1, choice=AgentChoice("claude-code", "opus", "medium"),
            frozen_dir=self.root / "frozen", input_dir=run_dir / "work" / "security-1-1", work_dir=self.repo,
            evidence_dir=run_dir / "evidence" / "1", scenarios=self.scenarios, scenarios_sha256="0" * 64,
            changed_paths=self.changed, coverage=CoverageReport(self.head, False, {}),
            ended_sessions=tuple(self.sessions), other_verifiers_ended=True, accepted_alerts=(),
        )  # fmt: skip
        return replace(ctx, **changes)  # type: ignore[arg-type]


@pytest.fixture
def project(tmp_path: Path) -> Project:
    repo = tmp_path / "repo"
    repo.mkdir()
    made = Project(tmp_path, repo)
    made.git("init", "--quiet", "--initial-branch=main")
    made.base = made.commit({"app/core.py": "def add(a, b):\n    return a + b\n", ".gitignore": ".factory-out/\n"})
    made.change({"app/core.py": "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"})
    return made


@pytest.fixture
def scenario() -> Scenario:
    return Scenario(
        "S-07", "AC-03", ScenarioKind.SECURITY, "Outro dono", "Pedir o item de outro.", "nega e sai com 3", 3
    )


def verifier(scanner: FakeScanner | None = None, bandit: Sequence[str] = BANDIT) -> SecurityVerifier:
    return SecurityVerifier(ASSETS, scanner or FakeScanner(), PlainRedactor(), bandit)
