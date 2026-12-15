"""Ciclo mínimo em Go com o Claude Code de verdade. Só roda com `FACTORY_REAL=1`:

    FACTORY_REAL=1 uv run pytest tests/integration/test_real_go.py -s

Sem Orca: o tester-factory roda sem interação, com o pedido de verdade do TestVerifier. O código baixa os módulos pela
tabela de pacotes, o agente roda as linhas do gravador, e o código confere cada registro na conversa que o próprio
harness gravou (B-19). Tudo em pasta temporária; a conversa fica em ~/.claude/projects, como em qualquer uso.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from adapter_lab import Lab, git, make_lab, script

from factory.adapters import ClaudeCodeHarness
from factory.contracts import (
    AgentChoice,
    Decision,
    FetchStatus,
    LaunchMode,
    Run,
    RunState,
    ScenarioStatus,
    ShaPair,
    VerdictStatus,
    VerificationContext,
)
from factory.documents import command_scenarios, load_commands, load_scenarios
from factory.guards import LockfileGuard, PackageGuard, TextRedactor
from factory.verify import TestVerifier

ROOT = Path(__file__).resolve().parents[2]
RUN = f"r-real-{uuid.uuid4().hex[:6]}"
pytestmark = pytest.mark.skipif(os.environ.get("FACTORY_REAL") != "1", reason="teste real: FACTORY_REAL=1")

PLAN = "## Ambiente e verificação\n\n| Uso | Comando | Precisa de |\n|---|---|---|\n"
PLAN += "| install | `go mod download` | — |\n| test | `go test ./...` | — |\n\n## Riscos\n"
MAIN_GO = (
    'package main\n\nimport "fmt"\n\nfunc soma(a, b int) int { return a + b }\n\n'
    "func main() { fmt.Println(soma(2, 3)) }\n"
)
TEST_GO = (
    'package main\n\nimport "testing"\n\n'
    'func TestSoma(t *testing.T) {\n\tif soma(2, 3) != 5 {\n\t\tt.Fatal("errado")\n\t}\n}\n'
)
SCENARIOS = {
    "scenarios": [
        {
            "id": "S-01", "criterion": "AC-01", "kind": "acceptance", "title": "Soma", "steps": "rodar o programa",
            "expected": "imprime 5 e sai com 0", "expect_exit": 0, "depends_on": [], "main": True,
            "command": ["go", "run", "."],
        }
    ]
}  # fmt: skip
MCP_SERVER = """
import json, sys
for line in sys.stdin:
    call = json.loads(line)
    if "id" not in call: continue
    result = {"tools": []}
    if call["method"] == "initialize":
        result = {"protocolVersion": call["params"]["protocolVersion"], "capabilities": {"tools": {}}}
        result["serverInfo"] = {"name": "teste", "version": "1"}
    print(json.dumps({"jsonrpc": "2.0", "id": call["id"], "result": result}), flush=True)
