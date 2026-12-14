"""Verificar sem pull request: o run, a branch e o par de SHAs identificam o trabalho."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from registry_samples import FakeClock, open_world, step
from registry_samples import World as Registry
from verify_support import BASE, HEAD, OTHER, RUN_ID, FakeGit, FakeRedactor, OutWorld, World

from factory.assets import assets_dir
from factory.contracts import (
    AgentRole,
    Decision,
    FactoryError,
    Lease,
    RunEvent,
    RunState,
    ShaPair,
    StaleShaError,
    StepName,
    VerdictRecord,
    VerdictStatus,
    VerificationContext,
)
from factory.verify import ReviewVerifier, TestVerifier

SHAS = ShaPair(HEAD, BASE)
KINDS = [StepName.REVIEW, StepName.TEST]
Judge = Callable[[StepName, VerificationContext], VerdictRecord]


def approval(pr: int | None, sha: str = HEAD) -> dict[str, Any]:
    return {"schema_version": 2, "pr": pr, "sha": sha, "decision": "approve", "summary": "Li tudo.", "findings": []}


@pytest.fixture
def local(world: World) -> World:
    """Run sem PR, com a pasta que o git local monta: sem título nem corpo."""
    world.pr = None
    (world.snapshot / "pr.md").unlink()
    return world


@pytest.fixture
def judge(world: World, redactor: FakeRedactor) -> Judge:
    """Os dois verificadores, com um agente que aprova o que o contexto pede."""

    def run(kind: StepName, ctx: VerificationContext) -> VerdictRecord:
        step_id = f"{ctx.run.run_id}/{kind.value}/{ctx.run.round_no}/{ctx.attempt}/main"
        if kind is StepName.REVIEW:
            done = world.outcome(kind, approval(ctx.run.pr, ctx.shas.head), step_id=step_id)
            return ReviewVerifier(assets_dir(), redactor).collect(ctx, (done,))
        tested = OutWorld(world, ctx.shas.head)
        tested.save()
        done = world.outcome(kind, None, step_id=step_id)
        return TestVerifier(assets_dir(), redactor, FakeGit(ctx.shas.head)).collect(
            replace(ctx, work_dir=tested.wt), (done,)
        )

    return run


# --------------------------------------------------------------------------- o pedido ao agente


@pytest.mark.parametrize("kind", KINDS)
def test_the_request_names_the_branch_and_both_shas(local: World, redactor: FakeRedactor, kind: StepName) -> None:
    made = ReviewVerifier if kind is StepName.REVIEW else TestVerifier
    (task,) = made(assets_dir(), redactor).next_tasks(local.ctx(), ()).tasks
    assert f"factory/{RUN_ID}" in task.prompt and HEAD in task.prompt and BASE in task.prompt
    assert "pull request" not in task.prompt and "pr.md" not in task.prompt and "None" not in task.prompt


def test_the_review_input_has_no_pr_text(local: World, redactor: FakeRedactor) -> None:
    reviewer = ReviewVerifier(assets_dir(), redactor)
    (task,) = reviewer.next_tasks(local.ctx(), ()).tasks
    assert not (local.input / "pr.md").exists() and (local.input / "pr.diff").is_file()
    assert json.loads((local.input / "index.json").read_text())["pr"] is None
    assert "pr null" in task.prompt


# --------------------------------------------------------------------------- o veredito


@pytest.mark.parametrize("kind", KINDS)
def test_the_verdict_is_valid_and_keeps_run_and_shas(local: World, judge: Judge, kind: StepName) -> None:
    record = judge(kind, local.ctx())
    assert record.status is VerdictStatus.VALID and record.verdict is not None, record.reason
    verdict = record.verdict
    assert (verdict.pr, verdict.run_id, verdict.shas, verdict.decision) == (None, RUN_ID, SHAS, Decision.APPROVE)
    assert not any("PR" in text for text in verdict.not_verified)


@pytest.mark.parametrize(
    ("pr", "output"),
    [(None, approval(12)), (12, approval(None)), (None, approval(None, OTHER))],
    ids=["com PR em run sem PR", "sem PR em run com PR", "outro SHA"],
)
def test_review_output_of_another_change_is_invalid(
    world: World, redactor: FakeRedactor, pr: int | None, output: dict[str, Any]
) -> None:
    world.pr = pr
    record = ReviewVerifier(assets_dir(), redactor).collect(world.ctx(), (world.outcome(StepName.REVIEW, output),))
    assert record.status is VerdictStatus.INVALID and record.verdict is None


@pytest.mark.parametrize("field", ["pr", "sha"])
def test_review_output_must_say_what_it_judged(local: World, redactor: FakeRedactor, field: str) -> None:
    output = {key: value for key, value in approval(None).items() if key != field}
    record = ReviewVerifier(assets_dir(), redactor).collect(local.ctx(), (local.outcome(StepName.REVIEW, output),))
    assert record.status is VerdictStatus.INVALID and field in (record.reason or "")


@pytest.mark.parametrize("kind", KINDS)
def test_answer_of_another_run_is_invalid(local: World, redactor: FakeRedactor, kind: StepName) -> None:
    other = local.outcome(kind, approval(None), step_id=local.step_id(kind, "r-20261212-zzzzzz"))
    made = ReviewVerifier if kind is StepName.REVIEW else TestVerifier
    assert made(assets_dir(), redactor).collect(local.ctx(), (other,)).status is VerdictStatus.INVALID


# --------------------------------------------------------------------------- o registro


def verifying(registry: Registry, pr: int | None = None) -> Lease:
    lease = registry.building()
    registry.executor.transition(lease, RunState.BUILDING, RunEvent.DEVELOPER_DONE, RunState.CHECKING, None)
    registry.executor.set_shas(lease, SHAS, pr)
    registry.executor.transition(lease, RunState.CHECKING, RunEvent.CHECKED, RunState.VERIFYING, None)
    return lease


@pytest.mark.parametrize("kind", KINDS)
def test_the_registry_takes_it_only_for_the_same_pair_without_pr(
    tmp_path: Path, local: World, judge: Judge, kind: StepName
) -> None:
    registry = open_world(tmp_path / "home", FakeClock())
    lease = verifying(registry)
    record = judge(kind, local.ctx(run=registry.run(lease)))
    registry.executor.save_step(lease, step(lease.run_id, kind, AgentRole.TESTER, sha=HEAD))
    registry.executor.save_verdict(lease, record)
    found = registry.executor.verdict(lease.run_id, kind, SHAS)
    assert found is not None and found.verdict == record.verdict
    for other in (ShaPair(OTHER, BASE), ShaPair(HEAD, OTHER)):
        assert registry.executor.verdict(lease.run_id, kind, other) is None
    registry.executor.set_shas(lease, SHAS, 12)  # o mesmo run ganha um PR: a aprovação anterior não serve
    assert registry.executor.verdict(lease.run_id, kind, SHAS) is None


@pytest.mark.parametrize(
    ("run_pr", "changes"),
    [
        (12, {}),
        (None, {"pr": 12}),
        (None, {"shas": ShaPair(OTHER, BASE)}),
        (None, {"shas": ShaPair(HEAD, OTHER)}),
        (None, {"run_id": "r-20261212-zzzzzz"}),
    ],
    ids=["sem PR em run com PR", "com PR em run sem PR", "outro head", "outra base", "outro run"],
)
@pytest.mark.parametrize("kind", KINDS)
def test_the_registry_refuses_the_verdict_of_another_change(
    tmp_path: Path, local: World, judge: Judge, kind: StepName, run_pr: int | None, changes: dict[str, Any]
) -> None:
    registry = open_world(tmp_path / "home", FakeClock())
    lease = verifying(registry, run_pr)
    asked = local.ctx(run=replace(registry.run(lease), pr=None))
    if "shas" in changes:
        asked = replace(asked, shas=changes["shas"])
    else:
        asked = replace(asked, run=replace(asked.run, **changes))
    record = judge(kind, asked)  # verificação honesta e completa, só que de outra mudança
    assert record.status is VerdictStatus.VALID, record.reason
    registry.executor.save_step(lease, step(lease.run_id, kind, AgentRole.TESTER, sha=HEAD))
    mine = replace(record, step_id=f"{lease.run_id}/{kind}/1/1/main")
    with pytest.raises(FactoryError) as refused:
        registry.executor.save_verdict(lease, mine)
    assert "run_id" in changes or isinstance(refused.value, StaleShaError)
    assert registry.executor.verdict(lease.run_id, kind, SHAS) is None
