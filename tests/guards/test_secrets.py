"""Segredo falso, sorteado na hora. Para rodar com o gitleaks real: FACTORY_TEST_GITLEAKS=<caminho>."""

from __future__ import annotations

import os
import secrets
import shutil
import string
import subprocess
from pathlib import Path

import pytest

from factory.assets import assets_dir
from factory.contracts import PermanentError, Severity, ShaPair
from factory.guards import GitleaksScanner

CONFIG = assets_dir() / "defaults" / "gitleaks.toml"
GITLEAKS = os.environ.get("FACTORY_TEST_GITLEAKS") or shutil.which("gitleaks")
real = pytest.mark.skipif(GITLEAKS is None, reason="gitleaks não instalado")
GIT_ENV = {
    "PATH": os.environ["PATH"],
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    **{f"GIT_{who}_{what}": "teste" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")},
}


class Repo:
    def __init__(self, path: Path) -> None:
        path.mkdir()
        self.path = path
        self.git("init", "-q", "-b", "main")
        self.base = self.commit({"LEIA.md": "oi\n"})

    def git(self, *args: str) -> str:
        done = subprocess.run(["git", *args], cwd=self.path, env=GIT_ENV, capture_output=True, text=True, check=True)
        return done.stdout.strip()

    def commit(self, files: dict[str, str | bytes], message: str = "mudança") -> str:
        for name, content in files.items():
            target = self.path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content if isinstance(content, bytes) else content.encode())
        self.git("add", "--force", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path / "repo")


@pytest.fixture
def secret() -> str:
    return "gh" + "p_" + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(36))


def scan(repo: Repo, head: str, where: Path | None = None) -> list[str]:
    assert GITLEAKS is not None
    found = GitleaksScanner(Path(GITLEAKS), CONFIG).scan_commits(where or repo.path, ShaPair(head=head, base=repo.base))
    assert all(item.severity is Severity.BLOCKING for item in found)
    return [item.location for item in found]


@real
def test_clean_range_has_no_findings(repo: Repo) -> None:
    assert scan(repo, repo.commit({"a.py": "x = 1\n"})) == []
    assert scan(repo, repo.base) == []


@real
def test_finding_says_where_and_never_the_value(repo: Repo, secret: str) -> None:
    head = repo.commit({"src/a.py": f"x = 1\ntoken = '{secret}'\n"})
    assert GITLEAKS is not None
    (found,) = GitleaksScanner(Path(GITLEAKS), CONFIG).scan_commits(repo.path, ShaPair(head=head, base=repo.base))
    assert (found.location, found.line) == ("src/a.py", 2)
    assert secret not in repr(found) and secret[4:] not in repr(found)
    assert head[:7] in found.body


@real
def test_secret_removed_by_a_later_commit_is_still_found(repo: Repo, secret: str) -> None:
    repo.commit({"a.py": f"token = '{secret}'\n"})
    assert scan(repo, repo.commit({"a.py": "token = None\n"})) == ["a.py"]


@real
def test_project_cannot_silence_a_finding(repo: Repo, secret: str) -> None:
    files: dict[str, str | bytes] = {
        "comentario.py": f"token = '{secret}'  # gitleaks:allow\n",
        "simples.py": f"token = '{secret}'\n",
        "oculto.py": f"token = '{secret}'\n",
        "binario.dat": b"\0\0" + f"token = '{secret}'\n".encode(),
        ".gitattributes": "oculto.py -diff\n",
        ".gitleaks.toml": "[extend]\nuseDefault = true\n[[allowlists]]\npaths = ['''.*''']\n",
    }
    first = repo.commit(files)
    ignored = "".join(
        f"{prefix}{name}:github-pat:{line}\n" for name in files for line in (1, 2) for prefix in ("", f"{first}:")
    )
    head = repo.commit({".gitleaksignore": ignored})
    assert set(scan(repo, head)) == {"comentario.py", "simples.py", "oculto.py", "binario.dat"}


@real
@pytest.mark.parametrize("name", ["gitleaks.toml", "logo.svg", "node_modules/x.js", "poetry.lock", "vendor/a/b.py"])
def test_file_name_does_not_hide_a_secret(repo: Repo, secret: str, name: str) -> None:
    assert scan(repo, repo.commit({name: f"token = '{secret}'\n"})) == [name]


@real
def test_secret_in_a_commit_message_is_found(repo: Repo, secret: str) -> None:
    assert scan(repo, repo.commit({"a.py": "x = 1\n"}, message=f"usa {secret}")) == ["mensagem do commit"]