"""
OK = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}


@pytest.fixture
def lab(tmp_path: Path) -> Lab:
    return make_lab(tmp_path)


def test_a_go_cycle_with_the_real_claude_code_is_proved_by_the_recorded_conversation(lab: Lab) -> None:
    if shutil.which("go") is None or shutil.which("claude") is None:
        pytest.skip("precisa de `go` e `claude` neste Mac")
    for folder in ("team-factory/agents", "defaults", "team-factory/skills"):
        shutil.rmtree(lab.assets / folder, ignore_errors=True)
        shutil.copytree(ROOT / folder, lab.assets / folder)
    server = script(lab.root / "mcp-falso", MCP_SERVER)  # o finish_step não existe aqui: a etapa é sem interação
    harness = ClaudeCodeHarness(lab.home, lab.assets, [str(server)], TextRedactor())

    tree = lab.worktree
    for name, text in {
        "go.mod": "module example.com/soma\n\ngo 1.22\n",
        "main.go": MAIN_GO,
        "soma_test.go": TEST_GO,
    }.items():
        (tree / name).write_text(text)
    git(tree, "add", ".")
    git(tree, "commit", "-qm", "soma")
    head, base = git(tree, "rev-parse", "HEAD"), git(tree, "rev-parse", "HEAD^")

    # O código prepara as dependências fora do sandbox, como o executor faz antes de abrir o agente.
    packages = PackageGuard(LockfileGuard(ROOT / "defaults" / "access.yml", _Clock()), _Clock())
    commands = load_commands(PLAN)
    files = {name: (tree / name).read_bytes() for name in ("go.mod",)}
    fetched = packages.fetch("go", files, lab.home / "cache" / RUN / "deps")
    assert fetched.status is FetchStatus.READY, fetched.log
    toolchain = packages.toolchain(("go", "python3"), fetched.deps, lab.home / "cache" / RUN / "steps" / "test", False)

    frozen = lab.root / "frozen"
    frozen.mkdir()
    (frozen / "scenarios.json").write_text(json.dumps(SCENARIOS))
    now = datetime.now(UTC)
    run = Run(
        RUN, "p-1", lab.repo, "001-soma", "somar dois números", "main", RunState.VERIFYING, None, None, None,
        f"factory/{RUN}", ShaPair(head, base), 1, 0, 0, 0, 0, now, now,
    )  # fmt: skip
    ctx = VerificationContext(
        run=run, shas=ShaPair(head, base), attempt=1, choice=AgentChoice("claude-code", "sonnet", "low"),
        frozen_dir=frozen, input_dir=lab.root / "input", work_dir=tree, evidence_dir=lab.root / "evidence",
        scenarios=load_scenarios(frozen / "scenarios.json"),
        scenarios_sha256=hashlib.sha256((frozen / "scenarios.json").read_bytes()).hexdigest(),
        changed_paths=("main.go", "soma_test.go", "go.mod"), ended_sessions=(), other_verifiers_ended=True,
        accepted_alerts=(), commands=command_scenarios(commands), toolchain=toolchain,
    )  # fmt: skip
    verifier = TestVerifier(lab.assets, TextRedactor())
    (task,) = verifier.next_tasks(ctx, ()).tasks
    # Sem Orca, sem interação: o mesmo pedido, e no fim uma resposta curta no lugar do finish_step.
    task = replace(
        task,
        mode=LaunchMode.HEADLESS,
        output_schema=OK,
        prompt=task.prompt + "\nThen answer ok=true.",
        tools=task.tools,
    )
    spec = harness.prepare(task, lab.config_dir(task))
    assert spec.output_path is not None
    started = time.monotonic()
    with spec.output_path.open("wb") as output:
        subprocess.run(
            spec.argv, cwd=spec.cwd, env=dict(spec.env), stdin=subprocess.DEVNULL, stdout=output, timeout=600
        )
    seconds = time.monotonic() - started
    outcome = harness.read_outcome(task, spec)
    tokens = outcome.measurement.tokens
    print(f"\nreal: {seconds:.0f} s, tokens {tokens}, custo {outcome.measurement.cost_microusd}, comandos:")
    for item in outcome.shell_runs:
        print(f"  {item.command[:200]}")

    record = verifier.collect(ctx, (outcome,))
    assert record.status is VerdictStatus.VALID, record.reason
    verdict = record.verdict
    assert verdict is not None
    print(f"veredito: {verdict.decision}, {verdict.summary}")
    assert [(c.scenario_id, c.status) for c in verdict.commands] == [
        ("CMD-install", ScenarioStatus.PASSED),
        ("CMD-test-1", ScenarioStatus.PASSED),
    ]
    assert [(c.scenario_id, c.status) for c in verdict.criteria] == [("S-01", ScenarioStatus.PASSED)]
    assert verdict.decision is Decision.APPROVE


class _Clock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def monotonic_ms(self) -> int:
        return int(time.monotonic() * 1000)

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)
