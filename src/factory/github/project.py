"""De quem é uma pasta: a cópia principal do projeto e o primeiro commit. Único lugar que lê estes fatos do Git."""

from __future__ import annotations

import os
from pathlib import Path

from factory.contracts import PermanentError, TransientError
from factory.github.safe_git import SafeGit

_BARE = "{} é um repositório bare, sem pasta de trabalho. Faça um clone comum e abra a pasta dele."


def locate_project(git: SafeGit, path: Path) -> tuple[Path, str]:
    """(raiz da cópia principal, primeiro commit), iguais em qualquer worktree dela.

    Primeiro commit: entre os commits sem pai que alguma referência alcança, o de data mais antiga; empate, o menor
    SHA. Assim, trocar de branch ou criar uma branch órfã não muda a resposta. "" enquanto não há commit.
    """
    if _ask(git, path, "--is-bare-repository") == "true":
        raise PermanentError(_BARE.format(path))
    top = Path(_ask(git, path, "--show-toplevel"))
    if not os.path.samefile(top, path):
        raise PermanentError(f"{path} é uma subpasta do projeto. Abra a raiz dele: {top}")
    if parent := _ask(git, path, "--show-superproject-working-tree"):
        raise PermanentError(f"{path} é um submódulo de {parent}. A factory trabalha só com o repositório principal.")
    own, common = ((path / _ask(git, path, name)).resolve() for name in ("--git-dir", "--git-common-dir"))
    if _ask(git, common, "--is-bare-repository") == "true":
        raise PermanentError(_BARE.format(common))
    outside = PermanentError(f"o diretório .git de {path} fica fora da pasta do projeto, e a factory não o aceita.")
    if common.name != ".git":
        raise outside
    if own != common:  # `path` é um worktree: a resposta é a da cópia principal
        top = Path(_ask(git, common.parent, "--show-toplevel"))
    if not os.path.samefile(common.parent, top):
        raise outside
    return top, _first_commit(git, top)


def _ask(git: SafeGit, path: Path, question: str) -> str:
    done = git.run(path, "rev-parse", question)
    if done.code is None:
        raise TransientError("git rev-parse passou do tempo")
    if not done.ok:
        raise PermanentError(f"a factory não consegue usar {path} como projeto: {done.err[:200]}")
    return done.text.rstrip("\n")


def _first_commit(git: SafeGit, root: Path) -> str:
    rows = git.text(root, "rev-list", "--max-parents=0", "--timestamp", "--all").splitlines()
    roots = sorted((int(date), sha) for date, sha in (row.split(" ") for row in rows))
    return roots[0][1] if roots else ""
