"""Um GitHub de mentira: repositório remoto real em pasta temporária e um `gh` que guarda o estado em disco."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from factory.github import GhCli
from tests.git.git_samples import commit, git

PROJECT = "dono/projeto"
FAKE_GH = Path(__file__).with_name("fake_gh.py")
GREEN = [
    {"id": 1, "name": "factory", "status": "completed", "conclusion": "success", "app": {"slug": "github-actions"}}
]


class MaskRedactor:
    def redact(self, text: str) -> str:
        return text.replace("SEGREDO", "[oculto]")

    def learn(self, text: str) -> None: ...


def script(path: Path, text: str) -> Path:
    path.write_text(text)
    path.chmod(0o755)
    return path


@dataclass
class FakeGitHub:
    root: Path  # estado do GitHub falso
    home: Path  # pasta da factory
    clone: Path  # repositório da pessoa
    base: str

    @property
    def remote(self) -> Path:
        return self.root / "remote.git"

    def client(self) -> GhCli:
        return GhCli(self.home, MaskRedactor(), str(self.root / "gh"), str(self.root / "git"))

    def state(self) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads((self.root / "state.json").read_text())
        return loaded

    def change(self, **values: object) -> None:
        (self.root / "state.json").write_text(json.dumps(self.state() | values))

    def fail(self, *rules: dict[str, object]) -> None:
        (self.root / "fail.json").write_text(json.dumps(rules))

    def effects(self, kind: str | None = None) -> list[dict[str, Any]]:
        path = self.root / "effects.jsonl"
        lines = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [line for line in lines if kind in (None, line["kind"])]

    def calls(self) -> list[str]:
        return (self.root / "calls.log").read_text().splitlines()

    def worktree(self, name: str, start: str) -> Path:
        path = self.clone.parent / name
        git(self.clone, "worktree", "add", "--quiet", "-b", f"factory/{name}", str(path), start)
        return path


def create(folder: Path, files: dict[str, str] | None = None) -> FakeGitHub:
    root, clone = folder / "github", folder / "clone"
    root.mkdir(parents=True)
    clone.mkdir()
    git(root, "init", "--quiet", "--bare", "--initial-branch=main", "remote.git")
    git(clone, "init", "--quiet", "--initial-branch=main")
    base = commit(clone, files or {"app.py": "um\ndois\ntres\n"}, "início")
    git(clone, "push", "--quiet", str(root / "remote.git"), "main")
    empty = {"prs": [], "comments": {}, "checks": {"*": GREEN}, "repo": {"allow_squash_merge": True}}
    (root / "state.json").write_text(json.dumps(empty))
    script(root / "gh", f'#!/bin/sh\nexport FAKE_GH_DIR="{root}"\nexec "{sys.executable}" -I "{FAKE_GH}" "$@"\n')
    # O adaptador só conhece o endereço real. Este git troca o endereço pelo repositório da pasta temporária.
    swap = f"url.{root / 'remote.git'}.insteadOf=https://github.com/{PROJECT}.git"
    script(root / "git", f'#!/bin/sh\nexec git -c "{swap}" "$@"\n')
    return FakeGitHub(root, folder / "home", clone, base)


@pytest.fixture
def hub(tmp_path: Path) -> FakeGitHub:
    return create(tmp_path)
