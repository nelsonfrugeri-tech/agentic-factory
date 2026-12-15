"""O que o executor entrega a cada verificador e a cada agente: comandos, limites, lockfile, cache e cabeçalho.

Tudo vem do plano aprovado e congelado. Mudar o plano solto no projeto depois da aprovação não muda nada.
"""

from __future__ import annotations

from collections.abc import Callable

from factory.contracts import DecisionKind, RunState
from tests.orchestrator.fakes import FEATURE, World

Make = Callable[..., World]
COMMANDS = ["CMD-install", "CMD-test-1", "CMD-check-1"]


def contexts(world: World, kind: str) -> list[dict[str, object]]:
    return [item for item in world.disk.effects("context") if item["step"] == kind]


def test_the_context_comes_from_the_approved_plan_even_if_the_loose_plan_changes(make: Make) -> None:
    world = make()
    loose = world.repo / "specs" / FEATURE / "plan.md"

    def tamper() -> None:  # o plano solto passa a pedir outro programa
        loose.write_text(loose.read_text().replace("`uv sync`", "`pip install .`"))

    world.before_sleep = tamper
    assert world.execute().state is RunState.DELIVERED
    for kind in ("review", "test", "security"):
        (seen,) = contexts(world, kind)
        assert seen["commands"] == COMMANDS and seen["lockfile"] == "uv.lock"
        assert seen["limits"] == [] and seen["accepted"] == [] and seen["reservations"] == []


def test_each_step_has_its_own_cache_and_the_reviewer_gets_none(make: Make) -> None:
    world = make()
    caches: dict[str, object] = {}

    def look() -> None:
        for item in world.disk.effects("context"):
            caches[str(item["step"])] = item["cache"]

    world.before_sleep = look
    assert world.execute().state is RunState.DELIVERED
    look()
    root = world.disk.home / "cache" / world.run_id / "steps"
    assert caches == {"review": None, "test": str(root / "test"), "security": str(root / "security")}


def test_the_cache_of_the_run_is_removed_when_the_run_ends(make: Make) -> None:
    world = make()
    assert world.execute().state is RunState.DELIVERED
    used = {str(item["cache"]) for item in world.disk.effects("toolchain")}
    root = world.disk.home / "cache" / world.run_id / "steps"
    assert used == {str(root / name) for name in ("build", "test", "security")}
    assert not (world.disk.home / "cache" / world.run_id).exists()
    assert not any(item["online"] for item in world.disk.effects("toolchain"))


def test_a_limit_of_the_harness_reaches_every_verifier_and_is_asked_once_per_run(make: Make) -> None:
    world = make(harness_limits=["local_port"])
    assert world.execute().state is RunState.DELIVERED
    assert all(item["limits"] == ["local_port"] for item in world.disk.effects("context"))
    assert len(world.disk.effects("probe")) == 1


def test_every_new_agent_starts_with_the_goal_and_the_confirmed_commands(make: Make) -> None:
    world = make(script={"developer-factory": ["fix", "ok"]})
    world.execute()
    starts = world.disk.effects("agent_start")
    assert starts
    for start in starts:
        prompt = str(start["prompt"])
        if start["resume"]:
            assert "# Goal of this work" not in prompt  # quem retoma já leu
            continue
        assert prompt.startswith("# Goal of this work, confirmed by the person\n\nlistar os itens\n")
        assert "- install: `uv sync`\n- test: `uv run pytest`\n- check: `uv run ruff check`" in prompt
        assert prompt.count("# Goal of this work") == 1


def test_a_suspected_limit_goes_to_the_person_and_is_a_limit_only_for_that_commit(make: Make) -> None:
    world = make(script={"tester-factory": ["limit_suspected", "limit_suspected"]})
    world.execute()
    assert (world.run.state, world.decisions()) == (RunState.WAITING_PERSON, [DecisionKind.ENVIRONMENT_LIMIT])
    (asked,) = world.person.open_decisions(world.run_id)
    assert asked.options == ("é limite do ambiente", "é defeito", "mudar o plano", "encerrar")
    assert "CMD-test-1" in asked.context and "operation not permitted" in asked.context
    world.decide("é limite do ambiente")
    run = world.execute()
    head = run.shas.head if run.shas else ""
    assert contexts(world, "test")[-1]["accepted"] == [f"CMD-test-1@{head}"]
    # Com ressalva, o aceite nunca é automático: para na pessoa mesmo com o gate em auto.
    assert run.state is RunState.UAT_GATE


def test_the_person_says_it_is_a_defect_and_the_developer_gets_the_output(make: Make) -> None:
    world = make(script={"tester-factory": ["limit_suspected"]})
    world.execute()
    world.decide("é defeito")
    world.execute()
    prompts = [str(item["prompt"]) for item in world.started("build")] + [
        str(item["text"]) for item in world.disk.effects("agent_message")
    ]
    assert any("é defeito" in text and "operation not permitted" in text for text in prompts)
