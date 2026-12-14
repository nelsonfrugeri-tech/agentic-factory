"""tester-factory: descreve a tarefa interativa e confere o que ele deixou em `.factory-out/`.

Só cenários `acceptance` entram. A decisão sai dos status conferidos: todos `passed` aprova, algum `failed` reprova e
o resto é inconclusivo. Qualquer divergência na evidência vira INVALID, e INVALID nunca aprova.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Final

from factory.contracts import (
    VERDICT_SCHEMA,
    AgentOutcome,
    AgentRole,
    AgentTask,
    CriterionEvidence,
    Decision,
    Finding,
    LaunchMode,
    NextTasks,
    PermanentError,
    Redactor,
    ScenarioStatus,
    Severity,
    ShaPair,
    StepName,
    Verdict,
    VerdictRecord,
    VerificationContext,
)
from factory.verify.evidence import OUT_DIR, Checked, check_report, copy_evidence
from factory.verify.verdict import (
    Invalid,
    Now,
    fingerprint,
    invalid_record,
    pick_outcome,
    session_id_of,
    step_id_of,
    utc_now,
    valid_record,
)
from factory.verify.worktree import LocalGit, WorktreeGit

SKILL: Final = "acceptance-testing"
TOOLS: Final = ("read", "search", "edit", "shell", "factory")
MAX_FINDINGS: Final = 20
PROMPT: Final = (
    "Test the pull request at commit {sha} with the {skill} skill. The approved scenarios are in {scenarios}. Run only "
    "the scenarios whose kind is acceptance, through the user interface, at exactly this commit. Write report.json "
    "and every evidence record under {out}/ at the root of the working folder. Do not change any product file. "
    "Call finish_step when done. You give no approval: you report what you observed."
)


class TestVerifier:
    __test__ = False  # o pytest não deve tratar esta classe como teste

    def __init__(self, assets: Path, redactor: Redactor, git: WorktreeGit | None = None, now: Now = utc_now) -> None:
        self._assets = assets
        self._redactor = redactor
        self._git = git or LocalGit()
        self._now = now

    @property
    def kind(self) -> StepName:
        return StepName.TEST

    def next_tasks(self, ctx: VerificationContext, done: Sequence[AgentOutcome]) -> NextTasks:
        step_id = step_id_of(ctx, StepName.TEST)
        if any(o.step_id == step_id for o in done):
            return NextTasks(tasks=())
        if not (self._assets / "team-factory" / "skills" / SKILL / "SKILL.md").is_file():
            raise PermanentError(f"a skill {SKILL} não está nos assets")
        scenarios = ctx.frozen_dir / "scenarios.json"
        prompt = PROMPT.format(sha=ctx.shas.head, skill=SKILL, scenarios=scenarios, out=OUT_DIR)
        task = AgentTask(
            step_id=step_id,
            role=AgentRole.TESTER,
            mode=LaunchMode.INTERACTIVE,
            choice=ctx.choice,
            prompt=prompt,
            skills=(SKILL,),
            output_schema=None,
            work_dir=ctx.work_dir,
            read_dirs=(ctx.frozen_dir,),
            tools=TOOLS,
            extra_access=(),
            session_id=session_id_of(step_id),
            resume=False,
        )
        return NextTasks(tasks=(task,))

    def collect(self, ctx: VerificationContext, done: Sequence[AgentOutcome]) -> VerdictRecord:
        step_id = step_id_of(ctx, StepName.TEST)
        base = f"step-{ctx.attempt}"
        copy = ctx.evidence_dir / base
        raw_path = str(copy / "report.json")
        try:
            pick_outcome(step_id, done)
            copy_evidence(ctx.work_dir, copy)
            self._check_worktree(ctx)
            checked = check_report(ctx, copy, base, self._redactor)
            verdict = self._verdict(ctx, checked)
        except Invalid as exc:
            return invalid_record(step_id, str(exc), raw_path, self._now(), self._redactor)
        return valid_record(step_id, verdict, raw_path, self._now())

    def _check_worktree(self, ctx: VerificationContext) -> None:
        if any(p == OUT_DIR or p.startswith(f"{OUT_DIR}/") for p in ctx.changed_paths):
            raise Invalid(f"o PR altera a pasta {OUT_DIR}")
        if self._git.head(ctx.work_dir) != ctx.shas.head:
            raise Invalid("o worktree não está no SHA do PR")
        if not self._git.is_clean(ctx.work_dir, [OUT_DIR]):
            raise Invalid(f"o worktree mudou fora de {OUT_DIR}")

    def _verdict(self, ctx: VerificationContext, checked: Checked) -> Verdict:
        if ctx.run.pr is None:
            raise Invalid("o run ainda não tem PR")
        criteria = checked.criteria
        count = {s: sum(c.status is s for c in criteria) for s in ScenarioStatus}
        failed = [c for c in criteria if c.status is ScenarioStatus.FAILED]
        if failed:
            decision = Decision.REJECT
        elif count[ScenarioStatus.PASSED] == len(criteria):
            decision = Decision.APPROVE
        else:
            decision = Decision.INCONCLUSIVE
        return Verdict(
            schema=VERDICT_SCHEMA,
            kind=StepName.TEST,
            run_id=ctx.run.run_id,
            round_no=ctx.run.round_no,
            pr=ctx.run.pr,
            shas=ShaPair(head=ctx.shas.head, base=ctx.shas.base),
            decision=decision,
            summary=_summary(len(criteria), count),
            findings=tuple(_finding(c) for c in failed[:MAX_FINDINGS]),
            criteria=criteria,
            sessions=(),
            not_verified=_not_verified(criteria, checked.gaps, len(failed)),
        )


def _summary(total: int, count: dict[ScenarioStatus, int]) -> str:
    parts = ", ".join(f"{count[s]} {s.value}" for s in ScenarioStatus)
    return f"{total} cenários de aceite: {parts}."


def _finding(c: CriterionEvidence) -> Finding:
    scenario_id = c.scenario_id or c.criterion
    return Finding(
        severity=Severity.BLOCKING,
        criterion=c.criterion,
        location=scenario_id,
        line=None,
        title=f"Cenário {scenario_id} falhou",
        body=f"Esperado: {c.expected[:600]}\nObservado: {c.observed[:600]}",
        fingerprint=fingerprint(c.criterion, scenario_id),
    )


def _not_verified(criteria: tuple[CriterionEvidence, ...], gaps: tuple[str, ...], failed: int) -> tuple[str, ...]:
    pending = tuple(
        f"cenário {c.scenario_id}: {c.status.value}, {c.reason}"
        for c in criteria
        if c.status in (ScenarioStatus.BLOCKED, ScenarioStatus.NOT_RUN)
    )
    omitted = (f"{failed - MAX_FINDINGS} falhas além do limite de achados",) if failed > MAX_FINDINGS else ()
    return pending + gaps + omitted
