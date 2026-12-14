"""Roda o ReviewVerifier com um modelo real (`claude -p`), em pastas descartáveis. Uso manual, não é teste do pytest.

    python run_review_live.py CASO N --root PASTA_DESCARTAVEL [--model sonnet]

Não toca ~/.claude, GitHub nem Langfuse. A sessão fica gravada (sem --no-session-persistence), como na factory.
O argv imita o que o adaptador do Claude Code monta; o adaptador real é da T4 e não é usado aqui.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

from cases import CASES, PATHS, diff_of, scenarios_json  # noqa: E402
from verify_support import HEAD, FakeRedactor, World  # noqa: E402

from factory.assets import assets_dir  # noqa: E402
from factory.contracts import AgentOutcome, AgentTask, CoverageReport, Scenario, ScenarioKind, StepName, TurnEnd  # noqa: E402
from factory.verify import ReviewVerifier  # noqa: E402
from factory.verify.verdict import step_id_of  # noqa: E402

TOOLS = {"read": ("Read",), "search": ("Glob", "Grep")}


def clean_env() -> dict[str, str]:
    env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "LANG") if k in os.environ}
    env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    return env


def plugin_dir(root: Path) -> Path:
    plugin = root / "plugin"
    shutil.rmtree(plugin, ignore_errors=True)
    shutil.copytree(
        assets_dir() / "team-factory" / "skills" / "review",
        plugin / "skills" / "review",
        ignore=shutil.ignore_patterns("SOURCES.md"),
    )
    (plugin / ".claude-plugin").mkdir()
    (plugin / ".claude-plugin" / "plugin.json").write_text('{"name": "factory", "version": "0.0.0"}')
    return plugin


def claude_argv(task: AgentTask, model: str, plugin: Path, skill: bool = True) -> list[str]:
    tools = ",".join(t for name in task.tools for t in TOOLS[name])
    return [
        shutil.which("claude") or "claude",
        "-p",
        (f"/factory:review {task.prompt}" if skill else task.prompt),
        "--restricted",
        "--strict-mcp-config",
        "--plugin-dir",
        str(plugin),
        "--tools",
        tools,
        "--allowedTools",
        tools,
        "--model",
        model,
        "--session-id",
        task.session_id,
        "--output-format",
        "stream-json",
        "--verbose",
        "--json-schema",
        json.dumps(task.output_schema),
    ]


def build_world(root: Path, case_name: str) -> World:
    case = CASES[case_name]
    world = World(root).build()
    world.coverage = CoverageReport(HEAD, True, {"src/shop/pricing.py": (), "tests/test_pricing.py": ()})
    (world.snapshot / "pr.diff").write_text(diff_of(case))
    (world.snapshot / "pr.md").write_text(case.body)
    (world.snapshot / "files/src/shop").mkdir(parents=True)
    (world.snapshot / "files/tests").mkdir(parents=True, exist_ok=True)
    (world.snapshot / "files/src/shop/pricing.py").write_text(case.pricing)
    (world.snapshot / "files/tests/test_pricing.py").write_text(case.tests)
    (world.frozen / "spec.md").write_text(__import__("cases").SPEC)
    (world.frozen / "scenarios.json").write_text(scenarios_json())
    rows = json.loads(scenarios_json())["scenarios"]
    world.scenarios = tuple(
        Scenario(
            r["id"],
            r["criterion"],
            ScenarioKind(r["kind"]),
            r["title"],
            r["steps"],
            r["expected"],
            r["expect_exit"],
            tuple(r["depends_on"]),
            r["main"],
            tuple(r["command"]),
        )
        for r in rows
    )
    return world


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("case", choices=sorted(CASES))
    ap.add_argument("n")
    ap.add_argument("--root", required=True)
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--no-skill", action="store_true", help="linha de base: o mesmo pedido, sem a skill review")
    a = ap.parse_args()
    root = Path(a.root) / f"{a.case}-{a.n}"
    root.mkdir(parents=True)
    world = build_world(root, a.case)
    ctx = world.ctx(changed_paths=PATHS)
    verifier = ReviewVerifier(assets_dir(), FakeRedactor())
    (task,) = verifier.next_tasks(ctx, ()).tasks
    started = time.monotonic()
    done = subprocess.run(
        claude_argv(task, a.model, plugin_dir(root), skill=not a.no_skill),
        cwd=task.work_dir,
        env=clean_env(),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    elapsed = time.monotonic() - started
    (root / "stream.jsonl").write_text(done.stdout)
    events = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
    result = next((e for e in reversed(events) if e.get("type") == "result"), {})
    output = result.get("structured_output")
    end = TurnEnd.COMPLETED if result and not result.get("is_error") else TurnEnd.FAILED
    outcome = AgentOutcome(
        step_id_of(ctx, StepName.REVIEW),
        "main",
        task.session_id,
        end,
        output,
        result.get("result"),
        None,
        None,
        tuple(map(str, result.get("permission_denials") or ())),
        (),
        world.outcome(StepName.REVIEW).measurement,
        (),
    )
    record = verifier.collect(ctx, (outcome,))
    summary = {
        "case": a.case,
        "n": a.n,
        "model": a.model,
        "status": record.status.value,
        "reason": record.reason,
        "decision": record.verdict.decision.value if record.verdict else None,
        "seconds": round(elapsed, 1),
        "cost_usd": result.get("total_cost_usd"),
        "denials": len(result.get("permission_denials") or []),
        "findings": [
            [f.severity.value, f.criterion, f.location, f.line, f.title[:90]]
            for f in (record.verdict.findings if record.verdict else ())
        ],
        "summary": (record.verdict.summary[:300] if record.verdict else None),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
