"""Consome o que a pessoa respondeu e o que os agentes avisaram. É o único lugar que aplica uma resposta."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, replace
from typing import Any, Final

from factory.contracts import (
    TERMINAL_STATES,
    AccessRequest,
    AccessStatus,
    DecisionKind,
    InboxItem,
    InboxKind,
    PersonAnswer,
    RunEvent,
    RunState,
    StepName,
    StepStatus,
)
from factory.orchestrator import texts
from factory.orchestrator.auxiliary import Auxiliary
from factory.orchestrator.decide import (
    ACCEPT,
    ACCEPT_ALERT,
    ALLOW,
    CHANGE_PLAN,
    CHECK_AGAIN,
    CONTINUE,
    END,
    GATES,
    GRANT,
    IS_DEFECT,
    IS_LIMIT,
    RETRY,
    destination,
    digest,
    gate_subject,
)
from factory.orchestrator.folder import slug
from factory.orchestrator.gates import Gates
from factory.orchestrator.session import Session
from factory.orchestrator.verify import accepted_alerts

_PAUSABLE: Final = frozenset(RunState) - TERMINAL_STATES - {RunState.DRAFT, RunState.PAUSED, RunState.WAITING_PERSON}


class Answers:
    def __init__(self, session: Session, gates: Gates, auxiliary: Auxiliary) -> None:
        self.s = session
        self.gates = gates
        self.auxiliary = auxiliary

    def take(self) -> bool:
        """Aplicar duas vezes a mesma resposta dá o mesmo resultado: depois de uma queda, ela volta."""
        before = self.s.run.state
        self.gates.accepted = None
        for item in self.s.registry.take_inbox(self.s.lease):
            self._item(item)
        for answer in self.s.registry.take_answers(self.s.lease):
            self._answer(answer)
        self._access_requests()
        return self.s.run.state is not before

    # ----------------------------------------------------------------------- caixa de entrada

    def _item(self, item: InboxItem) -> None:
        state = self.s.run.state
        if item.kind is InboxKind.PAUSE and state in _PAUSABLE:
            self.s.go(RunEvent.PAUSE_REQUESTED, RunState.PAUSED, "person A pessoa pausou o run.")
        elif item.kind is InboxKind.RESUME and state is RunState.PAUSED:
            self.s.go(RunEvent.RESUME_REQUESTED, self._resume())
        elif item.kind is InboxKind.MESSAGE:
            name = slug(str(item.payload["step_id"]))
            queue = self.s.folder.load(f"messages/{name}") or []
            taken = self.s.folder.load(f"messages-last/{name}") or 0
            if item.item_id > taken:
                self.s.folder.save(
                    f"messages/{name}", [*queue, {"id": item.item_id, "text": str(item.payload["message"])}]
                )
                self.s.folder.save(f"messages-last/{name}", item.item_id)
        elif item.kind is InboxKind.AGENT_FINISH and item.step_id is not None:
            note = f"finish/{slug(item.step_id)}"
            if self.s.folder.load(note) is None:
                at_ms = item.created_at.timestamp() * 1000
                self.s.folder.save(note, {**item.payload, "at_ms": at_ms})

    def _resume(self) -> RunState:
        return self.s.run.resume_state or RunState.BUILDING

    # ----------------------------------------------------------------------- respostas

    def _answer(self, answer: PersonAnswer) -> None:
        run = self.s.run
        kind = DecisionKind(answer.decision_id.split("/")[1])
        comment = answer.fields.get("comment", "")
        if run.state in TERMINAL_STATES:
            return
        if kind is DecisionKind.CANCEL:
            self._give_up(RunEvent.CANCEL_CONFIRMED, RunState.CANCELLED, "A pessoa encerrou o run.")
        elif kind is DecisionKind.PLAN:
            if run.state is RunState.DRAFT:
                self._plan_confirmed()
        elif kind is DecisionKind.ACCESS:
            self._access(answer, comment)
        elif kind in GATES:
            if run.state.value == kind and run.shas and answer.subject_sha256 == gate_subject(kind, run.shas):
                self._gate(kind, answer.option, comment)
        elif run.state is RunState.WAITING_PERSON:
            self._decision(kind, answer, comment)

    def _plan_confirmed(self) -> None:
        run = self.s.run
        if run.round_no:  # o plano mudou no meio do run: outra rodada e outra conversa, na mesma branch
            self.s.handoff("O plano mudou. Compare o plano novo com o que já está feito e conclua.", fresh=True)
            self._fresh_round()
        self.s.go(RunEvent.PLAN_CONFIRMED, RunState.BUILDING)

    def _gate(self, kind: DecisionKind, option: str, comment: str) -> None:
        if option == ACCEPT and kind is DecisionKind.UAT_GATE:
            self.gates.accepted = self.s.run.shas  # `Gates` confere tudo de novo antes de entregar
            return
        if option == ACCEPT:
            self.s.go(RunEvent.GATE_ACCEPTED, RunState.UAT_GATE)
            return
        text = texts.with_comment("A pessoa avaliou o resultado e pediu mudança.", comment or "sem comentário")
        self.s.handoff(text)
        self.s.go(RunEvent.GATE_REFUSED, RunState.BUILDING, text[:300])

    def _decision(self, kind: DecisionKind, answer: PersonAnswer, comment: str) -> None:
        run, option = self.s.run, answer.option
        to = destination(kind, option, run.resume_state)
        if option == END:
            self._give_up(RunEvent.PERSON_ANSWERED, to, f"A pessoa escolheu {option}.")
            return
        if option == CHANGE_PLAN:
            self.s.go(RunEvent.PLAN_CHANGE_CHOSEN, to, f"A pessoa escolheu {option}.")
            return
        if kind is DecisionKind.LIMIT and option == CONTINUE:
            self._raise_limits(answer)
        elif option == ALLOW:
            asked = (self.s.folder.load("asked") or {}).get(answer.subject_sha256)
            self._grant("subjects", [asked] if asked else [])
        elif option == ACCEPT_ALERT and run.shas is not None:
            record = self.s.registry.verdict(run.run_id, StepName.SECURITY, run.shas)
            alerts = accepted_alerts(record, answer.decision_id)
            self._grant(
                "alerts", [asdict(reading) | {"reason_lines": list(reading.reason_lines)} for reading in alerts]
            )
            self._fresh_round()
        elif option == CHECK_AGAIN or (kind is DecisionKind.UNFORESEEN and option == RETRY):
            self._fresh_round()
        elif kind is DecisionKind.ENVIRONMENT_LIMIT and option == IS_LIMIT:
            self._grant("limits", self._suspected(answer)["keys"])  # só estes cenários, só este SHA
            self._fresh_round()
        elif kind is DecisionKind.ENVIRONMENT_LIMIT and option == IS_DEFECT:
            text = self._suspected(answer)["text"]
            self.s.handoff(f"A pessoa leu a falha e disse que é defeito, e não limite do ambiente. Corrija:\n{text}")
        if to is RunState.BUILDING:
            self._tell_developer(kind, comment)
        self.s.go(RunEvent.PERSON_ANSWERED, to, f"A pessoa escolheu {option}.")

    def _suspected(self, answer: PersonAnswer) -> dict[str, Any]:
        asked = (self.s.folder.load("asked") or {}).get(answer.subject_sha256)
        found = self.s.folder.load(f"suspected/{asked}") if asked else None
        return found or {"keys": [], "text": ""}

    def _give_up(self, event: RunEvent, to: RunState, reason: str) -> None:
        """Limpa antes da transição: até ela, a conversa religa um executor que morra no meio."""
        run = self.s.run
        self.auxiliary.close(run)
        kept = f" A branch {run.branch} continua no seu repositório." if self.s.folder.load("worktree") else ""
        self.s.go(event, to, reason + kept)

    def _tell_developer(self, kind: DecisionKind, comment: str) -> None:
        """O pedido anterior continua valendo no mesmo achado; nos outros casos, o assunto é a resposta."""
        intro = {
            DecisionKind.DEPENDENCY: "A pessoa recusou a dependência nova. Remova-a e resolva de outro jeito.",
            DecisionKind.PROTECTED_PATH: "A pessoa recusou a mudança em arquivo protegido. Desfaça essa parte.",
            DecisionKind.CRITICAL_POINT: "A pessoa leu o ponto crítico e mandou continuar.",
        }.get(kind)
        saved = self.s.folder.load("handoff") or {"text": "", "fresh": False}
        self.s.handoff(intro or saved["text"], bool(saved["fresh"]), comment)
        for step in self.s.registry.steps(self.s.lease.run_id):
            if step.status is StepStatus.COLLECTING and kind is DecisionKind.CRITICAL_POINT:
                self.s.registry.save_step(self.s.lease, replace(step, status=StepStatus.DONE))

    def _raise_limits(self, answer: PersonAnswer) -> None:
        rounds, minutes = (_count(answer.fields.get(name)) for name in ("rounds", "agent_minutes"))
        if rounds == minutes == 0:
            reached = (self.s.folder.load("asked") or {}).get(answer.subject_sha256)
            rounds, minutes = (1, 0) if reached == "rounds" else (0, 60)
        self.s.registry.raise_limits(self.s.lease, rounds, minutes)

    def _fresh_round(self) -> None:
        """Uma rodada ainda vazia já serve: assim, repetir depois de uma queda não cria outra."""
        run = self.s.run
        if self.s.registry.steps(run.run_id, run.round_no) and run.resume_state is not RunState.CHECKING:
            self.s.registry.start_round(self.s.lease)

    def _grant(self, name: str, values: Sequence[object]) -> None:
        grants = self.s.folder.load("grants") or {}
        known = grants.get(name, [])
        self.s.folder.save("grants", grants | {name: [*known, *(item for item in values if item not in known)]})

    # ----------------------------------------------------------------------- acessos

    def _access_requests(self) -> None:
        """Aplica a regra a cada pedido novo. O que ela não resolve vai para o form, um por pedido."""
        run = self.s.run
        if run.plan is None or run.state in (*TERMINAL_STATES, RunState.DRAFT):
            return
        pending = [r for r in self.s.registry.access_requests(run.run_id) if r.status is AccessStatus.PENDING_PERSON]
        if not pending:
            return
        asked = self.s.folder.load("access") or {}
        planned = self.s.team(run).extra_access
        for request in pending:
            subject = _access_subject(request)
            if subject in asked:
                continue
            status = self.s.ports.access_rule(request.kind, request.target, planned)
            if status is not AccessStatus.PENDING_PERSON:
                self.s.registry.decide_access(self.s.lease, request.request_id, status, None)
                data = {"kind": request.kind, "target": request.target, "status": status}
                self.s.event("access_decided", request.request_id, data)
                continue
            title = f"Um agente pede acesso: {request.kind} {request.target}"
            context = f"Motivo dado pelo agente: {request.reason}\nEtapa: {request.step_id}. Vale até o fim do run."
            self.s.open_decision(DecisionKind.ACCESS, subject, title, context)
            asked[subject] = request.request_id
            self.s.folder.save("access", asked)

    def _access(self, answer: PersonAnswer, comment: str) -> None:
        requests = self.s.registry.access_requests(self.s.lease.run_id)
        request = next((item for item in requests if _access_subject(item) == answer.subject_sha256), None)
        if request is None:
            return
        granted = answer.option == GRANT
        status = AccessStatus.GRANTED_BY_PERSON if granted else AccessStatus.DENIED_BY_PERSON
        said = "liberou" if granted else "negou"
        text = f"A pessoa {said} o acesso {request.kind} a {request.target} ({request.request_id})."
        note = f"notes/{slug(request.step_id)}"
        known = self.s.folder.load(note) or {}
        self.s.folder.save(note, known | {request.request_id: texts.with_comment(text, comment)})
        self.s.registry.decide_access(self.s.lease, request.request_id, status, answer.decision_id)
        self.s.event("access_decided", request.request_id, {"target": request.target, "status": status})
        self._leave_access_wait()

    def _leave_access_wait(self) -> None:
        run = self.s.run
        if run.state is not RunState.WAITING_PERSON or not (run.state_reason or "").startswith("person:access"):
            return
        waiting = any(
            item.blocking and item.status is AccessStatus.PENDING_PERSON
            for item in self.s.registry.access_requests(run.run_id)
        )
        if not waiting:
            self.s.go(RunEvent.PERSON_ANSWERED, self._resume(), "A pessoa respondeu aos pedidos de acesso.")


_MARK: Final = "⁣"  # separa o comentário do pedido, para que repetir a resposta não o acumule


def _access_subject(request: AccessRequest) -> str:
    return digest("access", request.request_id, request.kind, request.target)


def _count(text: str | None) -> int:
    return int(text) if text and text.isascii() and text.isdigit() else 0
