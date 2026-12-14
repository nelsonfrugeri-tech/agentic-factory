"""Os dois gates e o merge. O merge confere tudo de novo, mesmo com o gate aceito."""

from __future__ import annotations

from typing import Final

from factory.contracts import (
    VERIFICATION_STEPS,
    ActionKind,
    DecisionKind,
    GateMode,
    InvalidContractError,
    MergeOutcome,
    PermanentError,
    Run,
    RunEvent,
    RunState,
    StaleShaError,
    StepName,
)
from factory.orchestrator.decide import merge_blockers
from factory.orchestrator.publish import Publish
from factory.orchestrator.session import Session

_TITLES: Final = {
    DecisionKind.REVIEW_GATE: "Os três verificadores aprovaram. Pode seguir?",
    DecisionKind.UAT_GATE: "Você já testou? Aceitar faz o merge e instala no seu Mac",
}


class Merge:
    def __init__(self, session: Session, publish: Publish) -> None:
        self.s = session
        self.publish = publish

    def gate(self, run: Run) -> bool:
        """Manual espera a pessoa; auto só segue se ela escolheu auto no form do plano."""
        if run.shas is None or run.plan is None:
            raise InvalidContractError("gate sem plano ou sem PR")
        if self.publish.moved(run):
            return True
        kind = DecisionKind(run.state.value)
        gates = run.plan.gates
        mode = gates.review_gate if kind is DecisionKind.REVIEW_GATE else gates.uat_gate
        if mode is GateMode.AUTO:
            self.s.registry.auto_gate(self.s.lease, kind, run.shas)
            self.s.go(RunEvent.GATE_ACCEPTED, NEXT_OF_GATE[kind])
            return True
        if not any(decision.kind is kind for decision in self.s.registry.open_decisions(run.run_id)):
            context = f"PR {run.pr}, commit {run.shas.head}. Recusar devolve ao developer-factory com o seu comentário."
            self.s.open_gate(kind, run, _TITLES[kind], context)
        return False

    def advance(self, run: Run) -> bool:
        if run.shas is None or run.pr is None:
            raise InvalidContractError("merge sem PR")
        github, shas, number = self.s.ports.github, run.shas, run.pr
        pr = github.get_pr(self.s.github_project, number)
        if pr.merged:
            return self._merged(run, pr.shas.head, pr.merge_sha)
        self.s.forget_checks()
        if self.publish.moved(run):
            return True
        records = {kind: self.s.registry.verdict(run.run_id, kind, shas) for kind in VERIFICATION_STEPS}
        blockers = merge_blockers(run, pr, records)
        if blockers:
            self.s.event("merge_blocked", f"{shas.head}-{run.round_no}", {"problems": list(blockers)})
            title, context = "O merge foi barrado", "\n".join(f"- {text}" for text in blockers)
            self.s.ask(DecisionKind.UNFORESEEN, f"merge-{shas.head}", title, context)

        def find() -> str | None:
            found = github.get_pr(self.s.github_project, number)
            if found.merged and found.shas.head != shas.head:
                raise PermanentError("o PR foi mesclado com outro commit")
            return found.merge_sha if found.merged else None

        def act() -> str:
            outcome = github.merge(self.s.github_project, number, shas)
            if outcome is MergeOutcome.HEAD_MOVED:
                raise StaleShaError("o PR ou a base mudou na hora do merge")
            if outcome is MergeOutcome.NOT_ALLOWED:
                raise PermanentError("o GitHub não permitiu o merge; confira as regras da branch base")
            return github.get_pr(self.s.github_project, number).merge_sha or ""

        key = self.s.key(StepName.MERGE, shas.head, ActionKind.MERGE, shas.base[:12])
        merge_sha = self.s.perform(key, f"{number}\n{shas.head}\n{shas.base}", find, act)
        return self._merged(run, shas.head, merge_sha)

    def _merged(self, run: Run, head: str, merge_sha: str | None) -> bool:
        started = [r for r in self.s.registry.unfinished_actions(run.run_id) if r.key.kind is ActionKind.MERGE]
        if run.shas is None or head != run.shas.head or not merge_sha:
            raise PermanentError("o PR foi mesclado com um commit que a factory não verificou")
        for record in started:  # o merge saiu, e a queda veio antes do registro
            self.s.perform(record.key, f"{run.pr}\n{run.shas.head}\n{run.shas.base}", lambda: merge_sha, lambda: "")
        self.s.folder.save("merge", {"sha": merge_sha})
        self.s.go(RunEvent.MERGED, RunState.DELIVERING)
        return True


NEXT_OF_GATE: Final = {
    DecisionKind.REVIEW_GATE: RunState.UAT_GATE,
    DecisionKind.UAT_GATE: RunState.MERGING,
}
