"""Preparação do projeto da pessoa: planeja com leitura e entrega em uma branch local."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Final

import yaml

from factory.assets import assets_dir
from factory.contracts import (
    CheckItem,
    Clock,
    FactoryConfig,
    PermanentError,
    PlannedFile,
    PreparationPlan,
    PreparationResult,
    Workspace,
)
from factory.setup.checks import machine_checks, project_checks
from factory.setup.commands import run
from factory.setup.files import private_dir, sha256
from factory.setup.project import (
    CI_PATH,
    CONFIG_PATH,
    Tree,
    base_candidates,
    config_notes,
    coverage_command,
    detect,
    github_name,
    repository_root,
)
from factory.setup.tools import SPECIFY_VERSION, specify_path, specify_python

AGENTS_PATH: Final = "AGENTS.md"
MANIFEST_PATH: Final = ".factory/managed.json"
MANAGED_VERSION: Final = 1
TITLE: Final = "Preparar o projeto para a agentic-factory"
TEMPLATES: Final = assets_dir() / "project-kit"
_TIMESTAMP: Final = re.compile(r'"20\d\d-\d\d-\d\dT[\d:.]+(?:\+00:00|Z)"')
_BLOCK: Final = re.compile(
    r"<!-- factory:begin v\d+ sha256=(?P<sha>[0-9a-f]{64}) -->\r?\n(?P<body>.*?)<!-- factory:end -->\r?\n?", re.DOTALL
)


class FactorySetup:
    """Implementa ProjectSetup."""

    def __init__(self, home: Path, assets: Path, workspace: Workspace, clock: Clock) -> None:
        self._home = home
        self._assets = assets
        self._workspace = workspace
        self._clock = clock

    # ----------------------------------------------------------------------- diagnóstico

    def diagnose(self, project_path: Path | None) -> Sequence[CheckItem]:
        return [*machine_checks(self._home, self._assets), *(project_checks(project_path) if project_path else [])]

    # ----------------------------------------------------------------------- plano

    def plan(self, project_path: Path) -> PreparationPlan:
        root = repository_root(project_path)
        name = github_name(root)
        base_branch, base_sha = self._base(root)
        tree = Tree.load(root, base_sha)
        config = detect(tree, name, base_branch)

        wanted = {CONFIG_PATH: _config_text(config), CI_PATH: _ci_text(config, coverage_command(tree))}
        wanted.update(self._spec_kit())
        files, kept = _merge(tree, wanted)
        agents = _agents(tree, config)
        if agents is None:
            kept.append(AGENTS_PATH)
        elif agents.content.encode() != tree.read(agents.path):
            files.append(agents)
        workflows = [path for path in tree.entries if path.startswith(".github/workflows/")]
        changed = {item.path for item in files}
        # O nome vem da base e do conteúdo: o mesmo plano acha a mesma branch.
        content = json.dumps([base_sha, [[item.path, item.content] for item in files]], ensure_ascii=False)
        return PreparationPlan(
            github_name=name,
            project_path=root,
            base_branch=base_branch,
            base_sha=base_sha,
            branch=f"factory/setup-{sha256(content.encode())[:12]}",
            files=tuple(files),
            kept=tuple(sorted({*kept, *workflows} - changed - _unchanged(tree, wanted))),
        )

    def _base(self, root: Path) -> tuple[str, str]:
        """Uma branch local. Sem nome conhecido, vale aquela em que a pessoa está, e o form a mostra."""
        for branch in (*base_candidates(root), self._workspace.current_branch(root)):
            sha = self._workspace.branch_head(root, branch) if branch else None
            if branch and sha:
                return branch, sha
        raise PermanentError(
            "Não achei a branch principal deste projeto. Faça o primeiro commit na `main` e peça de novo."
        )

    def _spec_kit(self) -> dict[str, str]:
        """Gera os arquivos do spec-kit em uma pasta vazia da factory, sem rede."""
        specify = specify_path(self._home)
        preset = self._assets / "spec-factory" / "factory-cycle"
        if not specify.exists():
            raise PermanentError("Falta o spec-kit da factory. Rode no terminal: factory install")
        if not (preset / "preset.yml").is_file():
            raise PermanentError("A instalação da factory está sem o preset do spec-kit. Reinstale a factory.")
        with self._work_dir() as name:
            work = Path(name) / "project"
            fake_home = Path(name) / "home"
            work.mkdir()
            fake_home.mkdir()
            env = {
                "HOME": str(fake_home),
                "PATH": os.environ.get("PATH", os.defpath),
                "NO_COLOR": "1",
                "LC_ALL": "en_US.UTF-8",
                "SPECKIT_PYTHON_EXECUTABLE": str(specify_python(self._home)),
            }
            init = ("init", "--here", "--force", "--non-interactive", "--ignore-agent-tools")
            commands = (
                (*init, "--integration", "claude", "--script", "sh"),
                ("preset", "add", "--dev", str(preset)),
            )
            for command in commands:
                result = run([str(specify), *command], timeout=90, env=env, cwd=work)
                if not result.ok:
                    raise PermanentError(f"O spec-kit falhou em `{command[0]}`: {result.error}. Rode: factory install")
            paths = sorted(path for path in work.rglob("*") if path.is_file() and not path.is_symlink())
            # A hora da geração viraria uma mudança nova a cada pedido.
            return {
                path.relative_to(work).as_posix(): _TIMESTAMP.sub(
                    '"2026-12-08T00:00:00+00:00"', path.read_text(encoding="utf-8")
                )
                for path in paths
            }

    def _work_dir(self) -> tempfile.TemporaryDirectory[str]:
        private_dir(self._home / "setup")
        return tempfile.TemporaryDirectory(dir=self._home / "setup")

    # ----------------------------------------------------------------------- entrega

    def apply(self, plan: PreparationPlan) -> PreparationResult:
        if not plan.files:
            return PreparationResult(None, ())
        branch, base = plan.branch, plan.base_branch
        if self._workspace.branch_head(plan.project_path, branch) is None:
            files = {item.path: item.content.encode() for item in plan.files}
            self._workspace.commit_files(plan.project_path, plan.base_sha, files, branch, TITLE)
        adopt = (
            f"Veja o que entra com `git diff {base}...{branch}`. Para aceitar, na `{base}`, rode `git merge {branch}`. "
            "A primeira feature começa depois disso."
        )
        return PreparationResult(branch, (adopt, *_notes(plan)))


# --------------------------------------------------------------------------- o que muda e o que fica


def _merge(tree: Tree, wanted: Mapping[str, str]) -> tuple[list[PlannedFile], list[str]]:
    """Só troca arquivo que a factory pôs e ninguém editou. O resto do que existe fica."""
    recorded = _recorded(tree)
    hashes = dict(recorded)
    files: list[PlannedFile] = []
    kept: list[str] = []
    for path, content in wanted.items():
        if tree.locate(path) != path:
            kept.append(path)  # passa por link simbólico, ou há outra coisa no lugar
            continue
        data = content.encode()
        current = tree.read(path)
        if current is not None and current != data and recorded.get(path) != sha256(current):
            kept.append(path)
            continue
        hashes[path] = sha256(data)
        if current != data:
            files.append(PlannedFile(path, content, replaces=current is not None))
    manifest = json.dumps({"version": MANAGED_VERSION, "files": hashes}, indent=2, sort_keys=True) + "\n"
    if tree.locate(MANIFEST_PATH) != MANIFEST_PATH:
        raise PermanentError(f"{MANIFEST_PATH} não pode ser um link ou uma pasta neste projeto.")
    current = tree.read(MANIFEST_PATH)
    if current != manifest.encode():
        files.append(PlannedFile(MANIFEST_PATH, manifest, replaces=current is not None))
    return files, kept


def _recorded(tree: Tree) -> dict[str, str]:
    """Ilegível conta como vazio: aí tudo o que existe é tratado como da pessoa."""
    try:
        files = json.loads(tree.read(MANIFEST_PATH) or b"{}").get("files", {})
        return {str(path): str(digest) for path, digest in files.items()}
    except ValueError, AttributeError:
        return {}


def _unchanged(tree: Tree, wanted: Mapping[str, str]) -> set[str]:
    return {path for path, content in wanted.items() if tree.read(path) == content.encode()}


def _agents(tree: Tree, config: FactoryConfig) -> PlannedFile | None:
    """Cria o AGENTS.md ou acrescenta o bloco marcado no destino real dele. None: a pessoa decide."""
    path = tree.locate(AGENTS_PATH)
    if path is None:
        return None
    block = _agents_block(config)
    raw = tree.read(path)
    if raw is None:
        return PlannedFile(path, f"# {AGENTS_PATH}\n\n{block}" if path == AGENTS_PATH else block, replaces=False)
    try:
        text = raw.decode()
    except UnicodeDecodeError:
        return None
    if "<!-- factory:begin" not in text:
        line = "\r\n" if "\r\n" in text else "\n"
        gap = "" if not text else line if text.endswith("\n") else line * 2
        return PlannedFile(path, text + gap + block.replace("\n", line), replaces=True)
    found = _BLOCK.search(text)
    if found is None or sha256(found["body"].replace("\r\n", "\n").encode()) != found["sha"]:
        return None  # bloco editado pela pessoa
    if "\r\n" in found[0]:
        block = block.replace("\n", "\r\n")
    return PlannedFile(path, text[: found.start()] + block + text[found.end() :], replaces=True)


# --------------------------------------------------------------------------- textos


def _template(name: str, **values: str) -> str:
    text = (TEMPLATES / name).read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace(f"@{key}@", value)
    return text


def _config_text(config: FactoryConfig) -> str:
    head = "# Como a agentic-factory instala, testa e entrega este projeto. Texto vazio quer dizer que não há.\n"
    data = asdict(config)
    data["checks"] = list(config.checks)
    data["protected_paths"] = list(config.protected_paths)
    body: str = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1000)
    return head + body


def _ci_text(config: FactoryConfig, test: str) -> str:
    text = _template("factory-ci.yml", BASE=json.dumps(config.base_branch), INSTALL=config.install, TEST=test)
    return text + "".join(f"      - name: Verificar\n        run: {check}\n" for check in config.checks)


def _agents_block(config: FactoryConfig) -> str:
    checks = "\n".join(f"| Verificar | `{check}` |" for check in config.checks) or "| Verificar | não há |"
    python = specify_python(Path("home")).relative_to("home").as_posix()
    body = _template(
        "agents-block.md",
        INSTALL=config.install,
        TEST=config.test,
        CHECKS=checks,
        SPECKIT=SPECIFY_VERSION,
        PYTHON=python,
    )
    return f"<!-- factory:begin v{MANAGED_VERSION} sha256={sha256(body.encode())} -->\n{body}<!-- factory:end -->\n"


def _notes(plan: PreparationPlan) -> list[str]:
    text = next((item.content for item in plan.files if item.path == CONFIG_PATH), None)
    if text is None:
        return []
    return config_notes(yaml.safe_load(text))
