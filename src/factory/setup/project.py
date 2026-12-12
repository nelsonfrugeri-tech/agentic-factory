"""Leitura do projeto da pessoa no commit da base. Só leitura: nada aqui grava no repositório dela."""

from __future__ import annotations

import configparser
import os
import posixpath
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from factory.contracts import DeliveryConfig, FactoryConfig, PermanentError
from factory.setup.commands import Done, run

CONFIG_PATH: Final = "factory.yml"
CI_PATH: Final = ".github/workflows/factory.yml"
PRESETS_PATH: Final = ".specify/presets"
# O uv não lê o uv.lock nesta instalação: a espera de 7 dias vai no comando.
UV_TOOL_INSTALL: Final = "uv tool install --force --exclude-newer '7 days'"
PROTECTED: Final = (
    ".github/**",
    ".factory/**",
    ".claude/**",
    ".specify/**",
    ".mcp.json",
    "factory.yml",
    "AGENTS.md",
    "CLAUDE.md",
)
CHECKERS: Final = ("mypy", "pyright")
_NAME: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_REGULAR: Final = {"100644", "100755"}
_LINK: Final = "120000"


def git(root: Path, *args: str, env: Mapping[str, str] | None = None, stdin: bytes = b"") -> Done:
    """Sem hooks, sem pergunta de senha e sem buscar na rede o que faltar."""
    clean = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    safe = {"GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
    argv = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-C", str(root), *args]
    return run(argv, timeout=60, env={**clean, **safe, **(env or {})}, stdin=stdin)


def repository_root(path: Path) -> Path:
    result = git(path, "rev-parse", "--show-toplevel")
    if not result.ok:
        raise PermanentError(f"{path} não é uma pasta de um repositório git.")
    return Path(result.text.rstrip("\n"))


def github_project(root: Path) -> str:
    """OWNER/REPO do remoto. O endereço nunca aparece em mensagem: pode ter um token dentro."""
    names = git(root, "remote").text.split()
    for name in sorted(names, key=lambda item: item != "origin"):
        url = git(root, "remote", "get-url", name).text.strip()
        match = re.fullmatch(
            r"(?:https://(?:[^/@]+@)?github\.com/|(?:ssh://)?git@github\.com[:/])([\w.-]+)/([\w.-]+?)(?:\.git)?/?", url
        )
        if match:
            return f"{match[1]}/{match[2]}"
    raise PermanentError("Este projeto não tem um remoto no GitHub. Publique o projeto no GitHub e peça de novo.")


def base_candidates(root: Path) -> list[str]:
    """A branch padrão que o remoto informou vem primeiro."""
    head = git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").text.strip()
    known = [head.removeprefix("origin/")] if head.startswith("origin/") else []
    return list(dict.fromkeys([*known, "main", "master"]))


# --------------------------------------------------------------------------- arquivos da base


@dataclass(frozen=True, slots=True)
class Tree:
    """Arquivos de um commit, lidos do banco do git. Mudança não commitada não entra."""

    root: Path
    entries: Mapping[str, tuple[str, str]]  # caminho -> (modo, blob)

    @staticmethod
    def load(root: Path, sha: str) -> Tree:
        result = git(root, "ls-tree", "-r", "-z", "--full-tree", sha)
        if not result.ok:
            raise PermanentError(
                "A sua cópia não tem a versão atual do GitHub. Atualize com `git fetch` e peça de novo."
            )
        entries = {}
        for row in result.out.split(b"\0"):
            if row:
                meta, _, path = row.partition(b"\t")
                mode, _, blob = meta.decode().split(" ")
                entries[path.decode("utf-8", "surrogateescape")] = (mode, blob)
        return Tree(root, entries)

    def read(self, path: str) -> bytes | None:
        mode, blob = self.entries.get(path, ("", ""))
        if mode not in _REGULAR:
            return None
        result = git(self.root, "cat-file", "blob", blob)
        if not result.ok:
            raise PermanentError(f"Não consegui ler {path} no repositório. Rode `git fetch` e peça de novo.")
        return result.out

    def locate(self, path: str) -> str | None:
        """Segue os links simbólicos do repositório. None: o destino sai dele ou não pode receber o arquivo."""
        for _ in range(10):
            parts = path.split("/")
            for size in range(1, len(parts) + 1):
                prefix = "/".join(parts[:size])
                mode, blob = self.entries.get(prefix, ("", ""))
                if mode == _LINK:
                    link = git(self.root, "cat-file", "blob", blob).out.decode("utf-8", "surrogateescape")
                    target = posixpath.normpath(posixpath.join(posixpath.dirname(prefix), link, *parts[size:]))
                    if link.startswith("/") or target.startswith("../") or target in ("..", ".") or not link:
                        return None
                    path = target
                    break
                if mode and size < len(parts):
                    return None  # há um arquivo, ou submódulo, no lugar da pasta
            else:
                blocked = any(item.startswith(f"{path}/") for item in self.entries)
                return None if blocked or self.entries.get(path, ("100644", ""))[0] not in _REGULAR else path
        return None


# --------------------------------------------------------------------------- linguagem e comandos


def detect(tree: Tree, project_id: str, base_branch: str) -> FactoryConfig:
    """Só Python com uv nesta entrega: a regra de dependências precisa de um lockfile que ela saiba ler."""
    raw = tree.read("pyproject.toml")
    if raw is None:
        raise PermanentError(
            "Não achei um pyproject.toml na raiz da branch base. Nesta entrega, a factory prepara só projetos Python."
        )
    if tree.read("uv.lock") is None:
        raise PermanentError("Falta o uv.lock na raiz da branch base. Rode `uv lock`, faça o commit e peça de novo.")
    try:
        project = tomllib.loads(raw.decode())
    except ValueError as error:
        raise PermanentError("O pyproject.toml da branch base tem erro de formato.") from error

    tools = _declared_tools(project)
    if "pytest" not in tools:
        raise PermanentError(
            "O projeto não declara o pytest. Sem testes, a factory não consegue provar nada. "
            "Adicione com `uv add --dev pytest`, crie um teste, faça o commit e peça de novo."
        )
    checks = [_checker_command(name, tree, project) for name in CHECKERS if name in tools]
    if "ruff" in tools:
        checks.append("uv run ruff check")
    options = "".join(
        dict.fromkeys(tools[name] for name in ("pytest", "pytest-cov", *CHECKERS, "ruff") if name in tools)
    )
    script, name = _command_name(project)
    return FactoryConfig(
        schema=1,
        language="python",
        base_branch=base_branch,
        install=f"uv sync --locked{options}",
        start="",
        health=f"uv run {script} --help" if script else "",
        test="uv run pytest",
        stop="",
        checks=tuple(checks),
        lockfile="uv.lock",
        coverage_artifact="coverage-json",
        protected_paths=PROTECTED,
        delivery=DeliveryConfig(
            install=f"{UV_TOOL_INSTALL} git+https://github.com/{project_id}@{{ref}}" if script else "",
            smoke=f"{script} --help" if script else "",
            uninstall=f"uv tool uninstall {name}" if script else "",
        ),
    )


def coverage_command(tree: Tree) -> str:
    """`python -m` faz o pytest do projeto enxergar o pytest-cov acrescentado só no CI."""
    raw = tree.read("pyproject.toml") or b""
    extra = "" if "pytest-cov" in _declared_tools(tomllib.loads(raw.decode())) else "--with pytest-cov==7.1.0 "
    return f"uv run {extra}python -m pytest --cov --cov-report=json:coverage.json"


def _declared_tools(project: Mapping[str, object]) -> dict[str, str]:
    """Ferramenta declarada -> opção do `uv sync` que a instala. Vazio: já vem por padrão."""
    found: dict[str, str] = {}
    table = _table(project, "project")
    tool_uv = _table(_table(project, "tool"), "uv")
    defaults = tool_uv.get("default-groups", ["dev"])
    sources: list[tuple[str, object]] = [
        ("", table.get("dependencies")),
        ("", tool_uv.get("dev-dependencies")),
    ]
    for name, items in _table(project, "dependency-groups").items():
        default = defaults == "all" or (isinstance(defaults, list) and name in defaults)
        sources.append(("" if default else f" --group {name}", items))
    for name, items in _table(table, "optional-dependencies").items():
        sources.append((f" --extra {name}", items))
    for option, items in sources:
        if option and not _NAME.fullmatch(option.split()[-1]):
            continue
        for item in items if isinstance(items, list) else []:
            match = _NAME.match(item) if isinstance(item, str) else None
            if match:
                found.setdefault(re.sub(r"[-_.]+", "-", match[0]).lower(), option)
    return found


def _checker_command(name: str, tree: Tree, project: Mapping[str, object]) -> str:
    """Sem alvo configurado, aponta para src/, ou para a raiz."""
    command = f"uv run {name}"
    if name != "mypy":
        return command
    config = _table(_table(project, "tool"), "mypy")
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    for path in ("mypy.ini", ".mypy.ini", "setup.cfg"):
        try:
            parser.read_string((tree.read(path) or b"").decode("utf-8", "replace"))
        except configparser.Error:
            continue
    targets = {"files", "packages", "modules"}
    if targets & set(config) or (parser.has_section("mypy") and targets & set(parser["mypy"])):
        return command
    return f"{command} {'src' if any(path.startswith('src/') for path in tree.entries) else '.'}"


def _command_name(project: Mapping[str, object]) -> tuple[str | None, str]:
    table = _table(project, "project")
    name = table.get("name")
    scripts = [item for item in _table(table, "scripts") if _NAME.fullmatch(item)]
    if not isinstance(name, str) or not _NAME.fullmatch(name) or not scripts:
        return None, ""
    return (name if name in scripts else scripts[0]), name


def _table(data: Mapping[str, object], key: str) -> Mapping[str, object]:
    value = data.get(key)
    return value if isinstance(value, dict) else {}


def config_notes(config: Mapping[str, object]) -> list[str]:
    """O que a pessoa precisa conferir no factory.yml gerado."""
    checks = str(config["checks"])
    delivery = _table(config, "delivery")
    notes = []
    if not any(checker in checks for checker in CHECKERS):
        notes.append("Não achei verificador de tipos. Se quiser um, adicione o mypy e inclua em `checks`.")
    if "ruff" not in checks:
        notes.append("Não achei lint. Se quiser um, adicione o ruff e inclua em `checks`.")
    if delivery.get("install"):
        notes.append(f"O teste depois da entrega é `{delivery['smoke']}`. Confirme que ele termina sem erro.")
    else:
        notes.append("O projeto não tem comando próprio. Preencha `health` e `delivery` no `factory.yml`.")
    return notes
