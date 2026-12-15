"""Laboratório descartável: repositório, worktree, skills e pasta da factory, tudo em pasta temporária."""

from __future__ import annotations

import dataclasses
import subprocess
import sys
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from factory.adapters import ClaudeCodeHarness
from factory.contracts import AgentChoice, AgentRole, AgentTask, LaunchMode

ALL_TOOLS = ("read", "search", "edit", "shell", "web", "factory")
RUN = "r-20261212-teste1"
OK_SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}


class MaskingRedactor:
    """Redactor falso: esconde só o que aprendeu e a palavra SEGREDO."""

    def __init__(self) -> None:
        self.learned = ["SEGREDO"]

    def redact(self, text: str) -> str:
        for value in self.learned:
            text = text.replace(value, "***")
        return text

    def learn(self, text: str) -> None:
        self.learned.append(text)


class FakeClock:
    def __init__(self) -> None:
        self.at = datetime(2026, 12, 12, 14, 0, tzinfo=UTC)
        self.ms = 1_000

    def now(self) -> datetime:
        return self.at

    def monotonic_ms(self) -> int:
        return self.ms

    def sleep(self, seconds: float) -> None:
        self.ms += round(seconds * 1000)
        self.at += timedelta(seconds=seconds)


def git(repo: Path, *args: str) -> str:
    identity = ["-c", "user.name=teste", "-c", "user.email=teste@factory.local"]
    done = subprocess.run(["git", "-C", str(repo), *identity, *args], check=True, capture_output=True, text=True)
    return done.stdout.strip()


@dataclasses.dataclass
class Lab:
    root: Path
    home: Path
    assets: Path
    repo: Path
    worktree: Path

    def harness(self, claude: str, mcp: Sequence[str] = ("factory", "mcp-agent")) -> ClaudeCodeHarness:
        return ClaudeCodeHarness(self.home, self.assets, mcp, MaskingRedactor(), claude)

    def config_dir(self, task: AgentTask) -> Path:
        run, rest = task.step_id.split("/", 1)
        return self.home / "runs" / run / "config" / rest.replace("/", "-")

    def task(self, role: AgentRole, tools: tuple[str, ...], **changes: object) -> AgentTask:
        interactive = role in (AgentRole.DEVELOPER, AgentRole.TESTER)
        task = AgentTask(
            step_id=f"{RUN}/build/1/1/main",
            role=role,
            mode=LaunchMode.INTERACTIVE if interactive else LaunchMode.HEADLESS,
            choice=AgentChoice("claude-code", "haiku", "low"),
            prompt="Responda apenas: pronto",
            skills=(),
            output_schema=None if interactive else OK_SCHEMA,
            work_dir=self.worktree,
            read_dirs=(),
            tools=tools,
            extra_access=(),
            session_id=str(uuid.uuid4()),
            resume=False,
        )
        return dataclasses.replace(task, **changes)  # type: ignore[arg-type]

    def developer(self, **changes: object) -> AgentTask:
        return self.task(AgentRole.DEVELOPER, ALL_TOOLS, **changes)

    def reviewer(self, **changes: object) -> AgentTask:
        return self.task(AgentRole.REVIEWER, ("read", "search"), **changes)


def make_lab(tmp_path: Path) -> Lab:
    root = tmp_path.resolve()
    assets, repo, worktree = root / "assets", root / "repo", root / "worktree"
    for name in (
        "defaults",
        "team-factory/agents",
        "team-factory/skills/hello/references",
        "team-factory/skills/hello/evals",
        "team-factory/skills/code",
    ):
        (assets / name).mkdir(parents=True)
    (assets / "defaults/access.yml").write_text(
        "version: 3\nallow:\n  registries: [pypi.org, files.pythonhosted.org]\n"
    )
    (assets / "team-factory/agents/software-engineer.md").write_text(
        "---\nname: software-engineer\ndescription: Escreve código\n"
        "tools: [read, search, edit, shell, web]\nskills: [code]\n---\nResponda curto.\n"
    )
    (assets / "team-factory/agents/developer-factory.md").write_text(
        "---\nname: developer-factory\ntools: [read]\n---\nConstrua.\n"
    )
    (assets / "team-factory/skills/code/SKILL.md").write_text(
        "---\nname: code\ndescription: Código simples\n---\nCódigo simples.\n"
    )
    (assets / "team-factory/skills/hello/SKILL.md").write_text(
        "---\nname: hello\ndescription: Diz a palavra combinada\n---\nLeia references/palavra.md e diga a palavra.\n"
    )
    (assets / "team-factory/skills/hello/references/palavra.md").write_text("caqui\n")
    (assets / "team-factory/skills/hello/evals/gabarito.md").write_text("resposta do teste\n")
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("um\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "inicio")
    git(repo, "worktree", "add", "-q", "-b", f"factory/{RUN}", str(worktree))
    return Lab(root, root / "fh", assets, repo, worktree)


def script(path: Path, source: str) -> Path:
    """Programa falso em Python, sem depender do PATH de quem o chama."""
    path.write_text(f"#!{sys.executable}\n{source}")
    path.chmod(0o755)
    return path
