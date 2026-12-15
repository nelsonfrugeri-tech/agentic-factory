"""O que só o executor grava. Toda escrita confere a época da trava na mesma transação."""

from __future__ import annotations

import fcntl
import os
import re
import sqlite3
import time
from collections.abc import Sequence

from factory.contracts import (
    TERMINAL_STATES,
    VERIFICATION_STEPS,
    AccessStatus,
    ActionKey,
    ActionKind,
    ActionRecord,
    ActionStatus,
    Advice,
    AgentOutcome,
    Decision,
    DecisionKind,
    DecisionSource,
    Event,
    GateMode,
    InboxItem,
    InboxKind,
    InboxOrigin,
    InvalidContractError,
    Lease,
    LeaseBusyError,
    PendingDecision,
    PersonAnswer,
    RiskOutcome,
    Run,
    RunEvent,
    RunState,
    ScenarioStatus,
    ShaPair,
    StaleShaError,
    Step,
    StepMeasurement,
    StepName,
    TimeSegment,
    Verdict,
    VerdictRecord,
    VerdictStatus,
)
from factory.registry.codec import dump, iso, load, parse_time, sha256
from factory.registry.database import Database, private_dir
from factory.registry.reader import Reader
from factory.registry.transitions import GATES, allowed, answered_kinds

ACCEPT_GATE = "aceitar"  # a pessoa lê esta opção no form
_PASSES = frozenset({Decision.APPROVE, Decision.RESERVATIONS})
_SHA = re.compile(r"[0-9a-f]{40}")
_LOCK_WAIT_S = 1.0  # quem só confere se há executor segura a trava por um instante


def gate_subject(kind: DecisionKind, shas: ShaPair) -> str:
    """O que a pessoa aceita em um gate: este par de SHAs, e nenhum outro."""
    return sha256(f"{kind.value}\n{shas.head}\n{shas.base}")


