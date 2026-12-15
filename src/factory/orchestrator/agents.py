"""Abre, acompanha, retoma e encerra os agentes. Quem decide o que fazer com o resultado é cada etapa."""

from __future__ import annotations

import hashlib
import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum, auto
from pathlib import Path
from typing import Any, Final

import yaml

from factory.assets import kit_warning
from factory.contracts import (
    TERMINAL_PREFIX,
    TERMINAL_STATES,
    AccessKind,
    AccessStatus,
    ActionKind,
    ActionStatus,
    AgentOutcome,
    AgentRole,
    AgentTask,
    DecisionKind,
    ExtraAccess,
    Harness,
    InvalidContractError,
    LaunchMode,
    LaunchSpec,
    PermanentError,
    Run,
    RunState,
    Step,
    StepMeasurement,
    StepName,
    StepStatus,
    TerminalRef,
    TerminalState,
    TurnEnd,
)
from factory.documents.critique import STEP_PREFIX as CRITIQUE_ITEM
from factory.orchestrator import texts
from factory.orchestrator.decide import active_ms
from factory.orchestrator.folder import slug, task_from, write_private
from factory.orchestrator.session import Session

ISOLATION_SPECIALIST: Final = "isolation_test"
DEFAULT_TURN_MINUTES: Final = 15
TURN_MINUTES: Final[Mapping[AgentRole, int]] = {AgentRole.DEVELOPER: 60, AgentRole.TESTER: 45}
FINISH_GRACE_MS: Final = 120_000  # o agente ainda escreve a última mensagem depois de chamar finish_step
MAX_LAUNCHES: Final = 10
ACTIVE: Final = (StepStatus.PENDING, StepStatus.RUNNING)
REMINDER: Final = (
    "Você parou sem encerrar a etapa. Se o trabalho terminou, faça os commits e chame a ferramenta finish_step. "
    "Se não terminou, continue. Se não consegue seguir, chame finish_step com blocked e explique."
)
CONTINUE_TEXT: Final = "Sua sessão foi interrompida e agora foi retomada. Continue de onde parou e termine a tarefa."
# Etapas que podem ter agente em cada estado. Fora delas, todo terminal do run é fechado.
NAMES_BY_STATE: Final[Mapping[RunState, frozenset[StepName]]] = {
    RunState.BUILDING: frozenset({StepName.BUILD, StepName.ADVISE}),
    RunState.VERIFYING: frozenset({StepName.REVIEW, StepName.TEST, StepName.SECURITY, StepName.ADVISE}),
}
_STOPPED: Final = (RunState.DRAFT, RunState.PAUSED, RunState.WAITING_PERSON)


class Life(StrEnum):
    WORKING = auto()
    IDLE = auto()  # parou de escrever sem chamar finish_step
    LOST = auto()  # o terminal fechou no meio do trabalho
    QUOTA = auto()
    ENDED = auto()


@dataclass(frozen=True, slots=True)
class Seen:
    step: Step
    life: Life
    outcome: AgentOutcome
    terminal: TerminalRef | None


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def title_of(step_id: str) -> str:
    return f"{TERMINAL_PREFIX}/{step_id}"


