"""Os dois gates e a entrega. Aceitar confere tudo de novo: a base, a branch e os três vereditos deste par de SHAs."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Final

from factory.contracts import (
    VERIFICATION_STEPS,
    Decision,
    DecisionKind,
    Delivery,
    DependencyReport,
    DependencyStatus,
    GateMode,
    InvalidContractError,
    Run,
    RunEvent,
    RunState,
    ShaPair,
    StepName,
    VerdictRecord,
)
from factory.documents import load_scenarios
from factory.orchestrator import texts
from factory.orchestrator.auxiliary import Auxiliary
from factory.orchestrator.checking import Checking
from factory.orchestrator.decide import delivery_blockers
from factory.orchestrator.session import Session

DELIVERY_FILE: Final = "delivery.json"
Records = Mapping[StepName, VerdictRecord | None]


class Gates:
    def __init__(self, session: Session, checking: Checking, auxiliary: Auxiliary) -> None:
        self.s = session
        self.checking = checking
        self.auxiliary = auxiliary
        # O par que a pessoa aceitou no UAT. `Answers` o lê do registro a cada volta do laço.
        self.accepted: ShaPair | None = None

    def advance(self, run: Run) -> bool:
        """Manual espera a pessoa; auto só segue se ela escolheu auto no form do plano."""
        if run.shas is None or run.plan is None:
            raise InvalidContractError("gate sem plano ou sem SHAs conferidos")
        if self.accepted == run.shas:
            self.s.forget_checks()  # no aceite, a base e a branch são lidas agora, e não daqui a pouco
        if self.checking.moved(run):
            return True
        records = {kind: self.s.registry.verdict(run.run_id, kind, run.shas) for kind in VERIFICATION_STEPS}
        reserved = any(r.verdict.decision is Decision.RESERVATIONS for r in records.values() if r and r.verdict)
        if run.state is RunState.REVIEW_GATE:
            return self._review(run, run.shas, run.plan.gates.review_gate, reserved)
        return self._uat(run, run.shas, run.plan.gates.uat_gate, reserved, records)

    def _review(self, run: Run, shas: ShaPair, mode: GateMode, reserved: bool) -> bool:
        kind = DecisionKind.REVIEW_GATE
        if mode is GateMode.AUTO:
            self.s.registry.auto_gate(self.s.lease, kind, shas)
            self.s.go(RunEvent.GATE_ACCEPTED, RunState.UAT_GATE)
            return True
        if not self._asked(run, kind):
            title = "Nenhum verificador reprovou, mas há ressalvas" if reserved else "Os três verificadores aprovaram"
            context = (
                f"Branch `{run.branch}`, commit {shas.head}. Recusar devolve ao developer-factory com o seu comentário."
            )
            self.s.open_gate(kind, run, f"{title}. Pode seguir?", context)
        return False

    def _uat(self, run: Run, shas: ShaPair, mode: GateMode, reserved: bool, records: Records) -> bool:
        kind = DecisionKind.UAT_GATE
        auto = mode is GateMode.AUTO and not reserved  # com ressalva, quem aceita é a pessoa
        if not auto and self.accepted != shas and self._asked(run, kind):
            return False
        delivery = self._delivery(run, shas, records)
        self.s.folder.report(DELIVERY_FILE, delivery)
        if auto:
            self.s.registry.auto_gate(self.s.lease, kind, shas)
        elif self.accepted != shas:
            scenarios = load_scenarios(self.s.frozen(run) / "scenarios.json")
            main = next(item for item in scenarios if item.main)
            title = "Você já testou? Aceitar encerra o run com a branch pronta"
            self.s.open_gate(kind, run, title, texts.uat_question(delivery, main, mode is GateMode.AUTO, scenarios))
            return False
        self.auxiliary.close(run)
        self.s.go(RunEvent.GATE_ACCEPTED, RunState.DELIVERED, f"A branch {run.branch} está pronta.")
        return True

    def _asked(self, run: Run, kind: DecisionKind) -> bool:
        return any(decision.kind is kind for decision in self.s.registry.open_decisions(run.run_id))

    def _delivery(self, run: Run, shas: ShaPair, records: Records) -> Delivery:
        blockers = delivery_blockers(run, records)
        if blockers:
            self.s.event("delivery_blocked", f"{shas.head}-{run.round_no}", {"problems": list(blockers)})
            context = "\n".join(f"- {text}" for text in blockers)
            self.s.ask(DecisionKind.UNFORESEEN, f"delivery-{shas.head}", "A entrega foi barrada", context)
        verdicts = [record.verdict for record in records.values() if record and record.verdict]
        checked = self.s.folder.load(f"dependencies/{shas.head}")
        return Delivery(
            branch=run.branch,
            shas=shas,
            worktree=Path(self.s.folder.load("worktree")["path"]),
            commands=tuple(item for verdict in verdicts for item in verdict.commands),
            criteria=tuple(item for verdict in verdicts for item in verdict.criteria),
            risks=tuple(item for verdict in verdicts for item in verdict.risks),
            dependencies=checked
            and DependencyReport(DependencyStatus(checked["status"]), checked["problems"], checked["subject_sha256"]),
            not_verified=texts.not_verified(verdicts),
        )