class SqliteExecutorRegistry(Reader):
    def __init__(self, database: Database) -> None:
        super().__init__(database)
        self._locks: dict[str, int] = {}
        self._delivered_inbox: dict[str, int] = {}

    # ------------------------------------------------------------------- trava

    def acquire(self, run_id: str) -> Lease:
        folder = private_dir(private_dir(self._db.home / "runs") / run_id)
        descriptor = os.open(folder / "executor.lock", os.O_CREAT | os.O_RDWR | os.O_CLOEXEC, 0o600)
        deadline = time.monotonic() + _LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    os.close(descriptor)
                    raise LeaseBusyError(f"já existe um executor vivo para {run_id}") from None
                time.sleep(0.02)
        try:
            with self._db.write():
                changed = self._db.execute(
                    "UPDATE runs SET executor_epoch = executor_epoch + 1 WHERE run_id = ?", run_id
                )
                if not changed:
                    raise InvalidContractError(f"run desconhecido: {run_id}")
                epoch = self._db.one("SELECT executor_epoch FROM runs WHERE run_id = ?", run_id)[0]
        except BaseException:
            os.close(descriptor)
            raise
        self._locks[run_id] = descriptor
        return Lease(run_id, epoch, os.getpid())

    def release(self, lease: Lease) -> None:
        descriptor = self._locks.pop(lease.run_id, None)
        if descriptor is not None:
            os.close(descriptor)

    # ------------------------------------------------------------------- run

    def transition(self, lease: Lease, expected: RunState, event: RunEvent, to: RunState, reason: str | None) -> Run:
        run_id = lease.run_id
        with self._db.write(lease):
            run = self._run_now(run_id)
            if run.state is not expected:
                raise InvalidContractError(f"o run está em {run.state}, e não em {expected}")
            if not allowed(run.state, event, to, run.resume_state):
                raise InvalidContractError(f"transição fora da tabela: {run.state} + {event} -> {to}")
            self._check_evidence(run, event)
            resume = run.state if to in (RunState.PAUSED, RunState.WAITING_PERSON) else None
            self._db.execute(
                "UPDATE runs SET state = ?, resume_state = ?, state_reason = ?, active_slot = ?, updated_at = ?"
                " WHERE run_id = ?",
                to,
                resume,
                reason,
                None if to is RunState.DRAFT or to in TERMINAL_STATES else 1,
                self._db.now(),
                run_id,
            )
            self._consume_decisions(run_id, answered_kinds(run.state, event, to))
            number = self._db.one("SELECT count(*) FROM events WHERE run_id = ?", run_id)[0]
            self._insert_event(
                Event(
                    event_id=f"{run_id}/transition/{number}",
                    run_id=run_id,
                    step_id=None,
                    name=event,
                    data={"from": run.state, "to": to, "reason": reason},
                    at=self._db.clock.now(),
                )
            )
            return self._run_now(run_id)

    def set_shas(self, lease: Lease, shas: ShaPair) -> Run:
        if not _SHA.fullmatch(shas.head) or not _SHA.fullmatch(shas.base):
            raise InvalidContractError("SHA deve ter 40 caracteres hexadecimais minúsculos")
        with self._db.write(lease):
            if self._run_now(lease.run_id).shas != shas:
                self._db.execute(
                    "UPDATE decisions SET status = 'superseded'"
                    " WHERE run_id = ? AND status = 'open' AND kind IN (?, ?)",
                    lease.run_id,
                    *GATES,
                )
            self._db.execute(
                "UPDATE runs SET head_sha = ?, base_sha = ?, updated_at = ? WHERE run_id = ?",
                shas.head,
                shas.base,
                self._db.now(),
                lease.run_id,
            )
            return self._run_now(lease.run_id)

    def start_round(self, lease: Lease) -> int:
        with self._db.write(lease):
            self._db.execute(
                "UPDATE runs SET round_no = round_no + 1, updated_at = ? WHERE run_id = ?",
                self._db.now(),
                lease.run_id,
            )
            return self._run_now(lease.run_id).round_no

    def raise_limits(self, lease: Lease, rounds: int, agent_minutes: int) -> None:
        """Só com a resposta da pessoa, e uma vez por resposta: repetir após uma queda não soma de novo."""
        if rounds < 0 or agent_minutes < 0:
            raise InvalidContractError("o limite só pode aumentar")
        with self._db.write(lease):
            answer = self._db.maybe_one(
                "SELECT decision_id FROM decisions"
                " WHERE run_id = ? AND kind = 'limit' AND status = 'answered' AND consumed_at IS NULL",
                lease.run_id,
            )
            if answer is None:
                raise InvalidContractError("o limite só muda com a resposta da pessoa")
            event_id = f"{answer['decision_id']}/applied"
            if self._db.maybe_one("SELECT 1 FROM events WHERE event_id = ?", event_id):
                return
            self._db.execute(
                "UPDATE runs SET extra_rounds = extra_rounds + ?, extra_agent_minutes = extra_agent_minutes + ?"
                " WHERE run_id = ?",
                rounds,
                agent_minutes,
                lease.run_id,
            )
            data = {"rounds": rounds, "agent_minutes": agent_minutes}
            self._insert_event(Event(event_id, lease.run_id, None, "limits_raised", data, self._db.clock.now()))

    def _check_evidence(self, run: Run, event: RunEvent) -> None:
        """Última barreira: nem um executor com defeito avança sem a prova gravada."""
        if event is RunEvent.PLAN_CONFIRMED:
            if not self._answer_of(run.run_id, DecisionKind.PLAN):
                raise InvalidContractError("plano sem a confirmação da pessoa")
        elif event is RunEvent.CHECKED:
            if run.shas is None:
                raise InvalidContractError("conferência sem SHAs gravados")
        elif event is RunEvent.ALL_APPROVED:
            self._require_verdicts(self._decisions(run) == {Decision.APPROVE})
        elif event is RunEvent.VERIFIED_WITH_RESERVATIONS:
            found = self._decisions(run)
            self._require_verdicts(found <= _PASSES and Decision.RESERVATIONS in found)
        elif event is RunEvent.GATE_ACCEPTED:
            kind = DecisionKind(run.state.value)
            answer = self._answer_of(run.run_id, kind)
            subject = run.shas and gate_subject(kind, run.shas)
            if not answer or answer["subject_sha256"] != subject or load_answer(answer).option != ACCEPT_GATE:
                raise InvalidContractError(f"{kind} sem resposta válida para este par de SHAs")
            if kind is DecisionKind.UAT_GATE:
                found = self._decisions(run)
                self._require_verdicts(found <= _PASSES)
                if answer["source"] != DecisionSource.FORM:
                    _refuse_reservations(found)

    def _decisions(self, run: Run) -> set[Decision]:
        """O que os três decidiram sobre o par atual. Veredito que falta, ou que não confere, é `inconclusive`."""
        records = [run.shas and self.verdict(run.run_id, kind, run.shas) for kind in VERIFICATION_STEPS]
        return {r.verdict.decision if r and r.verdict else Decision.INCONCLUSIVE for r in records}

    @staticmethod
    def _require_verdicts(enough: bool) -> None:
        if not enough:
            raise InvalidContractError("faltam vereditos válidos e aprovados para este par de SHAs")

    def _answer_of(self, run_id: str, kind: DecisionKind) -> sqlite3.Row | None:
        return self._db.maybe_one(
            "SELECT * FROM decisions WHERE run_id = ? AND kind = ? AND status = 'answered' AND consumed_at IS NULL"
            " ORDER BY answered_at DESC LIMIT 1",
            run_id,
            kind,
        )

    def _consume_decisions(self, run_id: str, kinds: Sequence[DecisionKind]) -> None:
        for kind in kinds:
            self._db.execute(
                "UPDATE decisions SET consumed_at = ?"
                " WHERE run_id = ? AND kind = ? AND status = 'answered' AND consumed_at IS NULL",
                self._db.now(),
                run_id,
                kind,
            )
            self._db.execute(
                "UPDATE decisions SET status = 'superseded' WHERE run_id = ? AND kind = ? AND status = 'open'",
                run_id,
                kind,
            )

    def _run_now(self, run_id: str) -> Run:
        run = self.get_run(run_id)
        if run is None:
            raise InvalidContractError(f"run desconhecido: {run_id}")
        return run

    # ------------------------------------------------------------------- ações externas

    def begin_action(self, lease: Lease, key: ActionKey, request_sha256: str) -> ActionRecord:
        _own(lease, key.run_id)
        with self._db.write(lease):
            self._db.execute(
                "INSERT INTO actions (run_id, step, round_no, sha, kind, item, status, request_sha256, intended_at)"
                " VALUES (?, ?, ?, ?, ?, ?, 'intended', ?, ?) ON CONFLICT DO NOTHING",
                *_key_values(key),
                request_sha256,
                self._db.now(),
            )
            row = self._db.one(f"SELECT * FROM actions WHERE {_KEY}", *_key_values(key))  # noqa: S608
            record = _action(row)
            if record.request_sha256 != request_sha256:
                raise InvalidContractError(f"a ação {key.kind} já foi pedida com outro conteúdo")
            return record

    def finish_action(
        self, lease: Lease, key: ActionKey, status: ActionStatus, external_id: str | None, error: str | None
    ) -> None:
        _own(lease, key.run_id)
        with self._db.write(lease):
            changed = self._db.execute(
                f"UPDATE actions SET status = ?, external_id = ?, error = ?, finished_at = ?"  # noqa: S608
                f" WHERE {_KEY} AND (status <> 'done' OR status = ?)",
                status,
                external_id,
                error,
                self._db.now(),
                *_key_values(key),
                status,
            )
            if not changed:
                raise InvalidContractError(f"a ação {key.kind} não foi pedida ou já terminou")

    def unfinished_actions(self, run_id: str) -> Sequence[ActionRecord]:
        rows = self._db.all("SELECT * FROM actions WHERE run_id = ? AND status = 'intended' ORDER BY rowid", run_id)
        return [_action(row) for row in rows]

    # ------------------------------------------------------------------- etapas e resultados

    def save_step(self, lease: Lease, step: Step) -> None:
        _own(lease, step.run_id)
        if step.step_id != f"{step.run_id}/{step.name}/{step.round_no}/{step.attempt}/{step.item}":
            raise InvalidContractError(f"step_id fora do formato: {step.step_id}")
        with self._db.write(lease):
            self._db.execute(
                "INSERT INTO steps (step_id, run_id, name, role, round_no, sha, attempt, item, status, session_id,"
                " terminal_id, harness, model_requested, effort, person_intervened, started_at, ended_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (step_id) DO UPDATE SET role = excluded.role, sha = excluded.sha,"
                " status = excluded.status, session_id = excluded.session_id, terminal_id = excluded.terminal_id,"
                " harness = excluded.harness, model_requested = excluded.model_requested, effort = excluded.effort,"
                " person_intervened = excluded.person_intervened, started_at = excluded.started_at,"
                " ended_at = excluded.ended_at",
                step.step_id,
                step.run_id,
                step.name,
                step.role,
                step.round_no,
                step.sha,
                step.attempt,
                step.item,
                step.status,
                step.session_id,
                step.terminal_id,
                step.harness,
                step.model_requested,
                step.effort,
                int(step.person_intervened),
                iso(step.started_at) if step.started_at else None,
                iso(step.ended_at) if step.ended_at else None,
            )

    def save_outcome(self, lease: Lease, outcome: AgentOutcome) -> None:
        with self._db.write(lease):
            changed = self._db.execute(
                "UPDATE steps SET outcome_json = ? WHERE step_id = ? AND run_id = ?",
                dump(outcome),
                outcome.step_id,
                lease.run_id,
            )
            if not changed:
                raise InvalidContractError(f"etapa desconhecida: {outcome.step_id}")
            self._db.execute("DELETE FROM measurements WHERE step_id = ?", outcome.step_id)
            for specialist, measurement in _by_specialist(outcome):
                self._db.execute(
                    "INSERT INTO measurements (step_id, specialist, measurement_json, agent_ms) VALUES (?, ?, ?, ?)",
                    outcome.step_id,
                    specialist,
                    dump(measurement),
                    measurement.agent_ms,
                )

    def outcomes(self, run_id: str, name: StepName, round_no: int, attempt: int) -> Sequence[AgentOutcome]:
        rows = self._db.all(
            "SELECT outcome_json FROM steps WHERE run_id = ? AND name = ? AND round_no = ? AND attempt = ?"
            " AND outcome_json IS NOT NULL ORDER BY rowid",
            run_id,
            name,
            round_no,
            attempt,
        )
        return [load(AgentOutcome, row[0]) for row in rows]

    def save_verdict(self, lease: Lease, record: VerdictRecord) -> None:
        """Uma etapa tem um veredito só. Repetir o mesmo é inócuo; trocar é erro."""
        with self._db.write(lease):
            step = self._db.one("SELECT * FROM steps WHERE step_id = ? AND run_id = ?", record.step_id, lease.run_id)
            run = self._run_now(lease.run_id)
            if run.shas is None:
                raise InvalidContractError("não há SHAs conferidos para receber veredito")
            text = _checked_verdict(record, step, run, run.shas)
            saved = self._db.maybe_one("SELECT * FROM verdicts WHERE step_id = ?", record.step_id)
            if saved is not None:
                if (saved["status"], saved["verdict_json"]) != (record.status, text):
                    raise InvalidContractError("a etapa já tem outro veredito")
                return
            self._db.execute(
                "INSERT INTO verdicts (step_id, run_id, kind, round_no, head_sha, base_sha, status, decision, reason,"
                " verdict_json, verdict_sha256, raw_path, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                record.step_id,
                lease.run_id,
                step["name"],
                step["round_no"],
                run.shas.head,
                run.shas.base,
                record.status,
                record.verdict.decision if record.verdict else None,
                record.reason,
                text,
                record.verdict_sha256,
                record.raw_path,
                iso(record.created_at),
            )

    def fingerprints(self, run_id: str, before_round: int) -> Sequence[str]:
        """Achados que bloquearam em rodada anterior e que o developer-factory já teve chance de corrigir.

        O SHA atual fica de fora: repetir a verificação do mesmo SHA não é repetir o achado.
        """
        rows = self._db.all(
            "SELECT DISTINCT json_extract(f.value, '$.fingerprint')"
            " FROM verdicts v JOIN runs r USING (run_id), json_each(v.verdict_json, '$.findings') f"
            " WHERE run_id = ? AND v.status = 'valid' AND v.round_no < ? AND v.head_sha IS NOT r.head_sha"
            " AND json_extract(f.value, '$.severity') = 'blocking'",
            run_id,
            before_round,
        )
        return [row[0] for row in rows]

    def save_advice(self, lease: Lease, advice: Advice) -> None:
        _own(lease, advice.run_id)
        with self._db.write(lease):
            self._db.execute(
                "INSERT INTO advice (advice_id, run_id, step_id, trigger, recommendation_json, outcome, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (advice_id) DO NOTHING",
                advice.advice_id,
                advice.run_id,
                advice.step_id,
                advice.trigger,
                dump({"action": advice.action, "guidance": advice.guidance, "evidence": advice.evidence}),
                advice.outcome,
                iso(advice.created_at),
            )

    # ------------------------------------------------------------------- decisões, acessos e caixa de entrada

    def decide_access(self, lease: Lease, request_id: str, status: AccessStatus, decision_id: str | None) -> None:
        with self._db.write(lease):
            changed = self._db.execute(
                "UPDATE access_requests SET status = ?, decision_id = ? WHERE request_id = ? AND run_id = ?",
                status,
                decision_id,
                request_id,
                lease.run_id,
            )
            if not changed:
                raise InvalidContractError(f"pedido de acesso desconhecido: {request_id}")
            self._db.execute(
                "UPDATE decisions SET consumed_at = ? WHERE decision_id = ? AND status = 'answered'",
                self._db.now(),
                decision_id,
            )

    def open_decision(self, lease: Lease, decision: PendingDecision) -> None:
        """Um assunto aberto por tipo, menos acesso: cada pedido tem a sua resposta. Repetir o mesmo não abre outro."""
        _own(lease, decision.run_id)
        with self._db.write(lease):
            self._db.execute(
                "UPDATE decisions SET status = 'superseded'"
                " WHERE run_id = ? AND kind = ? AND kind <> 'access' AND status = 'open' AND decision_id <> ?",
                decision.run_id,
                decision.kind,
                decision.decision_id,
            )
            self._db.execute(
                "INSERT INTO decisions (decision_id, run_id, kind, subject_sha256, title, context, options_json,"
                " status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?)"
                " ON CONFLICT (decision_id) DO UPDATE SET status = 'open' WHERE status = 'superseded'",
                decision.decision_id,
                decision.run_id,
                decision.kind,
                decision.subject_sha256,
                decision.title,
                decision.context,
                dump(decision.options),
                iso(decision.created_at),
            )
            saved = self._db.one("SELECT subject_sha256 FROM decisions WHERE decision_id = ?", decision.decision_id)
            if saved[0] != decision.subject_sha256:
                raise InvalidContractError("a mesma decisão já foi aberta com outro assunto")

    def auto_gate(self, lease: Lease, kind: DecisionKind, shas: ShaPair) -> None:
        with self._db.write(lease):
            run = self._run_now(lease.run_id)
            if kind not in GATES or run.state.value != kind.value or run.plan is None:
                raise InvalidContractError("só um gate em andamento pode seguir sozinho")
            mode = run.plan.gates.review_gate if kind is DecisionKind.REVIEW_GATE else run.plan.gates.uat_gate
            if mode is not GateMode.AUTO:
                raise InvalidContractError(f"a pessoa não escolheu auto para {kind}")
            if run.shas != shas:
                raise StaleShaError("os SHAs do gate não são os do run")
            if kind is DecisionKind.UAT_GATE:
                _refuse_reservations(self._decisions(run))
            subject = gate_subject(kind, shas)
            now = self._db.now()
            self._db.execute(
                "INSERT INTO decisions (decision_id, run_id, kind, subject_sha256, title, context, options_json,"
                " status, source, answer_json, created_at, answered_at)"
                " VALUES (?, ?, ?, ?, 'Gate automático', '', ?, 'answered', ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                f"{lease.run_id}/{kind}/auto-{subject[:12]}",
                lease.run_id,
                kind,
                subject,
                dump((ACCEPT_GATE,)),
                DecisionSource.AUTO_GATE,
                dump({"option": ACCEPT_GATE, "fields": {}, "client_name": DecisionSource.AUTO_GATE}),
                now,
                now,
            )

    def take_answers(self, lease: Lease) -> Sequence[PersonAnswer]:
        """Devolve até que o efeito seja gravado. A transição ou `decide_access` é que consome a resposta."""
        with self._db.write(lease):
            rows = self._db.all(
                "SELECT * FROM decisions WHERE run_id = ? AND status = 'answered' AND source = 'form'"
                " AND consumed_at IS NULL ORDER BY answered_at",
                lease.run_id,
            )
            return [load_answer(row) for row in rows]

    def take_inbox(self, lease: Lease) -> Sequence[InboxItem]:
        """A chamada seguinte confirma a anterior. Se o executor morrer no meio, o item volta."""
        run_id = lease.run_id
        with self._db.write(lease):
            self._db.execute(
                "UPDATE inbox SET consumed_at = ? WHERE run_id = ? AND consumed_at IS NULL AND item_id <= ?",
                self._db.now(),
                run_id,
                self._delivered_inbox.get(run_id, 0),
            )
            rows = self._db.all("SELECT * FROM inbox WHERE run_id = ? AND consumed_at IS NULL ORDER BY item_id", run_id)
        if rows:
            self._delivered_inbox[run_id] = rows[-1]["item_id"]
        return [
            InboxItem(
                item_id=row["item_id"],
                run_id=run_id,
                origin=InboxOrigin(row["origin"]),
                step_id=row["step_id"],
                kind=InboxKind(row["kind"]),
                payload=load(dict[str, object], row["payload_json"]),
                created_at=parse_time(row["created_at"]),
            )
            for row in rows
        ]

    # ------------------------------------------------------------------- tempo e eventos

    def add_segment(self, lease: Lease, segment: TimeSegment) -> None:
        _own(lease, segment.run_id)
        start, end = iso(segment.started_at), iso(segment.ended_at)
        if end <= start:
            return
        with self._db.write(lease):
            last = self._db.maybe_one(
                "SELECT * FROM time_segments WHERE run_id = ? ORDER BY started_at DESC LIMIT 1", segment.run_id
            )
            if last is not None and start < last["ended_at"]:
                raise InvalidContractError("trecho de tempo sobreposto")
            if last is not None and last["ended_at"] == start and last["kind"] == segment.kind:
                self._db.execute(
                    "UPDATE time_segments SET ended_at = ? WHERE run_id = ? AND started_at = ?",
                    end,
                    segment.run_id,
                    last["started_at"],
                )
                return
            self._db.execute(
                "INSERT INTO time_segments (run_id, started_at, ended_at, kind) VALUES (?, ?, ?, ?)",
                segment.run_id,
                start,
                end,
                segment.kind,
            )

    def add_event(self, lease: Lease, event: Event) -> None:
        _own(lease, event.run_id)
        with self._db.write(lease):
            self._insert_event(event)

    def unexported_events(self, limit: int) -> Sequence[Event]:
        rows = self._db.all("SELECT * FROM events WHERE exported_at IS NULL ORDER BY rowid LIMIT ?", limit)
        return [
            Event(
                event_id=row["event_id"],
                run_id=row["run_id"],
                step_id=row["step_id"],
                name=row["name"],
                data=load(dict[str, object], row["data_json"]),
                at=parse_time(row["at"]),
            )
            for row in rows
        ]

    def mark_exported(self, event_ids: Sequence[str]) -> None:
        with self._db.write():
            for event_id in event_ids:
                self._db.execute("UPDATE events SET exported_at = ? WHERE event_id = ?", self._db.now(), event_id)

    def _insert_event(self, event: Event) -> None:
        """Todo evento leva o projeto: é por ele que o histórico separa as buscas."""
        project = self._db.one("SELECT project_id FROM runs WHERE run_id = ?", event.run_id)[0]
        self._db.execute(
            "INSERT INTO events (event_id, run_id, step_id, name, data_json, at) VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (event_id) DO NOTHING",
            event.event_id,
            event.run_id,
            event.step_id,
            event.name,
            dump({**event.data, "project_id": project}),
            iso(event.at),
        )


