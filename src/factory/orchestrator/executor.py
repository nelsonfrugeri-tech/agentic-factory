"""O laço do executor: lê o registro e o mundo, faz a próxima ação que falta e repete."""

from __future__ import annotations

import logging
from typing import Final

from factory.assets import kit_warning
from factory.contracts import (
    TERMINAL_STATES,
    DecisionKind,
    InvalidContractError,
    LeaseBusyError,
    LeaseLostError,
    PermanentError,
    Run,
    RunEvent,
    RunState,
    StaleShaError,
    StepMeasurement,
    TransientError,
    UnknownOutcomeError,
)
from factory.orchestrator.agents import NAMES_BY_STATE, Agents
from factory.orchestrator.answers import Answers
from factory.orchestrator.auxiliary import Auxiliary
from factory.orchestrator.build import Build
from factory.orchestrator.checking import Checking
from factory.orchestrator.consult import Consult
from factory.orchestrator.critique import Critique
from factory.orchestrator.decide import time_kind
from factory.orchestrator.gates import Gates
from factory.orchestrator.ports import Ports
from factory.orchestrator.session import Session, WaitingPerson
from factory.orchestrator.timekeeper import Timekeeper
from factory.orchestrator.verify import Verify

_LOG = logging.getLogger(__name__)

CYCLE_S: Final = 5  # agentes, respostas e limites; a base e a branch são lidas a cada 30 s
PATIENCE_MS: Final = 180_000
BACK_CHECK_S: Final = 30
QUOTA_WAIT_S: Final = 900
PACKAGES_WAIT_S: Final = 300
EXPORT_BATCH: Final = 100
EXPORT_RETRY_S: Final = 60


def run_executor(ports: Ports, run_id: str) -> None:
    """Conduz o run até o fim, ou até ele voltar a rascunho. Se já há um executor vivo, sai sem fazer nada."""
    try:
        lease = ports.registry.acquire(run_id)
    except LeaseBusyError:
        return
    try:
        Executor(Session(ports, lease)).run()
    except LeaseLostError:
        _LOG.warning("outro executor assumiu o run %s", run_id)
    finally:
        ports.registry.release(lease)


