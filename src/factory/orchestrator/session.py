"""O que toda etapa do executor usa: o run atual, transições, pedidos à pessoa e ações externas sem repetição."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

from factory.contracts import (
    ActionKey,
    ActionKind,
    ActionStatus,
    DecisionKind,
    DecisionStatus,
    Event,
    FactoryConfig,
    InvalidContractError,
    Lease,
    PendingDecision,
    PermanentError,
    Run,
    RunEvent,
    RunState,
    StaleShaError,
    Step,
    StepName,
    TeamBuild,
    TransientError,
    UnknownOutcomeError,
)
from factory.documents import load_factory_config, load_team_build
from factory.orchestrator.decide import GATES, OPTIONS, digest, gate_subject, limit_reached
from factory.orchestrator.folder import RunFolder
from factory.orchestrator.ports import Ports

SEARCH_WAITS_S: Final = (0, 2, 5)  # uma escrita sem resposta pode demorar a aparecer
MAX_CONTEXT: Final = 4000


class WaitingPerson(Exception):
    """O run parou à espera da pessoa. Quem estava trabalhando nele volta ao laço principal."""


class Session:
    def __init__(self, ports: Ports, lease: Lease) -> None:
        self.ports = ports
        self.lease = lease
        self.registry = ports.registry
        self.folder = RunFolder(ports.home, lease.run_id)
        self._checked_at: dict[str, int] = {}

    # ----------------------------------------------------------------------- leitura

    @property
    def run(self) -> Run:
        run = self.registry.get_run(self.lease.run_id)
        if run is None:
            raise InvalidContractError("o run não existe mais")
        return run

    @property
    def github_project(self) -> str:
        """OWNER/REPO, gravado pela conversa no rascunho: o developer-factory pode mudar o remoto do repositório."""
        name = self.folder.load("github")
        if not isinstance(name, str):
            raise PermanentError("o run não diz qual é o projeto no GitHub; encerre-o e comece a feature de novo")
        return name

    def frozen(self, run: Run) -> Path:
        if run.plan is None:
            raise InvalidContractError("o run não tem plano aprovado")
        return self.folder.root / "frozen" / str(run.plan.revision)

    def team(self, run: Run) -> TeamBuild:
        return load_team_build(self.frozen(run) / "team-build.md")

    def config(self) -> FactoryConfig:
        """O `factory.yml` da base, copiado antes de o developer-factory abrir."""
        return load_factory_config(self.folder.root / "base" / "factory.yml")

    def due(self, name: str, seconds: int) -> bool:
        """Espaça as leituras do GitHub. A primeira consulta sempre vale."""
        now = self.ports.clock.monotonic_ms()
        if name in self._checked_at and now - self._checked_at[name] < seconds * 1000:
            return False
        self._checked_at[name] = now
        return True

    def forget_checks(self) -> None:
        self._checked_at.clear()

    # ----------------------------------------------------------------------- escrita no registro

    def event(self, name: str, key: str, data: Mapping[str, object], step: Step | None = None) -> None:
        """`key` torna o id determinístico: repetir depois de uma queda não grava outro evento."""
        run_id = self.lease.run_id
        safe = {
            field: self.ports.redactor.redact(value) if isinstance(value, str) else value
            for field, value in data.items()
        }
        now = self.ports.clock.now()
        self.registry.add_event(
            self.lease, Event(f"{run_id}/{name}/{key}", run_id, step.step_id if step else None, name, safe, now)
        )

    def go(self, event: RunEvent, to: RunState, reason: str | None = None) -> None:
        self.registry.transition(self.lease, self.run.state, event, to, reason and self.ports.redactor.redact(reason))
        self.forget_checks()

    def ask(
        self, kind: DecisionKind, subject: str, title: str, context: str, event: RunEvent = RunEvent.PERSON_NEEDED
    ) -> None:
        """Abre a decisão e para o run. Nada segue até a resposta vir do form."""
        run = self.run
        asked = digest(kind.value, subject, run.updated_at.isoformat())  # cada ocorrência é uma pergunta nova
        self.folder.save("asked", {asked: subject})
        self.open_decision(kind, asked, title, context)
        self.go(event, RunState.WAITING_PERSON, f"person:{kind} {title}")
        raise WaitingPerson

    def open_decision(self, kind: DecisionKind, subject_sha256: str, title: str, context: str) -> None:
        redact = self.ports.redactor.redact
        decision = PendingDecision(
            decision_id=f"{self.lease.run_id}/{kind}/{subject_sha256[:12]}",
            run_id=self.lease.run_id,
            kind=kind,
            subject_sha256=subject_sha256,
            title=redact(title)[:300],
            context=redact(context)[:MAX_CONTEXT],
            options=OPTIONS[kind],
            status=DecisionStatus.OPEN,
            created_at=self.ports.clock.now(),
        )
        self.registry.open_decision(self.lease, decision)

    def open_gate(self, kind: DecisionKind, run: Run, title: str, context: str) -> None:
        if kind not in GATES or run.shas is None:
            raise InvalidContractError("gate sem par de SHAs")
        self.open_decision(kind, gate_subject(kind, run.shas), title, context)

    def check_limit(self, new_round: bool) -> None:
        """Antes de abrir agente e a cada volta do laço. O trabalho feito e os contadores continuam."""
        run = self.run
        reached = limit_reached(run, new_round)
        if reached is None or run.plan is None:
            return
        used = f"Rodadas usadas: {run.rounds_used} de {run.plan.limits.max_rounds + run.extra_rounds}. "
        used += f"Tempo de agente: {run.agent_ms // 60_000} min de "
        used += f"{run.plan.limits.max_agent_minutes + run.extra_agent_minutes}. "
        used += "Se continuar sem dizer quanto, a factory soma 1 rodada ou 60 min."
        what = "rodadas" if reached == "rounds" else "tempo de agente"
        self.ask(DecisionKind.LIMIT, reached, f"O run atingiu o limite de {what}", used)

    def handoff(self, text: str, fresh: bool = False, comment: str = "") -> None:
        """O próximo pedido ao developer-factory. Fica em disco antes da transição, para não se perder em uma queda."""
        redact = self.ports.redactor.redact
        self.folder.save("handoff", {"text": redact(text), "fresh": fresh, "comment": redact(comment)})

    # ----------------------------------------------------------------------- ações externas

    def perform(self, key: ActionKey, request: str, find: Callable[[], str | None], act: Callable[[], str]) -> str:
        """Intenção, procura, ação, resultado. Em qualquer ponto em que o processo morra, há um só efeito."""
        record = self.registry.begin_action(self.lease, key, digest(request))
        if record.status is ActionStatus.DONE:
            return record.external_id or ""
        found = find()
        if found is None:
            try:
                found = act()
            except UnknownOutcomeError:
                found = self._search(find)
            except (PermanentError, StaleShaError) as error:
                self.registry.finish_action(self.lease, key, ActionStatus.FAILED, None, str(error))
                raise
        self.registry.finish_action(self.lease, key, ActionStatus.DONE, found, None)
        return found

    def _search(self, find: Callable[[], str | None]) -> str:
        for wait in SEARCH_WAITS_S:
            self.ports.clock.sleep(wait)
            found = find()
            if found is not None:
                return found
        raise TransientError("a ação não foi confirmada, e o efeito não apareceu")

    def key(self, step: StepName, sha: str, kind: ActionKind, item: str = "", round_no: int | None = None) -> ActionKey:
        return ActionKey(self.lease.run_id, step, self.run.round_no if round_no is None else round_no, sha, kind, item)
