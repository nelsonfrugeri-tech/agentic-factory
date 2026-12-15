"""tester-factory: descreve a tarefa interativa e confere o que ele deixou em `.factory-out/`.

Ele roda, pelo gravador, os comandos confirmados no plano (`CMD-*`) e os cenários de aceite, e confere os riscos
assumidos. O código decide tudo a partir do que está gravado (`documents/outcome.py`): o status de cada cenário e de
cada comando, se a falha é defeito, limite conhecido ou possível limite, e o veredito. Qualquer divergência na evidência
vira INVALID, e INVALID nunca aprova. `reservations` nunca libera o UAT sozinho: o registro barra o aceite automático.
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

from factory.contracts import (
    VERDICT_SCHEMA,
    AgentOutcome,
    AgentRole,
    AgentTask,
    CriterionEvidence,
    Finding,
    LaunchMode,
    NextTasks,
    PermanentError,
    Redactor,
    RiskOutcome,
    RiskResult,
    Scenario,
    ScenarioKind,
    ScenarioStatus,
    Severity,
    ShaPair,
    StepName,
    Verdict,
    VerdictRecord,
    VerificationContext,
)
from factory.documents.commands import recorder_python
from factory.documents.outcome import Outcome, recorder_calls
from factory.documents.outcome import decide as decide_outcomes
from factory.verify.evidence import (
    OUT_DIR,
    Checked,
    attempt_files,
    check_report,
    copy_evidence,
    judge,
    load_attempts,
)
from factory.verify.verdict import (
    Invalid,
    Now,
    change_of,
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
RISKS_FILE: Final = "risks.json"
NO_TEST: Final = "o plano não tem comando de teste: os testes do projeto não foram verificados"
PROMPT: Final = (
    "Test {change} with the {skill} skill. The approved scenarios are in {scenarios}. At exactly this commit, run the "
    "project commands and the acceptance scenarios below, and only them.\n\n"
    "How to run: copy each line exactly as written, one Bash call per line, from the root of the working folder. "
    "No cd, no &&, no pipe, no redirect, no environment variable. Set the Bash timeout to 600000 ms. The recorder "
    "writes the evidence in {out}/, and the factory checks each record against the conversation the harness saved: "
    "a record made in any other way is not proof. Never edit a record. To try again, run the same line again.\n\n"
    "{commands}\n\n{scenario_lines}\n\n"
    "Then write {out}/report.json with every acceptance scenario, as the skill says (the CMD- commands do not go in "
    "it). Do not change any product file. {risks}Call finish_step when done. You give no approval: you report what "
    "you observed, and the code decides."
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

    @property
    def recorder(self) -> Path:
        return self._assets / "team-factory" / "skills" / SKILL / "scripts" / "record_scenario.py"

    def next_tasks(self, ctx: VerificationContext, done: Sequence[AgentOutcome]) -> NextTasks:
        step_id = step_id_of(ctx, StepName.TEST)
        if any(o.step_id == step_id for o in done):
            return NextTasks(tasks=())
        if not (self._assets / "team-factory" / "skills" / SKILL / "SKILL.md").is_file() or not self.recorder.is_file():
            raise PermanentError(f"a skill {SKILL} não está nos assets")
        task = AgentTask(
            step_id=step_id,
            role=AgentRole.TESTER,
            mode=LaunchMode.INTERACTIVE,
            choice=ctx.choice,
            prompt=self.prompt(ctx),
            skills=(SKILL,),
            output_schema=None,
            work_dir=ctx.work_dir,
            read_dirs=(ctx.frozen_dir, self.recorder.parent),
            tools=TOOLS,
            extra_access=(),
            session_id=session_id_of(step_id),
            resume=False,
            toolchain=ctx.toolchain,
        )
        return NextTasks(tasks=(task,))

    def prompt(self, ctx: VerificationContext) -> str:
        blocked = [s for s in ctx.commands if set(s.needs) & set(ctx.limits)]
        runnable = [s for s in ctx.commands if s not in blocked]
        commands = ["Project commands, in this order:"] if runnable else ["The plan confirmed no project command."]
        commands += [f"- {s.id}: {self.line(s)}" for s in runnable]
        commands += [f"- {s.id}: do not run it; the environment does not allow it." for s in blocked]
        acceptance = [s for s in ctx.scenarios if s.kind is ScenarioKind.ACCEPTANCE]
        lines = ["Acceptance scenarios:"] + [f"- {s.id}: {self.line(s)}" for s in acceptance]
        risks = ""
        if ctx.risks:
            listed = " ".join(f"{risk.id}: {risk.how_to_check}." for risk in ctx.risks)
            risks = (
                f"For each assumed risk, run its check and write {OUT_DIR}/{RISKS_FILE} as "
                '{"risks": [{"id": "R-01", "outcome": "happened", "observed": "what you saw"}]}, with outcome '
                "happened, not_happened or not_verified. A risk you could not check is not_verified. "
                f"Risks: {listed} "
            )
        return PROMPT.format(
            change=change_of(ctx),
            skill=SKILL,
            scenarios=ctx.frozen_dir / "scenarios.json",
            out=OUT_DIR,
            commands="\n".join(commands),
            scenario_lines="\n".join(lines),
            risks=risks,
        )

    def line(self, scenario: Scenario) -> str:
        argv = [
            recorder_python(),
            str(self.recorder),
            "--id",
            scenario.id,
            "--out-dir",
            OUT_DIR,
            "--",
            *scenario.command,
        ]
        return f"`{shlex.join(argv)}`"

    def collect(self, ctx: VerificationContext, done: Sequence[AgentOutcome]) -> VerdictRecord:
        step_id = step_id_of(ctx, StepName.TEST)
        base = f"step-{ctx.attempt}"
        copy = ctx.evidence_dir / base
        raw_path = str(copy / "report.json")
        try:
            outcome = pick_outcome(step_id, done)
            copy_evidence(ctx.work_dir, copy)
            self._check_worktree(ctx)
            calls = recorder_calls(outcome.shell_runs)
            checked = check_report(ctx, copy, base, self._redactor, calls)
            commands = tuple(self._command(ctx, copy, base, s, calls) for s in ctx.commands)
            risks = self._risks(ctx, copy)
            verdict = self._verdict(ctx, checked, commands, risks)
        except Invalid as exc:
            return invalid_record(step_id, str(exc), raw_path, self._now(), self._redactor)
        return valid_record(step_id, verdict, raw_path, self._now())

    def _check_worktree(self, ctx: VerificationContext) -> None:
        if any(p == OUT_DIR or p.startswith(f"{OUT_DIR}/") for p in ctx.changed_paths):
            raise Invalid(f"a branch altera a pasta {OUT_DIR}")
        if self._git.head(ctx.work_dir) != ctx.shas.head:
            raise Invalid("o worktree não está no SHA verificado")
        if not self._git.is_clean(ctx.work_dir, [OUT_DIR]):
            raise Invalid(f"o worktree mudou fora de {OUT_DIR}")

    def _command(
        self, ctx: VerificationContext, copy: Path, base: str, scenario: Scenario, calls: list[Any]
    ) -> tuple[CriterionEvidence, Outcome]:
        """Comando confirmado: só o código decide. Sem registro provado, o veredito é inválido (nova tentativa)."""
        if set(scenario.needs) & set(ctx.limits):
            found = judge(ctx, scenario, ())
            attempts: tuple[Any, ...] = ()
        else:
            attempts = load_attempts(ctx, copy, base, scenario, attempt_files(copy, scenario.id), calls)
            if not attempts:
                raise Invalid(f"o comando {scenario.id} (`{shlex.join(scenario.command)}`) não rodou pelo gravador")
            found = judge(ctx, scenario, attempts)
        last = attempts[-1].record if attempts else None
        observed = "não rodou" if last is None else _observed(last.exit_code, last.timed_out, last.spawn_error)
        reason = None
        if found.outcome is Outcome.SUSPECTED:
            reason = f"possível limite do ambiente; a pessoa decide: {found.signal}"
        elif found.limit is not None:
            reason = found.limit.detail
        evidence = CriterionEvidence(
            criterion=scenario.criterion,
            scenario_id=scenario.id,
            producer=None,  # o código decidiu
            status=found.status,
            expected=scenario.expected,
            observed=observed,
            reason=self._redactor.redact(reason) if reason else None,
            records=tuple(item.record for item in attempts),
            limit=found.limit,
        )
        return evidence, found.outcome

    def _risks(self, ctx: VerificationContext, copy: Path) -> tuple[RiskResult, ...]:
        """O que o tester-factory relatou de cada risco assumido. Sem relato, `not_verified`; nunca `not_happened`."""
        if not ctx.risks:
            return ()
        said: dict[str, Any] = {}
        path = copy / RISKS_FILE
        if path.is_file() and not path.is_symlink():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                entries = data["risks"]
                if not isinstance(entries, list):
                    raise TypeError
                said = {str(item["id"]): item for item in entries}
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise Invalid(f"{RISKS_FILE} ilegível") from exc
        known = {risk.id for risk in ctx.risks}
        if set(said) - known:
            raise Invalid(f"{RISKS_FILE} traz risco que não está no plano")
        results = []
        for risk in ctx.risks:
            item = said.get(risk.id)
            if item is None:
                results.append(RiskResult(risk.id, RiskOutcome.NOT_VERIFIED, "o tester-factory não relatou este risco"))
                continue
            try:
                outcome = RiskOutcome(str(item.get("outcome")))
            except ValueError as exc:
                raise Invalid(f"{RISKS_FILE}: {risk.id} com resultado desconhecido") from exc
            observed = str(item.get("observed") or "").strip() or "sem descrição"
            results.append(RiskResult(risk.id, outcome, self._redactor.redact(observed)[:600]))
        return tuple(results)

    def _verdict(
        self,
        ctx: VerificationContext,
        checked: Checked,
        commands: tuple[tuple[CriterionEvidence, Outcome], ...],
        risks: tuple[RiskResult, ...],
    ) -> Verdict:
        criteria = checked.criteria
        ran = tuple(evidence for evidence, _ in commands)
        outcomes = [*checked.outcomes, *(outcome for _, outcome in commands)]
        no_test = not any(s.id.startswith("CMD-test-") for s in ctx.commands)
        risky = any(r.outcome is not RiskOutcome.NOT_HAPPENED for r in risks)
        decision = decide_outcomes(outcomes, bool(ctx.reservations) or no_test or risky)
        failed = [c for c in (*criteria, *ran) if c.status is ScenarioStatus.FAILED]
        return Verdict(
            schema=VERDICT_SCHEMA,
            kind=StepName.TEST,
            run_id=ctx.run.run_id,
            round_no=ctx.run.round_no,
            shas=ShaPair(head=ctx.shas.head, base=ctx.shas.base),
            decision=decision,
            summary=_summary(criteria, ran),
            findings=tuple(_finding(c) for c in failed[:MAX_FINDINGS]),
            criteria=criteria,
            sessions=(),
            not_verified=_not_verified(ctx, criteria, ran, risks, checked.gaps, len(failed), no_test),
            commands=ran,
            risks=risks,
        )


def _observed(exit_code: int | None, timed_out: bool, spawn_error: str | None) -> str:
    if spawn_error:
        return f"o programa não abriu: {spawn_error[:200]}"
    return "o tempo esgotou" if timed_out else f"saiu com {exit_code}"


def _summary(criteria: tuple[CriterionEvidence, ...], commands: tuple[CriterionEvidence, ...]) -> str:
    def count(items: tuple[CriterionEvidence, ...]) -> str:
        return ", ".join(f"{sum(c.status is s for c in items)} {s.value}" for s in ScenarioStatus)

    text = f"{len(criteria)} cenários de aceite: {count(criteria)}."
    return f"{text} {len(commands)} comandos confirmados: {count(commands)}." if commands else text


def _finding(c: CriterionEvidence) -> Finding:
    scenario_id = c.scenario_id or c.criterion
    command = c.producer is None
    criterion = None if command else c.criterion
    return Finding(
        severity=Severity.BLOCKING,
        criterion=criterion,
        location=scenario_id,
        line=None,
        title=f"{'Comando' if command else 'Cenário'} {scenario_id} falhou",
        body=f"Esperado: {c.expected[:600]}\nObservado: {c.observed[:600]}",
        fingerprint=fingerprint(criterion, scenario_id),
    )


def _not_verified(
    ctx: VerificationContext,
    criteria: tuple[CriterionEvidence, ...],
    commands: tuple[CriterionEvidence, ...],
    risks: tuple[RiskResult, ...],
    gaps: tuple[str, ...],
    failed: int,
    no_test: bool,
) -> tuple[str, ...]:
    pending = tuple(
        f"{'comando' if c.producer is None else 'cenário'} {c.scenario_id}: {c.status.value}, {c.reason}"
        for c in (*commands, *criteria)
        if c.status in (ScenarioStatus.BLOCKED, ScenarioStatus.NOT_RUN)
    )
    told = tuple(
        f"risco {r.risk_id}: {'aconteceu' if r.outcome is RiskOutcome.HAPPENED else 'não verificado'}, {r.observed}"
        for r in risks
        if r.outcome is not RiskOutcome.NOT_HAPPENED
    )
    omitted = (f"{failed - MAX_FINDINGS} falhas além do limite de achados",) if failed > MAX_FINDINGS else ()
    return ((NO_TEST,) if no_test else ()) + pending + told + tuple(ctx.reservations) + gaps + omitted
