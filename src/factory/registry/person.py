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
    Project,
    ProjectCommands,
    RiskKind,
    Run,
    RunState,
    StaleShaError,
)
from factory.registry.codec import dump, iso, load, parse_time, sha256
from factory.registry.reader import Reader, load_options

# A pessoa lê estas opções no form, então elas ficam em português.
APPROVE_PLAN = "aprovar"
CONFIRM_CANCEL = "encerrar"
RISK_ACCEPTED = "assumido"  # B-11: o form manda `risk:<ID>` com este valor para cada risco marcado
CONFIRMED_RISKS = (RiskKind.SECURITY, RiskKind.DATA_LOSS)
_ID_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
_FEATURE = re.compile(r"[0-9]{3}-[a-z0-9][a-z0-9-]*")
_SHA1 = re.compile(r"[0-9a-f]{40}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
# Um run ocupa o Mac desde a aprovação do plano, ainda que nenhum executor a tenha lido.
_BUSY = (
    "(active_slot = 1 OR run_id IN"
    " (SELECT run_id FROM decisions WHERE kind = 'plan' AND status = 'answered' AND consumed_at IS NULL))"
)


class SqlitePersonRegistry(Reader):
    # ------------------------------------------------------------------- projeto

    def find_project(self, path: Path, root_commit: str) -> Project | None:
        row = self._at(path) or self._moved(root_commit)
        return None if row is None else _project(row)

    def save_project(self, path: Path, root_commit: str) -> Project:
        if not path.is_absolute() or (root_commit and not _SHA1.fullmatch(root_commit)):
            raise InvalidContractError("projeto exige o caminho completo e o SHA do primeiro commit")
        with self._db.write():
            row = self._at(path)
            if row is None and (row := self._moved(root_commit)) is not None:
                self._refuse_move(row)
            project_id = row["project_id"] if row else f"p-{_random(12)}"
            if row is None:
                self._db.execute(
                    "INSERT INTO projects (project_id, path, root_commit, created_at) VALUES (?, ?, ?, ?)",
                    project_id,
                    str(path),
                    root_commit,
                    self._db.now(),
                )
            else:
                self._db.execute(
                    "UPDATE projects SET path = ?, root_commit = ? WHERE project_id = ?",
                    str(path),
                    root_commit,
                    project_id,
                )
            return self._project(project_id)

    def approve_constitution(self, project_id: str, sha256: str, client_name: str) -> Project:
        if not _SHA256.fullmatch(sha256):
            raise InvalidContractError("a constitution é aprovada pelo SHA-256 do arquivo")
        with self._db.write():
            self._db.execute(
                "UPDATE projects SET constitution_sha256 = ?, constitution_client = ?, constitution_approved_at = ?"
                " WHERE project_id = ?",
                sha256,
                client_name,
                self._db.now(),
                project_id,
            )
            return self._project(project_id)

    def last_commands(self, project_id: str) -> ProjectCommands | None:
        row = self._db.maybe_one(
            "SELECT snapshot_json FROM plans JOIN runs USING (run_id) JOIN decisions USING (decision_id)"
            " WHERE project_id = ? AND status = 'answered' ORDER BY answered_at DESC, plans.rowid DESC LIMIT 1",
            project_id,
        )
        return None if row is None else load(PlanSnapshot, row[0]).commands

    def _at(self, path: Path) -> sqlite3.Row | None:
        return self._db.maybe_one("SELECT * FROM projects WHERE path = ?", str(path))

    def _moved(self, root_commit: str) -> sqlite3.Row | None:
        """O único projeto com este primeiro commit, se a pasta dele sumiu. Com outro candidato, é cópia."""
        rows = self._db.all("SELECT * FROM projects WHERE root_commit = ? AND root_commit <> ''", root_commit)
        return rows[0] if len(rows) == 1 and _gone(Path(rows[0]["path"])) else None

    def _refuse_move(self, row: sqlite3.Row) -> None:
        busy = f"SELECT run_id FROM runs WHERE project_id = ? AND {_BUSY}"  # noqa: S608
        if run := self._db.maybe_one(busy, row["project_id"]):
            raise InvalidContractError(
                f"a pasta do projeto foi movida durante o run {run[0]}; devolva a pasta para {row['path']}"
            )

    def _project(self, project_id: str) -> Project:
        row = self._db.maybe_one("SELECT * FROM projects WHERE project_id = ?", project_id)
        if row is None:
            raise InvalidContractError(f"projeto desconhecido: {project_id}")
        return _project(row)

    # ------------------------------------------------------------------- run

    def create_draft(self, project_id: str, repo_path: Path, feature: str, goal: str, base_branch: str) -> Run:
        if not _FEATURE.fullmatch(feature) or not goal.strip() or not base_branch:
            raise InvalidContractError("o rascunho exige feature NNN-nome, objetivo e branch base")
        run_id = f"r-{self._db.clock.now():%Y%m%d}-{_random(6)}"
        with self._db.write():
            self._project(project_id)
            if self._db.maybe_one("SELECT 1 FROM runs WHERE active_slot = 1"):
                raise InvalidContractError("já existe um run ativo neste Mac")
            now = self._db.now()
            self._db.execute(
                "INSERT INTO runs (run_id, project_id, repo_path, feature, goal, base_branch, state, branch,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?)",
                run_id,
                project_id,
                str(repo_path),
                feature,
                goal,
                base_branch,
                f"factory/{run_id}",
                now,
                now,
            )
        return self._existing(run_id)

    def set_goal(self, run_id: str, goal: str) -> Run:
        if not goal.strip() or "\n" in goal or "\r" in goal:
            raise InvalidContractError("o objetivo é uma frase, em uma linha")
        with self._db.write():
            run = self._existing(run_id)
            if run.state is not RunState.DRAFT or run.plan is not None:  # o plano aprovado congela o objetivo
                raise InvalidContractError("o objetivo só muda enquanto o plano não foi aprovado")
            self._db.execute(
                "UPDATE runs SET goal = ?, updated_at = ? WHERE run_id = ?", goal.strip(), self._db.now(), run_id
            )
        return self._existing(run_id)

    def draft_of(self, project_id: str) -> Run | None:
        row = self._db.maybe_one(
            "SELECT run_id FROM runs WHERE project_id = ? AND state = 'draft' ORDER BY created_at DESC, rowid DESC"
            " LIMIT 1",
            project_id,
        )
        return None if row is None else self.get_run(row[0])

    def last_ended(self, project_id: str) -> Run | None:
        row = self._db.maybe_one(
            "SELECT run_id FROM runs WHERE project_id = ? AND state IN ('delivered', 'not_delivered', 'cancelled')"
            " ORDER BY updated_at DESC, rowid DESC LIMIT 1",
            project_id,
        )
        return None if row is None else self.get_run(row[0])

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
        if self._db.maybe_one(f"SELECT 1 FROM runs WHERE run_id <> ? AND {_BUSY}", run_id):  # noqa: S608
            raise InvalidContractError("já existe um run ativo neste Mac")
        try:
            gates = Gates(
                GateMode(fields.get("review_gate", GateMode.MANUAL)), GateMode(fields.get("uat_gate", GateMode.MANUAL))
            )
        except ValueError as error:
            raise InvalidContractError("gate deve ser manual ou auto") from error
        plan = self._db.one("SELECT * FROM plans WHERE decision_id = ?", row["decision_id"])
        snapshot = load(PlanSnapshot, plan["snapshot_json"])
        missing = [
            risk.id
            for risk in snapshot.risks
            if risk.kind in CONFIRMED_RISKS and fields.get(f"risk:{risk.id}") != RISK_ACCEPTED
        ]
        if missing:
            raise InvalidContractError(f"falta a confirmação da pessoa para o risco {', '.join(missing)}")
        self._db.execute(
            "UPDATE plans SET snapshot_json = ? WHERE decision_id = ?",
            dump(replace(snapshot, gates=gates)),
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


def _random(size: int) -> str:
    return "".join(secrets.choice(_ID_ALPHABET) for _ in range(size))


def _gone(path: Path) -> bool:
    """Só o que o sistema diz que não existe. Pasta sem permissão de leitura continua lá."""
    try:
        path.stat()
    except FileNotFoundError, NotADirectoryError:
        return True
    except OSError:
        return False
    return False


def _project(row: sqlite3.Row) -> Project:
    approved = row["constitution_approved_at"]
    return Project(
        project_id=row["project_id"],
        path=Path(row["path"]),
        root_commit=row["root_commit"],
        constitution_sha256=row["constitution_sha256"],
        constitution_approved_at=parse_time(approved) if approved else None,
    )