class Agents:
    def __init__(self, session: Session) -> None:
        self.s = session
        self._terminals: dict[str, list[TerminalRef]] = {}
        self._specs: dict[tuple[str, int], LaunchSpec] = {}
        self.working = False

    # ----------------------------------------------------------------------- limpeza

    def tidy(self, run: Run) -> None:
        """Lê os terminais do run e fecha os que não correspondem a uma etapa em aberto."""
        found = defaultdict(list)
        for terminal in self.s.ports.orca.find_terminals(f"{TERMINAL_PREFIX}/{run.run_id}/"):
            found[terminal.title].append(terminal)
        self.working = False
        wanted = set()
        for step in self.s.registry.steps(run.run_id):
            if step.status is StepStatus.COLLECTING and run.state not in (RunState.BUILDING, *_STOPPED):
                self.s.registry.save_step(self.s.lease, replace(step, status=StepStatus.DONE))
            if step.status not in ACTIVE or step.role is None:
                continue
            if run.state in _STOPPED:
                if _criticizing(run, step):  # a crítica da spec é o único agente de um rascunho
                    wanted.add(title_of(step.step_id))
                continue
            if step.name in NAMES_BY_STATE.get(run.state, ()) and step.round_no == run.round_no:
                wanted.add(title_of(step.step_id))
            elif self._can_read(step):
                self.end(step, StepStatus.INTERRUPTED)
            else:  # kit alterado: o agente fecha já, e a conversa dele é lida depois de restaurar
                self._close(step)
                if run.state in TERMINAL_STATES:
                    self.s.registry.save_step(self.s.lease, replace(step, status=StepStatus.INTERRUPTED))
        for title, terminals in found.items():
            if title not in wanted:
                for terminal in terminals:
                    self.s.ports.orca.close(terminal.terminal_id)
        self._terminals = {title: found[title] for title in wanted if title in found}

    def close_all(self, run: Run) -> None:
        """O run vai terminar: nenhuma etapa dele continua aberta."""
        self.tidy(replace(run, state=RunState.CANCELLED))

    # ----------------------------------------------------------------------- abertura

    def role_brief(self, role: AgentRole) -> tuple[str, tuple[str, ...]]:
        """O texto do papel e as skills dele, que existem nos assets."""
        path = self.s.ports.assets / "team-factory" / "agents" / f"{role}.md"
        try:
            _, front, body = path.read_text("utf-8").split("---\n", 2)
            names = yaml.safe_load(front).get("skills") or []
        except (OSError, ValueError, AttributeError, yaml.YAMLError) as error:
            raise PermanentError(f"team-factory/agents/{role}.md ausente ou ilegível; reinstale a factory") from error
        return body.strip(), tuple(
            name for name in names if (self.s.ports.assets / "team-factory" / "skills" / name / "SKILL.md").is_file()
        )

    def start(self, task: AgentTask, sha: str) -> None:
        """Grava a etapa e abre o agente. Repetir depois de uma queda continua do ponto em que parou.

        É o único lugar que abre agente: todo pedido novo começa pelo objetivo e pelos comandos confirmados (B-06).
        """
        self._check_kit()  # antes de gravar: o pedido já leva o texto do papel
        if not task.resume:
            run = self.s.run
            task = replace(task, prompt=f"{texts.header(run.goal, self.s.tools.commands(run))}\n{task.prompt}")
        run_id, name, round_no, attempt, item = task.step_id.split("/", 4)
        self._save_launch(task, 0)
        step = Step(
            step_id=task.step_id,
            run_id=run_id,
            name=StepName(name),
            role=task.role,
            round_no=int(round_no),
            sha=sha,
            attempt=int(attempt),
            item=item,
            status=StepStatus.PENDING,
            session_id=task.session_id,
            terminal_id=None,
            harness=task.choice.harness,
            model_requested=task.choice.model,
            effort=task.choice.effort,
            person_intervened=False,
            started_at=None,
            ended_at=None,
        )
        self.s.registry.save_step(self.s.lease, step)
        self.open(step)

    def open(self, step: Step) -> None:
        self.s.check_limit(new_round=False)
        launch = self._launch(step)
        task, number = task_from(launch["task"]), int(launch["number"])
        spec = self._spec(task, number)
        self._prove_isolation(step, task, spec)
        self._remember(task.session_id, task.prompt)
        title = title_of(step.step_id)
        item = f"{step.attempt}/{step.item}" + (f"/{number}" if number else "")
        opened = self.s.perform(
            self.s.key(step.name, step.sha, ActionKind.AGENT_START, item, step.round_no),
            f"{title}\n{number}\n{sha256(task.prompt)}",
            find=lambda: self._find(title, task, spec),
            act=lambda: self.s.ports.orca.open_terminal(title, spec).terminal_id,
        )
        now = self.s.ports.clock.now()
        terminal_id = None if opened.startswith("session:") else opened
        running = replace(
            step, status=StepStatus.RUNNING, terminal_id=terminal_id, started_at=step.started_at or now, ended_at=None
        )
        self.s.registry.save_step(self.s.lease, running)
        self.s.folder.save(f"launch/{slug(step.step_id)}", launch | {"opened": True})
        data = {"role": step.role, "number": number}
        self.s.event("agent_started", f"{slug(step.step_id)}/{number}", data, step)
        self.working = True

    def relaunch(self, step: Step, prompt: str, extra: Sequence[ExtraAccess] | None = None) -> None:
        """Fecha o terminal e retoma a mesma conversa, com a memória do trabalho e a configuração atual."""
        launch = self._launch(step)
        task, number = task_from(launch["task"]), int(launch["number"]) + 1
        self._close(step)
        talked = self.read(step).transcript_path is not None
        text = f"{prompt}\n\n(retomada {number})" if talked else task.prompt  # nada foi lido: vale o pedido original
        access = task.extra_access if extra is None else tuple(extra)
        self._save_launch(replace(task, prompt=text, resume=talked or task.resume, extra_access=access), number)
        self.open(step)

    def _find(self, title: str, task: AgentTask, spec: LaunchSpec) -> str | None:
        """O terminal vivo, ou a prova de que esta mensagem já entrou na conversa e o agente já saiu."""
        for terminal in self.s.ports.orca.find_terminals(title):
            if terminal.title == title and terminal.state is not TerminalState.EXITED:
                return terminal.terminal_id
        seen = self._harness(task).read_outcome(task, spec).user_message_sha256
        return f"session:{task.session_id}" if sha256(task.prompt) in seen else None

    def _prove_isolation(self, step: Step, task: AgentTask, spec: LaunchSpec) -> None:
        """Um teste por configuração. A prova fica em disco, então uma queda não o repete."""
        note = f"isolation/{slug(step.step_id)}"
        known = self.s.folder.load(note) or {"passed": []}
        if spec.config_sha256 in known["passed"]:
            return
        report = self._harness(task).verify_isolation(task, spec)
        if report.measurement is not None:
            self.s.folder.save(f"{note}-{len(known['passed'])}", report.measurement)
        if not report.passed:
            failed = ", ".join(name for name, ok in report.checks.items() if not ok) or "o teste não terminou"
            self.s.registry.save_step(self.s.lease, replace(step, status=StepStatus.INTERRUPTED))
            self.s.ask(
                DecisionKind.ISOLATION_FAILED,
                step.step_id,
                f"O agente {step.role} não abriu: a proteção falhou no teste",
                f"Conferências que falharam: {failed}. Nenhum agente trabalha sem essa proteção."
                + (f" {report.advice}" if report.advice else ""),
            )
        self.s.folder.save(note, {"passed": [*known["passed"], spec.config_sha256]})

    # ----------------------------------------------------------------------- acompanhamento

    def look(self, step: Step) -> Seen:
        """Como o agente está agora. Fechar e retomar fica com `follow`."""
        launch = self._launch(step)
        task = task_from(launch["task"])
        terminal = next(
            (t for t in self._terminals.get(title_of(step.step_id), []) if t.state is not TerminalState.EXITED), None
        )
        outcome = self.read(step)
        step = self._notice_person(step, outcome)
        life = self._life(step, task, launch, outcome, terminal)
        self.working |= life is Life.WORKING
        return Seen(step, life, outcome, terminal)

    def _life(
        self,
        step: Step,
        task: AgentTask,
        launch: Mapping[str, Any],
        outcome: AgentOutcome,
        terminal: TerminalRef | None,
    ) -> Life:
        now = self.s.ports.clock.now()
        spent = active_ms(step.started_at or now, now, self.s.registry.time_segments(step.run_id))
        finish = self.finish(step)
        heard = sha256(task.prompt) in outcome.user_message_sha256
        stopped = terminal is None or terminal.state is TerminalState.IDLE
        if finish is not None:
            late = now.timestamp() * 1000 - finish["at_ms"] > FINISH_GRACE_MS
            return Life.ENDED if stopped or late or outcome.end is TurnEnd.COMPLETED else Life.WORKING
        if spent > TURN_MINUTES.get(task.role, DEFAULT_TURN_MINUTES) * 60_000:
            self._late(step)
            return Life.ENDED
        if outcome.end is TurnEnd.QUOTA:
            return Life.QUOTA if launch.get("quota") != launch["number"] else Life.LOST
        if task.mode is LaunchMode.INTERACTIVE and not heard:  # ainda abrindo: o que está na conversa é de antes
            return Life.WORKING if terminal is not None else self._lost(launch)
        if outcome.end in (TurnEnd.FAILED, TurnEnd.KILLED):
            return Life.ENDED
        if outcome.end is TurnEnd.COMPLETED:
            if task.mode is LaunchMode.HEADLESS:
                return Life.ENDED
            return Life.WORKING if terminal is not None and terminal.state is TerminalState.WORKING else Life.IDLE
        return Life.WORKING if terminal is not None else self._lost(launch)

    def _lost(self, launch: Mapping[str, Any]) -> Life:
        return Life.LOST if int(launch["number"]) < MAX_LAUNCHES else Life.ENDED

    def follow(self, step: Step) -> Seen:
        """Leva a etapa adiante: termina de abrir, retoma o que caiu e para o run se a cota acabou."""
        launch = self._launch(step)
        if not launch["opened"]:
            self.open(step)
            return Seen(step, Life.WORKING, self.read(step), None)
        seen = self.look(step)
        if seen.life is Life.LOST:
            self.relaunch(seen.step, CONTINUE_TEXT)
            return replace(seen, life=Life.WORKING)
        if seen.life is Life.QUOTA:
            self.s.folder.save(f"launch/{slug(step.step_id)}", launch | {"quota": launch["number"]})
        if seen.life is Life.IDLE:
            return self._nudge(seen)
        return seen

    def _nudge(self, seen: Seen) -> Seen:
        """O agente parou: entrega o que está na fila para ele. Sem nada na fila, lembra uma vez de encerrar."""
        step, name = seen.step, slug(seen.step.step_id)
        notes = self.s.folder.load(f"notes/{name}") or {}
        if notes:
            self.relaunch(step, "\n\n".join(notes.values()), self.granted(task_from(self._launch(step)["task"]).role))
            self.s.folder.save(f"notes/{name}", {})
            return replace(seen, life=Life.WORKING)
        messages = self.s.folder.load(f"messages/{name}") or []
        if messages:
            self._send(seen, f"inbox-{messages[0]['id']}", messages[0]["text"])
            self.s.folder.save(f"messages/{name}", messages[1:])
            return replace(seen, life=Life.WORKING)
        if self.waiting_access(step):
            return seen
        number = int(self._launch(step)["number"])
        reminded = self.s.folder.load(f"reminder/{name}")
        if reminded is None:
            self._send(seen, "reminder", REMINDER)
            self.s.folder.save(f"reminder/{name}", {"launch": number})
            return replace(seen, life=Life.WORKING)
        if sha256(REMINDER) not in seen.outcome.user_message_sha256 and reminded["launch"] == number:
            return replace(seen, life=Life.WORKING)  # a conversa em disco ainda não mostra o lembrete
        return replace(seen, life=Life.ENDED)

    def _send(self, seen: Seen, item: str, text: str) -> None:
        step = seen.step
        if seen.terminal is None:
            self.relaunch(step, text)
            return
        terminal_id = seen.terminal.terminal_id
        self._remember(step.session_id or "", text)

        def find() -> str | None:
            return "conversation" if sha256(text) in self.read(step).user_message_sha256 else None

        def act() -> str:
            self.s.ports.orca.send(terminal_id, text)
            return "conversation"

        key = self.s.key(
            step.name, step.sha, ActionKind.AGENT_MESSAGE, f"{step.attempt}/{step.item}/{item}", step.round_no
        )
        self.s.perform(key, text, find, act)

    def waiting_access(self, step: Step) -> bool:
        requests = self.s.registry.access_requests(step.run_id)
        return any(
            item.step_id == step.step_id and item.blocking and item.status is AccessStatus.PENDING_PERSON
            for item in requests
        )

    def granted(self, role: AgentRole) -> tuple[ExtraAccess, ...]:
        """O que a configuração libera além do padrão: o plano aprovado e o que a pessoa liberou no run."""
        run = self.s.run
        allowed = [
            ExtraAccess(item.kind, item.target, item.reason)
            for item in self.s.registry.access_requests(run.run_id)
            if item.status is AccessStatus.GRANTED_BY_PERSON
            and item.kind in (AccessKind.REGISTRY, AccessKind.READ_PATH)
        ]
        planned = self.s.team(run).extra_access if role is AgentRole.DEVELOPER else ()
        return tuple(dict.fromkeys([*planned, *allowed]))

    # ----------------------------------------------------------------------- encerramento

    def end(self, step: Step, status: StepStatus) -> Step:
        """Fecha o terminal antes da última leitura: a conversa gravada não pode mudar depois."""
        self._close(step)
        launch = self.s.folder.load(f"launch/{slug(step.step_id)}")
        if launch is not None:
            self._close_actions(step, sha256(task_from(launch["task"]).prompt))
        if launch is not None and launch["opened"]:
            outcome = self.read(step)
            if outcome.end is TurnEnd.RUNNING or self.s.folder.load(f"late/{slug(step.step_id)}"):
                outcome = replace(outcome, end=TurnEnd.KILLED, output=None)
            outcome = replace(
                outcome, specialists=self._measured(step, outcome), transcript_path=self._keep_session(outcome)
            )
            self.s.registry.save_outcome(self.s.lease, outcome)
        latest = next(item for item in self.s.registry.steps(step.run_id) if item.step_id == step.step_id)
        ended = replace(latest, status=status, ended_at=latest.ended_at or self.s.ports.clock.now())
        self.s.registry.save_step(self.s.lease, ended)
        self.s.event("agent_ended", slug(step.step_id), {"status": status, "role": step.role}, step)
        return ended

    def _close_actions(self, step: Step, prompt_sha256: str) -> None:
        """Uma queda pode deixar a abertura ou o envio sem resultado. A conversa diz se aconteceu."""
        heard = self.read(step).user_message_sha256
        mine = f"{step.attempt}/{step.item}"
        for record in self.s.registry.unfinished_actions(step.run_id):
            key = record.key
            if (key.step, key.round_no) != (step.name, step.round_no) or not f"{key.item}/".startswith(f"{mine}/"):
                continue
            if (prompt_sha256 if key.kind is ActionKind.AGENT_START else record.request_sha256) in heard:
                self.s.registry.finish_action(self.s.lease, key, ActionStatus.DONE, "conversation", None)
            else:
                error = "a etapa terminou antes desta ação"
                self.s.registry.finish_action(self.s.lease, key, ActionStatus.FAILED, None, error)

    def _keep_session(self, outcome: AgentOutcome) -> Path | None:
        """Cópia da conversa, com a dos especialistas ao lado, como o harness grava. O security-factory lê daqui."""
        source = outcome.transcript_path
        if source is None:
            return None
        kept = self.s.folder.dir("sessions") / f"{outcome.session_id}.jsonl"
        for path in sorted((source.with_suffix("") / "subagents").glob("agent-*")):
            if path.is_file():
                write_private(kept.with_suffix("") / "subagents" / path.name, path.read_bytes())
        write_private(kept, source.read_bytes())
        return kept

    def _close(self, step: Step) -> None:
        title = title_of(step.step_id)
        for terminal in self.s.ports.orca.find_terminals(title):
            if terminal.title == title:
                self.s.ports.orca.close(terminal.terminal_id)
        self._terminals.pop(title, None)

    def _late(self, step: Step) -> None:
        self.s.folder.save(f"late/{slug(step.step_id)}", True)

    def _measured(self, step: Step, outcome: AgentOutcome) -> tuple[StepMeasurement, ...]:
        """O teste de fuga conta no limite, e por isso entra na medição da etapa."""
        extra = []
        for path in sorted(
            self.s.folder.note(f"isolation/{slug(step.step_id)}").parent.glob(f"{slug(step.step_id)}-*")
        ):
            data = self.s.folder.load(f"isolation/{path.stem}")
            tokens = type(outcome.measurement.tokens)(**data.pop("tokens"))
            data |= {"specialist": ISOLATION_SPECIALIST, "role": AgentRole(data["role"]), "tokens": tokens}
            extra.append(StepMeasurement(**data))
        return (*outcome.specialists, *extra)

    # ----------------------------------------------------------------------- leitura e arquivos

    def read(self, step: Step) -> AgentOutcome:
        launch = self._launch(step)
        task = task_from(launch["task"])
        return self._harness(task).read_outcome(task, self._spec(task, int(launch["number"])))

    def finish(self, step: Step) -> Any:
        return self.s.folder.load(f"finish/{slug(step.step_id)}")

    def _harness(self, task: AgentTask) -> Harness:
        harness = self.s.ports.harnesses.get(task.choice.harness)
        if harness is None:
            raise PermanentError(f"o harness {task.choice.harness} não está disponível")
        return harness

    def _spec(self, task: AgentTask, number: int) -> LaunchSpec:
        known = (task.step_id, number)
        if known not in self._specs:
            self._check_kit()
            folder = self.s.folder.dir("config", slug(task.step_id))
            self._specs[known] = self._harness(task).prepare(task, folder)
        return self._specs[known]

    def _check_kit(self) -> None:
        warning = kit_warning(self.s.ports.assets)
        if warning is not None:
            raise PermanentError(warning)

    def _can_read(self, step: Step) -> bool:
        """Ler uma etapa aberta por outro processo exige montar de novo a configuração dela."""
        number = (self.s.folder.load(f"launch/{slug(step.step_id)}") or {}).get("number")
        return (step.step_id, number) in self._specs or kit_warning(self.s.ports.assets) is None

    def _launch(self, step: Step) -> Any:
        launch = self.s.folder.load(f"launch/{slug(step.step_id)}")
        if launch is None:
            raise InvalidContractError(f"a etapa {step.step_id} não tem a configuração gravada")
        return launch

    def _save_launch(self, task: AgentTask, number: int) -> None:
        self.s.folder.save(f"launch/{slug(task.step_id)}", {"task": task, "number": number, "opened": False})

    def _remember(self, session_id: str, text: str) -> None:
        """Gravado antes do envio: só o que não está aqui foi escrito pela pessoa."""
        note = f"sent/{session_id}"
        known = self.s.folder.load(note) or []
        if sha256(text) not in known:
            self.s.folder.save(note, [*known, sha256(text)])

    def _notice_person(self, step: Step, outcome: AgentOutcome) -> Step:
        known = self.s.folder.load(f"sent/{step.session_id}") or []
        written = [item for item in outcome.user_message_sha256 if item not in known]
        for item in written:
            self.s.event("person_intervened", item, {"message_sha256": item}, step)
        if written and not step.person_intervened:
            step = replace(step, person_intervened=True)
            self.s.registry.save_step(self.s.lease, step)
        return step


def _criticizing(run: Run, step: Step) -> bool:
    return (
        run.state is RunState.DRAFT
        and step.name is StepName.ADVISE
        and step.item.startswith(CRITIQUE_ITEM)
        and step.round_no == run.round_no
    )


def new_session(step_id: str) -> str:
    """Determinístico: repetir a abertura depois de uma queda usa a mesma conversa."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, step_id))
