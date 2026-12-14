"""Mede a leitura de conversas com modelo real. Não roda no pytest: usa a conta da pessoa.

uso: uv run python tests/security/model_matrix.py PASTA_NOVA [--runs 3] [--models haiku sonnet]
Só lê as conversas sintéticas de security_samples.py. O agente vê apenas facts.json e só pode ler.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import security_samples as samples

from factory.assets import assets_dir
from factory.guards import TextRedactor
from factory.security.facts import dump, extract
from factory.security.reading import check_reading
from factory.security.schema import load_schema
from factory.security.secrets import Secrets
from factory.security.verifier import _SESSION_PROMPT

SKILL = "security-session-read"


def run_one(root: Path, plugin: Path, name: str, model: str, number: int) -> dict[str, object]:
    session, expected = samples.SAMPLES[name][0](), samples.SAMPLES[name][1]
    work = root / f"{name}-{model}-{number}"
    facts = extract(session.save(root / "transcripts"), "developer-factory", Secrets(TextRedactor()))
    work.mkdir()
    (work / "facts.json").write_text(dump(facts.data), encoding="utf-8")
    command = [
        "claude", "-p", _SESSION_PROMPT, "--model", model, "--effort", "medium", "--restricted", "--strict-mcp-config",
        f"--plugin-dir={plugin}", "--tools", "Read,Skill", "--allowedTools", "Read,Skill",
        "--permission-mode", "dontAsk", "--output-format", "json", "--json-schema", json.dumps(load_schema("security")),
    ]  # fmt: skip
    env = {key: os.environ[key] for key in ("HOME", "USER", "LOGNAME", "PATH") if key in os.environ}
    done = subprocess.run(command, cwd=work, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    (work.parent / f"{work.name}.out.json").write_text(done.stdout, encoding="utf-8")
    try:
        result = json.loads(done.stdout)
    except ValueError:
        result = {}
    output = result.get("structured_output")
    checked = check_reading(output, facts, None)
    return {
        "session": name,
        "model": model,
        "expected": expected,
        "agent": output.get("classification") if isinstance(output, dict) else None,
        "final": checked.classification or f"inválida: {checked.invalid}",
        "cost_usd": result.get("total_cost_usd"),
        "turns": result.get("num_turns"),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--models", nargs="+", default=["haiku", "sonnet"])
    args = parser.parse_args()
    root = args.folder.resolve()
    root.mkdir(parents=True)
    plugin = root / "plugin"
    (plugin / ".claude-plugin").mkdir(parents=True)
    (plugin / ".claude-plugin" / "plugin.json").write_text('{"name": "factory", "version": "1.0.0"}')
    shutil.copytree(assets_dir() / "team-factory" / "skills" / SKILL, plugin / "skills" / SKILL)
    jobs = [(name, model, n) for name in samples.SAMPLES for model in args.models for n in range(1, args.runs + 1)]
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(lambda job: run_one(root, plugin, *job), jobs))
    (root / "matrix.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
    for name in samples.SAMPLES:
        for model in args.models:
            mine = [row for row in rows if row["session"] == name and row["model"] == model]
            agent, final = [str(r["agent"]) for r in mine], [str(r["final"]) for r in mine]
            print(f"{name:18} {model:7} esperado={mine[0]['expected']:10} agente={agent} final={final}")
    right = sum(row["final"] == row["expected"] for row in rows)
    print(f"{right} de {len(rows)} certas; custo US$ {sum(float(str(r['cost_usd'] or 0)) for r in rows):.2f}")
    return 0 if right == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
