"""Git em um repositório da pessoa, onde um agente escreve. Nada do que está configurado ali vira comando nosso."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from factory.contracts import PermanentError, TransientError
from factory.git.process import Done, run

LOCAL_TIMEOUT_S: Final = 30
WRITABLE_PREFIX: Final = "factory/"  # as branches do run e da preparação; nenhuma outra é escrita
IDENTITY: Final = {
    f"GIT_{who}_{key}": value
    for who in ("AUTHOR", "COMMITTER")
    for key, value in (("NAME", "agentic-factory"), ("EMAIL", "factory@factory.local"))
}
# A opção da linha de comando vence a configuração do repositório.
_NEUTRAL: Final = (
    "core.hooksPath=/dev/null",
    "core.fsmonitor=false",
    "core.sshCommand=false",
    "core.alternateRefsCommand=true",
    "core.editor=false",
    "core.pager=cat",
    "core.quotePath=false",
    "core.splitIndex=false",  # o índice dividido deixa um arquivo a mais no .git da pessoa
    "commit.gpgSign=false",
    "i18n.commitEncoding=UTF-8",
    "merge.autoStash=false",
    "merge.ff=true",
    "merge.verifySignatures=false",
    "rerere.enabled=false",
    "gc.auto=0",
    "maintenance.auto=false",
    "submodule.recurse=false",
    "protocol.allow=never",
    *(f"protocol.{name}.allow=never" for name in ("ext", "ssh", "git", "http", "https")),
    "protocol.file.allow=always",
)
_DRIVERS: Final = {
    ("filter", "clean"): "",
    ("filter", "smudge"): "",
    ("filter", "process"): "",
    ("filter", "required"): "false",
    ("merge", "driver"): "false",  # um driver que sempre falha vira conflito, e nunca uma junção errada
    ("diff", "command"): "",
    ("diff", "textconv"): "",
}


class SafeGit:
    def __init__(self, git: str = "git") -> None:
        self._git = git

    def run(
        self,
        repository: Path,
        *args: str,
        timeout_s: float = LOCAL_TIMEOUT_S,
        env: Mapping[str, str] | None = None,
        stdin: bytes = b"",
    ) -> Done:
        options = [part for option in (*_NEUTRAL, *self._drivers(repository)) for part in ("-c", option)]
        argv = [self._git, "-C", str(repository), *options, *args]
        return run(argv, {**clean_env(), **(env or {})}, timeout_s, stdin)

    def text(self, repository: Path, *args: str, env: Mapping[str, str] | None = None, stdin: bytes = b"") -> str:
        return checked(self.run(repository, *args, env=env, stdin=stdin), args).text

    def _drivers(self, repository: Path) -> Sequence[str]:
        """Filtros e drivers têm nome livre. Por isso é preciso ler os nomes para poder anulá-los."""
        listing = run(
            [self._git, "-C", str(repository), "config", "--includes", "--name-only", "-z", "--list"],
            clean_env(),
            LOCAL_TIMEOUT_S,
        )
        names = checked(listing, ("config",)).text.split("\0")
        found = []
        for name in dict.fromkeys(names):
            section, _, rest = name.partition(".")
            driver, _, key = rest.rpartition(".")
            value = _DRIVERS.get((section.lower(), key.lower()))
            if driver and value is not None:
                if "=" in name:  # "-c" não consegue representar este nome, então ele não pode ser anulado
                    raise PermanentError("a configuração do repositório tem um driver com nome não aceito")
                found.append(f"{name}={value}")
        return found


def clean_env() -> dict[str, str]:
    """Sem credencial, sem a configuração da pessoa e sem variáveis GIT_* herdadas."""
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": "/var/empty",
        "LC_ALL": "C",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_OPTIONAL_LOCKS": "0",  # sem isto, `git status` regrava o índice da pessoa
    }


def checked(done: Done, args: Sequence[str]) -> Done:
    if done.code is None:
        raise TransientError(f"git {args[0]} passou do tempo")
    if not done.ok:
        raise PermanentError(f"git {args[0]} falhou: {done.err[:200]}")
    return done
