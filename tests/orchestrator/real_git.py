"""O mesmo mundo, com git de verdade: `GhCli` sobre um `gh` falso, `GitWorkspace` e worktrees reais."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from factory.contracts import AgentFinish, AgentTask, CommandResult, Finding, ShaPair
from factory.github import GitWorkspace
from factory.orchestrator import Ports, SubprocessRunner
from factory.registry import open_agent_registry
from tests.github import github_samples as hub
from tests.orchestrator.fakes import CONFIG, FakeCommands, FakeGuards, FakeOrca, World, create, evidence


class RealOrca(FakeOrca):
    """Abre worktrees de verdade, e o developer-factory faz commits de verdade."""

    def ensure_worktree(self, repo: Path, branch: str, sha: str, name: str) -> Path:
        path = self.disk.root / "worktrees" / name
        if not path.exists():
            hub.git(repo, "worktree", "add", "--quiet", "-b", branch, str(path), sha)
        assert hub.git(path, "rev-parse", "HEAD") == sha
        return path

    def _interactive(self, task: AgentTask, act: str) -> None:
        if task.role != "developer-factory":
            super()._interactive(task, act)
            return
        tree = task.work_dir
        number = len(hub.git(tree, "log", "--format=%H").splitlines())
        if act in ("work", "generated", "loose-lock"):
            hub.commit(tree, {"app.py": f"versão {number}\n"})
        if act == "generated":  # o que `uv sync` e pytest deixam em um projeto que não os ignora
            hub.commit(tree, {"uv.lock": "trava nova\n"})
            (tree / "app.egg-info").mkdir()
            (tree / "app.egg-info" / "PKG-INFO").write_text("gerado")
            (tree / ".coverage").write_text("gerado")
        if act == "loose-lock":
            (tree / "uv.lock").write_text("mudou e ficou sem commit\n")
        if act == "commit-lock":
            hub.commit(tree, {})
        registry = open_agent_registry(self.disk.home, task.step_id, self.clock)
        registry.finish(AgentFinish.DONE, f"resumo {act}", (evidence(),))


class RealGitCommands(FakeCommands):
    def run(self, argv: Sequence[str], cwd: Path, log: Path, timeout_s: int) -> CommandResult:
        if argv[0] == "git":
            return SubprocessRunner().run(argv, cwd, log, timeout_s)
        return super().run(argv, cwd, log, timeout_s)


class NoSecrets(FakeGuards):
    def scan_commits(self, repo: Path, shas: ShaPair) -> Sequence[Finding]:
        return []


class RealGitWorld(World):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        folder = root / "hub"
        self.hub = hub.FakeGitHub(folder / "github", self.disk.home, folder / "clone", "")
        self.real = {"github": self.hub.client(), "workspace": GitWorkspace(), "orca": RealOrca(self.disk, self.clock)}

    def ports(self) -> Ports:
        changes: dict[str, Any] = {**self.real, "commands": RealGitCommands(self.disk), "secrets": NoSecrets(self.disk)}
        return replace(super().ports(), **changes)

    def lock_seen(self) -> Sequence[Path]:
        return sorted((self.folder / "work").glob("lock-*/uv.lock"))


def create_real(root: Path, **state: object) -> RealGitWorld:
    """`repo` é o clone da pessoa: um repositório real, com remoto em pasta temporária."""
    create(root, **state)  # type: ignore[arg-type]
    files: Mapping[str, str] = {"app.py": "um\n", "factory.yml": CONFIG, "uv.lock": "trava da base"}
    made = hub.create(root / "hub", dict(files))
    world = RealGitWorld(root)
    world.rows(f"UPDATE runs SET repo_path = '{made.clone}'")  # noqa: S608
    return world