_KEY = "run_id = ? AND step = ? AND round_no = ? AND sha = ? AND kind = ? AND item = ?"


def _key_values(key: ActionKey) -> tuple[object, ...]:
    return (key.run_id, key.step, key.round_no, key.sha, key.kind, key.item)


def _refuse_reservations(found: set[Decision]) -> None:
    if Decision.RESERVATIONS in found:
        raise InvalidContractError("há ressalva na verificação: o aceite do UAT é da pessoa, no form")


def _own(lease: Lease, run_id: str) -> None:
    if lease.run_id != run_id:
        raise InvalidContractError("a trava é de outro run")


def _action(row: sqlite3.Row) -> ActionRecord:
    key = ActionKey(
        row["run_id"], StepName(row["step"]), row["round_no"], row["sha"], ActionKind(row["kind"]), row["item"]
    )
    return ActionRecord(
        key=key,
        status=ActionStatus(row["status"]),
        request_sha256=row["request_sha256"],
        external_id=row["external_id"],
        error=row["error"],
        intended_at=parse_time(row["intended_at"]),
        finished_at=parse_time(row["finished_at"]) if row["finished_at"] else None,
    )


def _checked_verdict(record: VerdictRecord, step: sqlite3.Row, run: Run, shas: ShaPair) -> str | None:
    if record.status is VerdictStatus.INVALID:
        if not record.reason or record.verdict is not None:
            raise InvalidContractError("veredito inválido exige motivo e nenhum conteúdo")
        return None
    verdict = record.verdict
    if verdict is None:
        raise InvalidContractError("veredito válido sem conteúdo")
    if verdict.shas != shas:
        raise StaleShaError("o veredito é de outro par de SHAs")
    if (verdict.run_id, verdict.kind, verdict.round_no) != (run.run_id, step["name"], step["round_no"]):
        raise InvalidContractError("o veredito não corresponde à etapa")
    text = dump(verdict)
    if sha256(text) != record.verdict_sha256:
        raise InvalidContractError("o hash do veredito não confere")
    _check_coherence(verdict)
    return text


