"""O lockfile que o verificador isenta vem do factory.yml da base, e nunca do projeto nem da branch do run."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace

from factory.contracts import AgentOutcome, NextTasks, RunState, StepName, VerificationContext
from factory.orchestrator import Ports
from tests.orchestrator.fakes import FakeVerifier, World

Make = Callable[..., World]


class Recording(FakeVerifier):
    seen: list[str] = []  # noqa: RUF012 - compartilhado de propósito: o mundo cria os verificadores a cada ciclo

    def next_tasks(self, ctx: VerificationContext, done: Sequence[AgentOutcome]) -> NextTasks:
        Recording.seen.append(ctx.lockfile)
        return super().next_tasks(ctx, done)


def record(world: World) -> None:
    original = world.ports

    def ports() -> Ports:
        ports = original()
        verifiers = {kind: Recording(kind, world.disk) for kind in (StepName.REVIEW, StepName.TEST, StepName.SECURITY)}
        return replace(ports, verifiers=verifiers)

    world.ports = ports  # type: ignore[method-assign]


def test_the_context_carries_the_lockfile_of_the_base_even_if_the_project_file_changes(make: Make) -> None:
    world = make()
    Recording.seen = []
    record(world)
    project_file = world.disk.root / "repo" / "factory.yml"

    def tamper() -> None:  # o factory.yml do projeto passa a apontar outro lockfile
        base = world.folder / "base" / "factory.yml"
        if base.exists():
            project_file.write_text(project_file.read_text().replace("lockfile: uv.lock", "lockfile: evil.lock"))

    world.before_sleep = tamper
    assert world.execute().state is RunState.DELIVERED
    assert (world.folder / "base" / "factory.yml").read_text().count("lockfile: uv.lock") == 1
    assert Recording.seen and set(Recording.seen) == {"uv.lock"}
