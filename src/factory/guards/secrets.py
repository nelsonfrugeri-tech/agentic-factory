"""Procura segredos em todos os commits de um intervalo, com o gitleaks e as regras da factory."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from factory.contracts import Finding, PermanentError, Severity, ShaPair
from factory.guards.redactor import TextRedactor

LEAKS_FOUND: Final = 42  # diferente de 1, que o gitleaks também usa para erro
TIMEOUT_S: Final = 120
MESSAGE_LOCATION: Final = "mensagem do commit"
# --text: arquivo "binário" também é lido. --remerge-diff: mostra o que só o commit de merge trouxe.
_DIFF_OPTIONS: Final = ("--patch", "--text", "--remerge-diff", "--unified=0", "--no-renames", "--no-color")
_BLOCK: Final = re.compile(rb"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_SHA: Final = re.compile(r"[0-9a-f]{40}")


@dataclass(frozen=True, slots=True)
class _Origin:
    commit: str
    location: str
    line: int | None


class GitleaksScanner:
    """Entrega ao gitleaks só o texto que os commits trouxeram e guarda de onde veio cada linha.

    O gitleaks não vê nomes de arquivo: as regras padrão dele pulam nomes como "gitleaks.toml", "*.svg" e
    "node_modules/", e o agente escolhe os nomes. Os commits são lidos por um repositório vazio, criado na hora, que só
    aponta para os objetos do projeto. Assim não valem a configuração do git, os atributos, o .gitleaks.toml e o
    .gitleaksignore do projeto, que o agente consegue escrever.
    """

    def __init__(self, executable: Path, config: Path) -> None:
        self._executable = executable.absolute()
        self._config = config.absolute()

    def scan_commits(self, repo: Path, shas: ShaPair) -> Sequence[Finding]:
        if not _SHA.fullmatch(shas.head) or not _SHA.fullmatch(shas.base):
            raise PermanentError("procura de segredos: SHA inválido")
        if not self._config.is_file():
            raise PermanentError("procura de segredos: falta a configuração da factory")
        with tempfile.TemporaryDirectory(prefix="factory-segredos-") as name:
            folder = Path(name)
            isolated = _isolated_repository(repo, folder / "repo.git")
            lines, origins = _new_text(isolated, f"{shas.base}..{shas.head}")
            if not lines:
                return ()
            found = self._run(folder, b"\n".join(lines) + b"\n")
        try:
            return tuple(_finding(origins[int(item["StartLine"]) - 1], str(item["RuleID"])) for item in found)
        except KeyError, IndexError, TypeError, ValueError:
            raise PermanentError("procura de segredos: relatório do gitleaks fora do esperado") from None

    def _run(self, folder: Path, text: bytes) -> list[dict[str, Any]]:
        report, no_ignores = folder / "report.json", folder / "vazio"
        no_ignores.mkdir()
        argv = [str(self._executable), "stdin", "--config", str(self._config), "--ignore-gitleaks-allow"]
        argv += ["--gitleaks-ignore-path", str(no_ignores), "--redact=100", "--no-banner"]
        argv += ["--exit-code", str(LEAKS_FOUND), "--report-format", "json", "--report-path", str(report)]
        try:
            done = subprocess.run(
                argv, cwd=no_ignores, env=_clean_env(), input=text, capture_output=True, timeout=TIMEOUT_S
            )
            found = json.loads(report.read_bytes())
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            raise PermanentError(f"procura de segredos: o gitleaks falhou ({type(error).__name__})") from None
        # Código e relatório precisam contar a mesma história. Senão, não dá para confiar.
        if not isinstance(found, list) or done.returncode != (LEAKS_FOUND if found else 0):
            raise PermanentError(f"procura de segredos: o gitleaks falhou (código {done.returncode})")
        return found


def _finding(origin: _Origin, rule: str) -> Finding:
    location = TextRedactor().redact(origin.location)
    return Finding(
        severity=Severity.BLOCKING,
        criterion=None,
        location=location,
        line=origin.line,
        title="Segredo no commit",
        body=f"Regra {rule}, commit {origin.commit[:7]}. Remova o valor do histórico e troque a credencial.",
        fingerprint=hashlib.sha256(f"none\n{location}".encode()).hexdigest(),
    )


# --------------------------------------------------------------------------- texto novo


def _new_text(repo: Path, span: str) -> tuple[list[bytes], list[_Origin]]:
    """As linhas acrescentadas e as mensagens de todos os commits do intervalo, cada uma com a sua origem."""
    lines: list[bytes] = []
    origins: list[_Origin] = []
    for commit in _git(repo, "rev-list", span).decode().split():
        for line in _git(repo, "show", "--no-patch", "--format=%B", commit).splitlines():
            lines.append(line)
            origins.append(_Origin(commit, MESSAGE_LOCATION, None))
        for location, number, line in _added_lines(_git(repo, "show", "--format=", *_DIFF_OPTIONS, commit)):
            lines.append(line)
            origins.append(_Origin(commit, location, number))
    return lines, origins


def _added_lines(patch: bytes) -> Iterator[tuple[str, int, bytes]]:
    """Dentro de um bloco, conta as linhas anunciadas no cabeçalho: o conteúdo não consegue imitar um cabeçalho."""
    location, number, removed, added = "", 0, 0, 0
    for line in patch.split(b"\n"):
        if removed or added:
            if line.startswith(b"-"):
                removed -= 1
            elif line.startswith(b"+"):
                yield location, number, line[1:]
                number, added = number + 1, added - 1
        elif line.startswith(b"+++ "):
            location = line[4:].decode("utf-8", "replace").strip('"').removeprefix("b/")
        elif block := _BLOCK.match(line):
            removed, number, added = int(block[1] or 1), int(block[2]), int(block[3] or 1)


# --------------------------------------------------------------------------- git


def _isolated_repository(repo: Path, target: Path) -> Path:
    _git(target.parent, "init", "--quiet", "--bare", "--template=", str(target))
    (target / "objects" / "info").mkdir(exist_ok=True)
    (target / "objects" / "info" / "alternates").write_text(f"{_objects_folder(repo)}\n", encoding="utf-8")
    return target


def _objects_folder(repo: Path) -> Path:
    """Acha os objetos lendo arquivos: rodar o git dentro do projeto usaria a configuração dele."""
    try:
        folder = repo / ".git"
        if folder.is_file():  # worktree
            folder = repo / folder.read_text(encoding="utf-8").removeprefix("gitdir:").strip()
            folder = folder / (folder / "commondir").read_text(encoding="utf-8").strip()
        elif not folder.exists():  # repositório sem cópia de trabalho
            folder = repo
        return (folder / "objects").resolve(strict=True)
    except OSError:
        raise PermanentError("procura de segredos: a pasta não é um repositório git") from None


def _git(folder: Path, *args: str) -> bytes:
    try:
        done = subprocess.run(["git", *args], cwd=folder, env=_clean_env(), capture_output=True, timeout=TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PermanentError(f"procura de segredos: o git falhou ({type(error).__name__})") from None
    if done.returncode != 0:
        raise PermanentError(f"procura de segredos: o git falhou em {args[0]}")
    return done.stdout


def _clean_env() -> dict[str, str]:
    """Sem GITLEAKS_CONFIG, GIT_DIR e afins, que mudariam o que é lido."""
    return {
        "PATH": os.environ.get("PATH", os.defpath),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_NO_LAZY_FETCH": "1",
    }
