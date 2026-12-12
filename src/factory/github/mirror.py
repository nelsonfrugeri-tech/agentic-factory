"""Espelho git da factory. Só ele fala com o GitHub, e nenhum agente escreve nele."""

from __future__ import annotations

import os
import shlex
import shutil
from pathlib import Path
from typing import Final

from factory.contracts import PermanentError, ShaPair, StaleShaError, TransientError, UnknownOutcomeError
from factory.github.api import TIMEOUT_S, gh_env
from factory.github.process import Done, run
from factory.github.safe_git import SafeGit, checked, clean_env

WRITABLE_PREFIX: Final = "factory/"  # as branches do run e da preparação; nenhuma outra recebe push


class Mirror:
    def __init__(self, home: Path, project_id: str, gh: str, git: str) -> None:
        self.path = home / "mirrors" / f"{project_id.replace('/', '__')}.git"
        self._url = f"https://github.com/{project_id}.git"
        self._gh = shutil.which(gh) or gh
        self._git = git
        self._local = SafeGit(git)

    def push(self, source: Path, sha: str, branch: str) -> None:
        """Só avança a branch. Depois deixa em `source` o que está no GitHub, em `refs/factory/<branch>`."""
        self.fetch()
        tip = self.tip(branch)
        if tip != sha:
            if not branch.startswith(WRITABLE_PREFIX):
                self._share(source, branch)
                raise StaleShaError(f"{branch} andou no GitHub, e a factory nunca escreve nela")
            checked(self._run("fetch", "--quiet", "--no-tags", str(source), f"{sha}:refs/source/{sha}"), ("fetch",))
            if tip is not None and not self._run("merge-base", "--is-ancestor", tip, sha).ok:
                self._share(source, branch)
                raise StaleShaError(f"{branch} tem no GitHub um commit que não está na mudança")
            self._send(sha, branch)
        self._share(source, branch)

    def _send(self, sha: str, branch: str) -> None:
        done = self._remote("push", "--no-verify", "--quiet", self._url, f"{sha}:refs/heads/{branch}")
        if done.code is None:
            raise UnknownOutcomeError("o push passou do tempo")
        if not done.ok:
            if "non-fast-forward" in done.err or "fetch first" in done.err:
                raise StaleShaError(f"{branch} andou no GitHub durante o push")
            if "rejected" in done.err or "denied" in done.err or "403" in done.err:
                raise PermanentError("o GitHub recusou o push")
            raise UnknownOutcomeError("o push não teve resposta")
        self._run("update-ref", f"refs/remote/heads/{branch}", sha)

    def _share(self, source: Path, branch: str) -> None:
        """A factory junta a base e os commits da pessoa no worktree, que não tem rede nem credencial."""
        if self.tip(branch) is None:
            return
        refs = f"+refs/remote/heads/{branch}:refs/factory/{branch}"
        args = ("fetch", "--quiet", "--no-tags", "--recurse-submodules=no", str(self.path), refs)
        checked(self._local.run(source, *args, timeout_s=TIMEOUT_S), args)

    def fetch(self) -> None:
        if not (self.path / "HEAD").is_file():
            self.path.mkdir(parents=True, exist_ok=True, mode=0o700)
            checked(self._run("init", "--bare", "--quiet"), ("init",))
        refs = "+refs/heads/*:refs/remote/heads/*"
        if not self._remote("fetch", "--quiet", "--prune", "--no-tags", self._url, refs).ok:
            raise TransientError("não consegui atualizar o espelho do GitHub")

    def tip(self, branch: str) -> str | None:
        done = self._run("rev-parse", "--quiet", "--verify", f"refs/remote/heads/{branch}")
        return done.text.strip() if done.ok else None

    def has(self, sha: str) -> bool:
        return self._run("cat-file", "-e", f"{sha}^{{commit}}").ok

    def read(self, *args: str) -> bytes:
        return checked(self._run(*args), args).out

    def diff(self, shas: ShaPair, *options: str) -> bytes:
        return self.read(
            "diff", "--no-ext-diff", "--no-textconv", "--no-renames", *options, f"{shas.base}...{shas.head}", "--"
        )

    def _run(self, *args: str) -> Done:
        options = ("-c", "core.quotePath=false", "-c", "gc.auto=0")
        return run([self._git, "-C", str(self.path), *options, *args], clean_env(), TIMEOUT_S)

    def _remote(self, *args: str) -> Done:
        """A única chamada com credencial: o próprio gh a entrega ao git, e ela não fica gravada."""
        helper = f"credential.https://github.com.helper=!{shlex.quote(self._gh)} auth git-credential"
        options = ["-c", "credential.helper=", "-c", helper, "-c", "core.hooksPath=/dev/null"]
        env = {**gh_env(), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}
        return run([self._git, "-C", str(self.path), *options, *args], env, TIMEOUT_S)
