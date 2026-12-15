"""O run, a branch e o par de SHAs identificam o trabalho verificado."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from registry_samples import FakeClock, open_world, step
from registry_samples import World as Registry
from verify_support import BASE, CMD_TEST, HEAD, OTHER, RUN_ID, FakeGit, FakeRedactor, OutWorld, World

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


def approval(sha: str = HEAD) -> dict[str, Any]:
    return {"schema_version": 2, "sha": sha, "decision": "approve", "summary": "Li tudo.", "findings": []}


@pytest.fixture
def judge(world: World, redactor: FakeRedactor) -> Judge:
    """Os dois verificadores, com um agente que aprova o que o contexto pede."""

    def run(kind: StepName, ctx: VerificationContext) -> VerdictRecord:
        step_id = f"{ctx.run.run_id}/{kind.value}/{ctx.run.round_no}/{ctx.attempt}/main"
        if kind is StepName.REVIEW:
            done = world.outcome(kind, approval(ctx.shas.head), step_id=step_id)
            return ReviewVerifier(assets_dir(), redactor).collect(ctx, (done,))
        tested = OutWorld(world, ctx.shas.head)
        tested.save()
        done = world.outcome(kind, None, step_id=step_id, shell_runs=tested.runs())
        return TestVerifier(assets_dir(), redactor, FakeGit(ctx.shas.head)).collect(
            replace(ctx, work_dir=tested.wt, commands=(CMD_TEST,)), (done,)
        )

    return run


# --------------------------------------------------------------------------- o pedido ao agente


@pytest.mark.parametrize("kind", KINDS)
def test_the_request_names_the_branch_and_both_shas(world: World, redactor: FakeRedactor, kind: StepName) -> None:
    made = ReviewVerifier if kind is StepName.REVIEW else TestVerifier
    (task,) = made(assets_dir(), redactor).next_tasks(world.ctx(), ()).tasks
    assert f"factory/{RUN_ID}" in task.prompt and HEAD in task.prompt and BASE in task.prompt
    assert "pull request" not in task.prompt and "coverage" not in task.prompt and "None" not in task.prompt


# --------------------------------------------------------------------------- o veredito


@pytest.mark.parametrize("kind", KINDS)
def test_the_verdict_is_valid_and_keeps_run_and_shas(world: World, judge: Judge, kind: StepName) -> None:
    record = judge(kind, world.ctx())
    assert record.status is VerdictStatus.VALID and record.verdict is not None, record.reason
    verdict = record.verdict
    assert (verdict.run_id, verdict.shas, verdict.decision) == (RUN_ID, SHAS, Decision.APPROVE)
    assert not any("PR" in text for text in verdict.not_verified)


@pytest.mark.parametrize(
    "output",
    [approval(OTHER), {key: value for key, value in approval().items() if key != "sha"}],
    ids=["outro SHA", "sem SHA"],
)
def test_review_output_of_another_change_is_invalid(
    world: World, redactor: FakeRedactor, output: dict[str, Any]
) -> None:
    record = ReviewVerifier(assets_dir(), redactor).collect(world.ctx(), (world.outcome(StepName.REVIEW, output),))
    assert record.status is VerdictStatus.INVALID and record.verdict is None


@pytest.mark.parametrize("kind", KINDS)
def test_answer_of_another_run_is_invalid(world: World, redactor: FakeRedactor, kind: StepName) -> None:
    other = world.outcome(kind, approval(), step_id=world.step_id(kind, "r-20261212-zzzzzz"))
    made = ReviewVerifier if kind is StepName.REVIEW else TestVerifier
    assert made(assets_dir(), redactor).collect(world.ctx(), (other,)).status is VerdictStatus.INVALID


# --------------------------------------------------------------------------- o registro


def verifying(registry: Registry) -> Lease:
    lease = registry.building()
    registry.executor.transition(lease, RunState.BUILDING, RunEvent.DEVELOPER_DONE, RunState.CHECKING, None)
    registry.executor.set_shas(lease, SHAS)
    registry.executor.transition(lease, RunState.CHECKING, RunEvent.CHECKED, RunState.VERIFYING, None)
    return lease


@pytest.mark.parametrize("kind", KINDS)
def test_the_registry_takes_it_only_for_the_same_pair(
    tmp_path: Path, world: World, judge: Judge, kind: StepName
) -> None:
    registry = open_world(tmp_path / "home", FakeClock())
    lease = verifying(registry)
    record = judge(kind, world.ctx(run=registry.run(lease)))
    registry.executor.save_step(lease, step(lease.run_id, kind, AgentRole.TESTER, sha=HEAD))
    registry.executor.save_verdict(lease, record)
    found = registry.executor.verdict(lease.run_id, kind, SHAS)
    assert found is not None and found.verdict == record.verdict
    for other in (ShaPair(OTHER, BASE), ShaPair(HEAD, OTHER)):
        assert registry.executor.verdict(lease.run_id, kind, other) is None


@pytest.mark.parametrize(
    "changes",
    [{"shas": ShaPair(OTHER, BASE)}, {"shas": ShaPair(HEAD, OTHER)}, {"run_id": "r-20261212-zzzzzz"}],
    ids=["outro head", "outra base", "outro run"],
)
@pytest.mark.parametrize("kind", KINDS)
def test_the_registry_refuses_the_verdict_of_another_change(
    tmp_path: Path, world: World, judge: Judge, kind: StepName, changes: dict[str, Any]
) -> None:
    registry = open_world(tmp_path / "home", FakeClock())
    lease = verifying(registry)
    asked = world.ctx(run=registry.run(lease))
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