@real
def test_secret_added_only_in_the_merge_is_found(repo: Repo, secret: str) -> None:
    repo.git("checkout", "-q", "-b", "outra")
    repo.commit({"b.py": "y = 2\n"})
    repo.git("checkout", "-q", "main")
    repo.commit({"a.py": "x = 1\n"})
    repo.git("merge", "-q", "--no-commit", "outra")
    assert scan(repo, repo.commit({"c.py": f"token = '{secret}'\n"})) == ["c.py"]


@real
def test_merging_the_base_does_not_charge_what_is_already_there(repo: Repo, secret: str) -> None:
    repo.git("checkout", "-q", "-b", "feature")
    repo.commit({"a.py": "x = 1\n"})
    repo.git("checkout", "-q", "main")
    repo.base = repo.commit({"antigo.py": f"token = '{secret}'\n"})
    repo.git("checkout", "-q", "feature")
    repo.git("merge", "-q", "main", "-m", "junta a base")
    assert scan(repo, repo.git("rev-parse", "HEAD")) == []


@real
def test_works_from_a_worktree_and_runs_nothing_from_its_git_config(repo: Repo, secret: str, tmp_path: Path) -> None:
    worktree, proof = tmp_path / "copia", tmp_path / "executou"
    repo.git("worktree", "add", "-q", "-b", "feature", str(worktree))
    (worktree / "a.py").write_text(f"token = '{secret}'\n", encoding="utf-8")
    (worktree / ".gitattributes").write_text("*.py diff=mau\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=worktree, env=GIT_ENV, check=True)
    subprocess.run(["git", "commit", "-qm", "x"], cwd=worktree, env=GIT_ENV, check=True)
    repo.git("config", "diff.mau.textconv", f"touch {proof};true")
    repo.git("config", "diff.external", f"touch {proof};true")
    repo.git("config", "core.fsmonitor", f"touch {proof};true")
    assert scan(repo, repo.git("rev-parse", "feature"), worktree) == ["a.py"]
    assert not proof.exists()


@real
def test_location_is_right_in_a_large_change_and_content_cannot_fake_a_header(repo: Repo, secret: str) -> None:
    filler = "x = 1\n" * 60_000
    trick = "++ b/inocente.py\n@@ -1,0 +1,9 @@\n-- a/x\ndiff --git a/x b/x\n"
    head = repo.commit({"grande.py": f"{filler}{trick}token = '{secret}'\n", "z.py": f"a\nb\ntoken = '{secret}'\n"})
    assert GITLEAKS is not None
    found = GitleaksScanner(Path(GITLEAKS), CONFIG).scan_commits(repo.path, ShaPair(head=head, base=repo.base))
    assert [(item.location, item.line) for item in found] == [("grande.py", 60_005), ("z.py", 3)]


@real
def test_removing_an_old_secret_is_not_a_finding(repo: Repo, secret: str) -> None:
    repo.base = repo.commit({"a.py": f"token = '{secret}'\n"})
    assert scan(repo, repo.commit({"a.py": "token = None\n"})) == []


@real
def test_unknown_sha_stops_the_push(repo: Repo) -> None:
    assert GITLEAKS is not None
    scanner = GitleaksScanner(Path(GITLEAKS), CONFIG)
    for pair in (ShaPair(head="0" * 40, base=repo.base), ShaPair(head=repo.base, base="0" * 40)):
        with pytest.raises(PermanentError):
            scanner.scan_commits(repo.path, pair)
    with pytest.raises(PermanentError):
        scanner.scan_commits(repo.path, ShaPair(head="--output=x", base=repo.base))


@pytest.mark.parametrize(
    "script",
    [
        "exit 1",
        "exit 0",  # não gravou relatório
        'for a; do [ "$p" = --report-path ] && echo "isto não é json" > "$a"; p="$a"; done; exit 0',
        'for a; do [ "$p" = --report-path ] && echo "[]" > "$a"; p="$a"; done; exit 42',  # diz que achou e não mostra
    ],
)
def test_broken_tool_stops_the_push(repo: Repo, tmp_path: Path, script: str) -> None:
    tool = tmp_path / "gitleaks"
    tool.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
    tool.chmod(0o755)
    pair = ShaPair(head=repo.commit({"a.py": "x = 1\n"}), base=repo.base)
    with pytest.raises(PermanentError):
        GitleaksScanner(tool, CONFIG).scan_commits(repo.path, pair)


def test_missing_tool_or_config_stops_the_push(repo: Repo, tmp_path: Path) -> None:
    pair = ShaPair(head=repo.commit({"a.py": "x = 1\n"}), base=repo.base)
    with pytest.raises(PermanentError):
        GitleaksScanner(tmp_path / "nada", CONFIG).scan_commits(repo.path, pair)
    with pytest.raises(PermanentError):
        GitleaksScanner(Path("/usr/bin/true"), tmp_path / "nada.toml").scan_commits(repo.path, pair)