class Executor:
    def __init__(self, session: Session) -> None:
        self.s = session
        self.agents = Agents(session)
        self.consult = Consult(session, self.agents)
        self.build = Build(session, self.agents, self.consult)
        self.auxiliary = Auxiliary(session, self.agents)
        self.checking = Checking(session, self.build)
        self.verify = Verify(session, self.agents, self.auxiliary, self.consult)
        self.gates = Gates(session, self.checking, self.auxiliary)
        self.answers = Answers(session, self.gates, self.auxiliary)
        self.time = Timekeeper(session)
        self.critique = Critique(session, self.agents)
        self._failing_since: int | None = None
        self._export_after = 0
        self._measured: set[str] = set()

    def run(self) -> None:
        while True:
            self.answers.take()  # um erro aqui encerra o processo: a caixa de entrada volta na próxima vez
            run = self.s.run
            if run.state is RunState.DRAFT and self._criticize(run):
                continue
            if run.state is RunState.DRAFT or run.state in TERMINAL_STATES:
                self._leave(run)
                return
            moved = self._step(run)
            now = self.s.run
            kind = time_kind(now.state, self.agents.working)
            self._export()
            if moved:
                self.time.tick(kind)
            else:
                self.time.wait(CYCLE_S, kind)

    def _criticize(self, run: Run) -> bool:
        """A crítica da spec no rascunho. Falha passageira espera; o resto vira crítica falha, e nunca aprovação."""
        try:
            self.agents.tidy(run)
            pending = self.critique.advance(run)
        except (TransientError, UnknownOutcomeError) as error:
            _LOG.warning("a crítica da spec espera: %s", error)
            pending = True
        except LeaseLostError:
            raise
        except Exception:
            _LOG.exception("a crítica da spec falhou no run %s", run.run_id)
            self.critique.give_up("erro interno da factory; o log do executor tem os detalhes")
            return bool(self.critique.pending())
        if pending:
            self.time.wait(CYCLE_S, time_kind(run.state, self.agents.working))
        return pending

    def _leave(self, run: Run) -> None:
        self.time.tick(time_kind(run.state, False))
        if run.state in TERMINAL_STATES:
            self.auxiliary.close(run)
            self.s.tools.clean(run.run_id)  # caches e dependências baixadas são do run, e ele acabou
        else:
            self._tidy(run)
        self._export_after = 0
        self._export()

    def _step(self, run: Run) -> bool:
        """Faz uma ação. Todo erro previsto vira espera, pausa ou pergunta à pessoa: nunca vira aprovação."""
        try:
            moved = self._advance(run)
        except WaitingPerson:
            moved = True
        except (TransientError, UnknownOutcomeError) as error:
            return self._trouble(error)
        except StaleShaError:
            self.s.forget_checks()  # o mundo mudou: a próxima volta lê de novo
            return False
        except LeaseLostError:
            raise
        except (PermanentError, InvalidContractError) as error:
            problem, altered = str(error), kit_warning(self.s.ports.assets)
            if altered is not None and altered != problem:  # a causa provável, com o comando que resolve
                problem = f"{problem}\n{altered}"
            self._unforeseen(problem)
            return True
        except Exception as error:
            _LOG.exception("erro inesperado no run %s", run.run_id)
            self._unforeseen(f"erro interno da factory ({type(error).__name__}); o log do executor tem os detalhes")
            return True
        self._failing_since = None
        return moved

    def _advance(self, run: Run) -> bool:
        if run.state in NAMES_BY_STATE or self.s.due("tidy", BACK_CHECK_S):
            self._tidy(run)
        if run.state is RunState.PAUSED:
            return self._back(run)
        if run.state in (RunState.BUILDING, RunState.VERIFYING):
            self.s.check_limit(new_round=False)
        match run.state:
            case RunState.BUILDING:
                return self.build.advance(run)
            case RunState.CHECKING:
                return self.checking.advance(run)
            case RunState.VERIFYING:
                return self.checking.moved(run) or self.verify.advance(run)
            case RunState.REVIEW_GATE | RunState.UAT_GATE:
                return self.gates.advance(run)
        return False

    def _tidy(self, run: Run) -> None:
        try:
            self.agents.tidy(run)
        except TransientError, UnknownOutcomeError:
            if run.state in NAMES_BY_STATE:
                raise
            _LOG.warning("o Orca não respondeu; os terminais serão conferidos depois")

    # ----------------------------------------------------------------------- falhas e pausas

    def _trouble(self, error: Exception) -> bool:
        """Orca fechado pausa na hora. O resto é repetido por um tempo antes de pausar."""
        _LOG.warning("falha temporária: %s", error)
        run = self.s.run
        if run.state in (RunState.PAUSED, RunState.WAITING_PERSON):
            return False
        now = self.s.ports.clock.monotonic_ms()
        self._failing_since = self._failing_since if self._failing_since is not None else now
        if run.state in NAMES_BY_STATE and not self.s.ports.orca.available():
            self._pause("dependency:orca O Orca está fechado. Abra o Orca e o run volta sozinho.")
            return True
        if now - self._failing_since >= PATIENCE_MS:
            self._pause("dependency:orca O Orca ou o Git não responde. O run volta sozinho.")
            return True
        return False

    def _pause(self, reason: str) -> None:
        self._failing_since = None
        self.s.go(RunEvent.DEPENDENCY_DOWN, RunState.PAUSED, reason)

    def _back(self, run: Run) -> bool:
        """Só a dependência volta sozinha. Pausa da pessoa ou do advisor-factory espera a pessoa."""
        cause = (run.state_reason or "").split(" ", 1)[0]
        if not cause.startswith("dependency:") or not self.s.due("back", BACK_CHECK_S):
            return False
        paused_s = (self.s.ports.clock.now() - run.updated_at).total_seconds()
        waits = {"dependency:quota": QUOTA_WAIT_S, "dependency:packages": PACKAGES_WAIT_S}
        ready = paused_s >= waits[cause] if cause in waits else self.s.ports.orca.available()
        if ready:
            self.s.go(RunEvent.DEPENDENCY_BACK, run.resume_state or RunState.BUILDING)
        return ready

    def _unforeseen(self, problem: str) -> None:
        run = self.s.run
        if run.state in (RunState.PAUSED, RunState.WAITING_PERSON):
            raise PermanentError(problem)
        try:
            title = f"Algo não previsto aconteceu na etapa {run.state}"
            self.s.ask(DecisionKind.UNFORESEEN, f"{run.state}\n{problem}", title, problem)
        except WaitingPerson:
            return

    # ----------------------------------------------------------------------- histórico

    def _export(self) -> None:
        """O histórico nunca atrasa o run: sem resposta, a fila fica no registro e é tentada depois."""
        now = self.s.ports.clock.monotonic_ms()
        if now < self._export_after:
            return
        events = self.s.registry.unexported_events(EXPORT_BATCH)
        if not events:
            return
        ended = {event.step_id for event in events if event.name == "agent_ended" and event.step_id}
        measured: list[StepMeasurement] = []
        for run_id in {event.run_id for event in events if event.step_id in ended}:
            measured += [item for item in self.s.registry.measurements(run_id) if item.step_id in ended]
        if self.s.ports.history.export(events, measured):
            self.s.registry.mark_exported([event.event_id for event in events])
        else:
            self._export_after = now + EXPORT_RETRY_S * 1000
