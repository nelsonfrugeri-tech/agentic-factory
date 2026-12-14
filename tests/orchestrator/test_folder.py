from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from factory.contracts import AccessKind, AgentChoice, AgentRole, AgentTask, ExtraAccess, LaunchMode, Toolchain
from factory.orchestrator.folder import RunFolder, task_from


def test_a_tarefa_volta_igual_depois_de_uma_queda(tmp_path: Path) -> None:
    folder = RunFolder(tmp_path, "r-1")
    task = AgentTask(
        "r-1/build/1/1/main", AgentRole.DEVELOPER, LaunchMode.INTERACTIVE, AgentChoice("claude-code", "opus", "high"),
        "faça", ("tdd",), {"type": "object"}, tmp_path, (tmp_path / "a",), ("read",),
        (ExtraAccess(AccessKind.REGISTRY, "pypi.org", "pacote"),), "s-1", False,
    )  # fmt: skip
    tools = Toolchain(("go",), {"GOPROXY": "off"}, (tmp_path / "deps",), tmp_path / "cache")
    for saved in (task, replace(task, toolchain=tools)):
        folder.save("task", saved)
        assert task_from(folder.load("task")) == saved
