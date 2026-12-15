"""Liga as peças. É o único lugar que cria adaptadores; todos os outros módulos os recebem prontos."""

from __future__ import annotations

import logging
import os
import shutil
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from factory.adapters import ClaudeCodeHarness, LangfuseHistory, OrcaCli, SystemClock
from factory.contracts import Clock, DependencyGuard, Harness, Packages, PermanentError, Redactor, StepName
from factory.guards import TextRedactor
from factory.registry import open_agent_registry, open_executor_registry, open_person_registry

if TYPE_CHECKING:
    from factory.orchestrator import Ports


def own_command(name: str) -> tuple[str, ...]:
    """Como a factory chama a si mesma. Com `-I`, o Python ignora a pasta atual e PYTHONPATH.

    Sem isso, um arquivo `yaml.py` escrito por um agente rodaria fora da proteção.
    """
    return (sys.executable, "-I", "-m", "factory.cli", name)


def langfuse_keys(home: Path) -> Path:
    return home / "secrets" / "langfuse.env"


def learn_secrets(env_file: Path, assets: Path, redactor: Redactor) -> None:
    """Tudo o que não veio pronto no modelo foi gerado neste Mac, e é segredo."""
    if not env_file.is_file():
        return
    template = (assets / "infra" / "langfuse" / ".env.example").read_text(encoding="utf-8").splitlines()
    for row in env_file.read_text(encoding="utf-8").splitlines():
        value = row.partition("=")[2].strip().strip("\"'")
        if value and row not in template and not row.startswith("#"):
            redactor.learn(value)


@dataclass(frozen=True)
class Common:
    """O que a conversa e o executor usam igual."""

    clock: SystemClock
    redactor: TextRedactor
    history: LangfuseHistory


def common(home: Path, assets: Path) -> Common:
    clock, redactor = SystemClock(), TextRedactor()
    learn_secrets(langfuse_keys(home), assets, redactor)
    return Common(clock, redactor, LangfuseHistory(langfuse_keys(home), redactor, clock))


def _harnesses(home: Path, assets: Path, redactor: Redactor) -> Mapping[str, Harness]:
    claude = ClaudeCodeHarness(home, assets, own_command("mcp-agent"), redactor)
    return {claude.name: claude}


def orca_cli() -> OrcaCli:
    """O `orca` do PATH vale, como no diagnóstico. Sem ele, fica o que vem dentro do aplicativo."""
    found = shutil.which("orca")
    return OrcaCli(Path(found) if found else None)


# --------------------------------------------------------------------------- servidores


def serve_conversation(home: Path, assets: Path) -> None:
    from factory.git import GitWorkspace
    from factory.guards import LockfileGuard
    from factory.mcp_server import serve_person, serve_refusal
    from factory.orchestrator import ProcessLauncher
    from factory.setup import FactorySetup
    from factory.setup.langfuse import LocalHistory

    parts, workspace = common(home, assets), GitWorkspace()
    try:
        registry = open_person_registry(home, parts.clock)
    except PermanentError as error:  # registro de outra versão: a pessoa lê o motivo na conversa, e não um erro técnico
        serve_refusal(error)
        return
    serve_person(
        home=home,
        assets=assets,
        registry=registry,
        launcher=ProcessLauncher(home, own_command("executor"), parts.clock),
        harnesses=_harnesses(home, assets, parts.redactor),
        orca=orca_cli(),
        history=parts.history,
        setup=FactorySetup(home, assets, workspace, parts.clock),
        workspace=workspace,
        clock=parts.clock,
        packages=_packages(LockfileGuard(assets / "defaults" / "access.yml", parts.clock), parts.clock),
        history_setup=LocalHistory(home, assets, lambda keys: learn_secrets(keys, assets, parts.redactor)),
    )


def serve_step(home: Path, assets: Path, step_id: str) -> None:
    from factory.mcp_server import serve_agent

    parts = common(home, assets)
    registry = open_agent_registry(home, step_id, parts.clock)  # recusa etapa desconhecida
    run = open_executor_registry(home, parts.clock).get_run(step_id.split("/")[0])
    if run is None:
        raise PermanentError(f"run desconhecido: {step_id}")
    serve_agent(registry, parts.history, run.project_id)


# --------------------------------------------------------------------------- executor


def executor_ports(home: Path, assets: Path) -> Ports:
    from factory.git import GitWorkspace
    from factory.guards import GitleaksScanner, LockfileGuard, access_rule
    from factory.orchestrator import Ports
    from factory.security import SecurityVerifier
    from factory.setup import gitleaks_path
    from factory.verify import ReviewVerifier, TestVerifier

    parts = common(home, assets)
    redactor = parts.redactor
    secrets = GitleaksScanner(gitleaks_path(home), assets / "defaults" / "gitleaks.toml")
    policy = assets / "defaults" / "access.yml"
    return Ports(
        home=home,
        assets=assets,
        registry=open_executor_registry(home, parts.clock),
        harnesses=_harnesses(home, assets, redactor),
        orca=orca_cli(),
        workspace=GitWorkspace(),
        history=parts.history,
        clock=parts.clock,
        verifiers={
            StepName.REVIEW: ReviewVerifier(assets, redactor),
            # Com o git padrão dele, que desconsidera a sobra de instalação e de teste. O GitWorkspace não desconsidera.
            StepName.TEST: TestVerifier(assets, redactor),
            StepName.SECURITY: SecurityVerifier(assets, secrets, redactor, (sys.executable, "-m", "bandit")),
        },
        packages=_packages(LockfileGuard(policy, parts.clock), parts.clock),
        secrets=secrets,
        redactor=redactor,
        access_rule=access_rule(policy),
    )


def conduct_run(home: Path, assets: Path, run_id: str) -> None:
    """Roda separado da conversa. O que aconteceu fica em `runs/<run_id>/logs/executor.log`."""
    from factory import orchestrator

    ports = executor_ports(home, assets)
    if ports.registry.get_run(run_id) is None:
        raise PermanentError(f"run desconhecido: {run_id}")
    log = _open_log(home / "runs" / run_id / "logs" / "executor.log", ports.redactor)
    log.info("executor aberto, processo %s", os.getpid())
    try:
        orchestrator.run_executor(ports, run_id)
    except Exception as error:
        log.exception("o executor parou")
        raise PermanentError(ports.redactor.redact(f"o executor parou: {error}")) from error
    log.info("executor encerrado")


def _packages(lockfiles: DependencyGuard, clock: Clock) -> Packages:
    from factory.guards.packages import UV_LOCK, PackageGuard

    class Guard(PackageGuard):
        def lockfile(self, program: str) -> str | None:
            """Só o uv tem a regra que confere o arquivo inteiro: o reviewer-factory não o recebe."""
            return UV_LOCK if program == "uv" else None

    return Guard(lockfiles, clock)


class _Hidden(logging.Formatter):
    def __init__(self, redactor: Redactor) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self._redactor = redactor

    def format(self, record: logging.LogRecord) -> str:
        return self._redactor.redact(super().format(record))


def _open_log(path: Path, redactor: Redactor) -> logging.Logger:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600))
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(_Hidden(redactor))
    log = logging.getLogger("factory")
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    return log
