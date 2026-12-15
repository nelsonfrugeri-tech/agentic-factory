"""Roda os casos de conversa com o `claude -p` real contra o MCP falso e julga cada um por regra.

Uso: python run.py --out PASTA [--reps 1] [--case ID ...] [--model sonnet]
Usa só o Claude Code já autenticado nesta máquina. Cada repetição é uma conversa de um turno da pessoa.
Não é teste do pytest: gasta tokens. O juiz tem testes próprios em tests/skills/test_conversation_judge.py.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
KIT = HERE.parents[2] / "team-factory"
sys.path.insert(0, str(HERE))
import cases  # noqa: E402
import judge  # noqa: E402

AGENT = "agentic-factory:builder-factory"
SKILLS = ("kickoff", "build", "study", "discovery", "research", "architecture", "evidence")
ALLOWED = [f"{judge.PREFIX}*", "Read", "Task", "Skill", "ToolSearch"]


def build_plugin(target: Path) -> None:
    """O plugin como o instalador o monta: agentes sem `tools` (valem as permissões da pessoa) e as skills."""
    (target / ".claude-plugin").mkdir(parents=True)
    (target / ".claude-plugin" / "plugin.json").write_text('{"name": "agentic-factory", "version": "0.0.0-eval"}')
    (target / "agents").mkdir()
    for name in ("builder-factory", "architect-factory"):
        text = (KIT / "agents" / f"{name}.md").read_text(encoding="utf-8")
        (target / "agents" / f"{name}.md").write_text(re.sub(r"\ntools:\n(  - .*\n)+", "\n", text), encoding="utf-8")
    for skill in SKILLS:
        shutil.copytree(KIT / "skills" / skill, target / "skills" / skill, ignore=shutil.ignore_patterns("evals"))


def _write_map(folder: Path) -> None:
    """Um mapa de mentira, para o Study ter o que ler. A conversa não sabe que é falso."""
    folder.mkdir(parents=True)
    (folder / "GRAPH_REPORT.md").write_text("# Mapa\n\n42 arquivos de código. Núcleo: internal/report (god node).\n")
    (folder / "graph.json").write_text('{"nodes": [], "links": []}')


def run_one(case: dict[str, Any], rep: int, root: Path, model: str) -> dict[str, Any]:
    work = root / f"{case['id']}-{rep}"
    shutil.rmtree(work, ignore_errors=True)
    (work / "cwd").mkdir(parents=True)
    build_plugin(work / "plugin")
    _write_map(work / "cwd" / "maps" / "x")
    (work / "case.json").write_text(json.dumps(case, ensure_ascii=False).replace("{WORK}", str(work / "cwd")))
    log = work / "log.jsonl"
    server = {"command": sys.executable, "args": [str(HERE / "fake_mcp.py")],
              "env": {"FAKE_CASE": str(work / "case.json"), "FAKE_LOG": str(log)}}  # fmt: skip
    (work / "mcp.json").write_text(json.dumps({"mcpServers": {"builder-factory": server}}))
    command = ["claude", "-p", case["prompt"], "--plugin-dir", str(work / "plugin"), "--agent", AGENT,
               "--mcp-config", str(work / "mcp.json"), "--strict-mcp-config", "--setting-sources", "",
               "--model", model, "--allowedTools", *ALLOWED, "--output-format", "stream-json", "--verbose",
               "--no-session-persistence", "--max-budget-usd", "3"]  # fmt: skip
    done = subprocess.run(
        command, cwd=work / "cwd", capture_output=True, text=True, timeout=900, stdin=subprocess.DEVNULL
    )
    (work / "stream.jsonl").write_text(done.stdout, encoding="utf-8")
    trace = judge.parse(done.stdout, log.read_text(encoding="utf-8") if log.exists() else "")
    failures = judge.judge(case["rules"], trace)
    usage, cost, resolved = _usage(done.stdout)
    return {"case": case["id"], "rep": rep, "exit": done.returncode, "passed": not failures, "failures": failures,
            "tools": [f"{'  ' if c.subagent else ''}{c.name}" for c in trace.calls], "tokens": usage,
            "cost_usd": cost, "model": resolved, "text": trace.text}  # fmt: skip


def _usage(stream: str) -> tuple[dict[str, int], float, str]:
    for line in reversed(stream.splitlines()):
        event = json.loads(line) if line.startswith("{") else {}
        if event.get("type") == "result":
            raw = event.get("usage", {})
            keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
            usage = {key: int(raw.get(key, 0)) for key in keys}
            models = list(event.get("modelUsage", {}))
            return usage, float(event.get("total_cost_usd", 0)), ",".join(models)
    return {}, 0.0, ""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--reps", type=int, default=1)
    parser.add_argument("--case", action="append")
    parser.add_argument("--model", default="sonnet")
    args = parser.parse_args()
    if not 1 <= args.reps <= 2:
        parser.error("--reps vai de 1 a 2")
    results = []
    for case in cases.CASES:
        if args.case and case["id"] not in args.case:
            continue
        for rep in range(1, args.reps + 1):
            result = run_one(case, rep, args.out, args.model)
            results.append(result)
            mark = "ok  " if result["passed"] else "FAIL"
            print(mark, case["id"], rep, result["tools"], result["failures"], flush=True)
    (args.out / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
