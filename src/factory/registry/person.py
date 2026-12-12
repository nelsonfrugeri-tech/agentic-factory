"""O que a pessoa pode gravar: rascunho, pedidos e respostas de form."""

from __future__ import annotations

import re
import secrets
import sqlite3
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from factory.contracts import (
    DecisionKind,
    DecisionSource,
    DecisionStatus,
    GateMode,
    Gates,
    InboxKind,
    InboxOrigin,
    InvalidContractError,
    PendingDecision,
    PersonAnswer,
    PlanSnapshot,
    Run,
    RunState,
    StaleShaError,
)
from factory.registry.codec import dump, iso, load, sha256
from factory.registry.reader import Reader, load_options

# A pessoa lê estas opções no form, então elas ficam em português.
APPROVE_PLAN = "aprovar"
CONFIRM_CANCEL = "encerrar"
_ID_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
_PROJECT = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_FEATURE = re.compile(r"[0-9]{3}-[a-z0-9][a-z0-9-]*")


class SqlitePersonRegistry(Reader):
    def create_draft(self, project_id: str, repo_path: Path, feature: str) -> Run:
        if not _PROJECT.fullmatch(project_id) or not _FEATURE.fullmatch(feature):
            raise InvalidContractError("projeto deve ser OWNER/REPO e feature deve ser NNN-nome")
        day = self._db.clock.now().strftime("%Y%m%d")
        run_id = f"r-{day}-{''.join(secrets.choice(_ID_ALPHABET) for _ in range(6))}"
        with self._db.write():
            if self._db.maybe_one("SELECT 1 FROM runs WHERE active_slot = 1"):
                raise InvalidContractError("já existe um run ativo neste Mac")
            now = self._db.now()
            self._db.execute(
                "INSERT INTO runs (run_id, project_id, repo_path, feature, state, branch, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, 'draft', ?, ?, ?)",
                run_id,
                project_id,
                str(repo_path),
                feature,
                f"factory/{run_id}",
                now,
                now,
            )
        return self._existing(run_id)

    def open_plan_decision(self, run_id: str, plan: PlanSnapshot) -> PendingDecision:
        # Os gates ficam fora do assunto: a pessoa os escolhe no mesmo form em que aprova.
        subject = sha256(dump(replace(plan, gates=Gates())))
        decision_id = f"{run_id}/plan/{plan.revision}-{subject[:12]}"
        with self._db.write():
            run = self._existing(run_id)
            if run.state is not RunState.DRAFT:
                raise InvalidContractError("o plano só pode ser confirmado em um rascunho")
            if run.plan is not None and run.plan.revision >= plan.revision:
                raise InvalidContractError("esta revisão do plano já foi aprovada; use a próxima")
            self._supersede(run_id, DecisionKind.PLAN, keep=decision_id)
            self._insert(run_id, decision_id, DecisionKind.PLAN, subject, "Aprovar o plano", (APPROVE_PLAN,))
            self._db.execute(
                "INSERT INTO plans (run_id, revision, snapshot_json, decision_id) VALUES (?, ?, ?, ?)"
                " ON CONFLICT DO UPDATE SET snapshot_json = excluded.snapshot_json, decision_id = excluded.decision_id",
                run_id,
                plan.revision,
                dump(plan),
                decision_id,
            )
        return self._open(run_id, decision_id)

    def open_cancel_decision(self, run_id: str) -> PendingDecision:
        subject = sha256(f"cancel\n{run_id}")
        decision_id = f"{run_id}/cancel/{subject[:12]}"
        with self._db.write():
            if self._existing(run_id).state in (RunState.DELIVERED, RunState.NOT_DELIVERED, RunState.CANCELLED):
                raise InvalidContractError("o run já terminou")
            self._insert(run_id, decision_id, DecisionKind.CANCEL, subject, "Encerrar o run", (CONFIRM_CANCEL,))
        return self._open(run_id, decision_id)

    def answer(self, answer: PersonAnswer) -> None:
        payload = dump({"option": answer.option, "fields": answer.fields, "client_name": answer.client_name})
        with self._db.write():
            row = self._db.maybe_one("SELECT * FROM decisions WHERE decision_id = ?", answer.decision_id)
            if row is None:
                raise InvalidContractError("decisão desconhecida")
            if row["subject_sha256"] != answer.subject_sha256 or row["status"] == DecisionStatus.SUPERSEDED:
                raise StaleShaError("o assunto mudou depois que o form foi mostrado")
            if answer.option not in load_options(row["options_json"]):
                raise InvalidContractError("opção fora da lista")
            if row["status"] == DecisionStatus.ANSWERED:
                if row["answer_json"] != payload:
                    raise InvalidContractError("esta decisão já tem outra resposta")
                return
            if row["kind"] == DecisionKind.PLAN:
                self._approve_plan(row, answer.fields)
            self._db.execute(
                "UPDATE decisions SET status = 'answered', source = ?, answer_json = ?, answered_at = ?"
                " WHERE decision_id = ?",
                DecisionSource.FORM,
                payload,
                iso(answer.answered_at),
                answer.decision_id,
            )

    def post(self, run_id: str, kind: InboxKind, payload: Mapping[str, object]) -> int:
        if kind is InboxKind.AGENT_FINISH:
            raise InvalidContractError("só o agente encerra a própria etapa")
        with self._db.write():
            self._db.execute(
                "INSERT INTO inbox (run_id, origin, kind, payload_json, created_at) VALUES (?, ?, ?, ?, ?)",
                run_id,
                InboxOrigin.PERSON,
                kind,
                dump(payload),
                self._db.now(),
            )
            return int(self._db.one("SELECT last_insert_rowid()")[0])

    def _approve_plan(self, row: sqlite3.Row, fields: Mapping[str, str]) -> None:
        run_id = row["run_id"]
        taken = self._db.maybe_one(
            "SELECT 1 FROM runs WHERE run_id <> ? AND (active_slot = 1 OR run_id IN"
            " (SELECT run_id FROM decisions WHERE kind = 'plan' AND status = 'answered' AND consumed_at IS NULL))",
            run_id,
        )
        if taken:
            raise InvalidContractError("já existe um run ativo neste Mac")
        try:
            gates = Gates(
                GateMode(fields.get("review_gate", GateMode.MANUAL)), GateMode(fields.get("uat_gate", GateMode.MANUAL))
            )
        except ValueError as error:
            raise InvalidContractError("gate deve ser manual ou auto") from error
        plan = self._db.one("SELECT * FROM plans WHERE decision_id = ?", row["decision_id"])
        self._db.execute(
            "UPDATE plans SET snapshot_json = ? WHERE decision_id = ?",
            dump(replace(load(PlanSnapshot, plan["snapshot_json"]), gates=gates)),
            row["decision_id"],
        )
        self._db.execute("UPDATE runs SET plan_revision = ? WHERE run_id = ?", plan["revision"], run_id)

    def _existing(self, run_id: str) -> Run:
        run = self.get_run(run_id)
        if run is None:
            raise InvalidContractError(f"run desconhecido: {run_id}")
        return run

    def _open(self, run_id: str, decision_id: str) -> PendingDecision:
        for decision in self.open_decisions(run_id):
            if decision.decision_id == decision_id:
                return decision
        raise StaleShaError("esta decisão já foi respondida ou substituída")

    def _supersede(self, run_id: str, kind: DecisionKind, keep: str) -> None:
        self._db.execute(
            "UPDATE decisions SET status = 'superseded'"
            " WHERE run_id = ? AND kind = ? AND status = 'open' AND decision_id <> ?",
            run_id,
            kind,
            keep,
        )

    def _insert(
        self, run_id: str, decision_id: str, kind: DecisionKind, subject: str, title: str, options: tuple[str, ...]
    ) -> None:
        """Reabre o mesmo assunto, se ele tinha sido substituído. Uma resposta dada nunca muda."""
        self._db.execute(
            "INSERT INTO decisions (decision_id, run_id, kind, subject_sha256, title, context, options_json,"
            " status, created_at) VALUES (?, ?, ?, ?, ?, '', ?, 'open', ?)"
            " ON CONFLICT (decision_id) DO UPDATE SET status = 'open' WHERE status = 'superseded'",
            decision_id,
            run_id,
            kind,
            subject,
            title,
            dump(options),
            self._db.now(),
        )