def _check_coherence(verdict: Verdict) -> None:
    """Barreira: nenhum veredito aprova com evidência que não passou, nem esconde limite fora de `blocked`."""
    items = (*verdict.criteria, *verdict.commands)
    if any(item.limit is not None and item.status is not ScenarioStatus.BLOCKED for item in items):
        raise InvalidContractError("limite do ambiente só vale para cenário bloqueado")
    if verdict.decision is not Decision.APPROVE:
        return
    if any(item.status is not ScenarioStatus.PASSED for item in items):
        raise InvalidContractError("aprovação com cenário ou comando que não passou")
    if any(risk.outcome is not RiskOutcome.NOT_HAPPENED for risk in verdict.risks):
        raise InvalidContractError("aprovação com risco assumido que aconteceu ou não foi verificado")


def _by_specialist(outcome: AgentOutcome) -> list[tuple[str, StepMeasurement]]:
    """Dois especialistas do mesmo tipo contam como um só, porque a chave é o nome."""
    rows: dict[str, StepMeasurement] = {"": outcome.measurement}
    for measurement in outcome.specialists:
        name = measurement.specialist or "specialist"
        unique, number = name, 1
        while unique in rows:
            number += 1
            unique = f"{name}#{number}"
        rows[unique] = measurement
    return list(rows.items())


def load_answer(row: sqlite3.Row) -> PersonAnswer:
    answer = load(dict[str, object], row["answer_json"])
    fields = answer["fields"]
    return PersonAnswer(
        decision_id=row["decision_id"],
        subject_sha256=row["subject_sha256"],
        option=str(answer["option"]),
        fields={str(key): str(value) for key, value in fields.items()} if isinstance(fields, dict) else {},
        client_name=str(answer["client_name"]),
        answered_at=parse_time(row["answered_at"]),
    )
