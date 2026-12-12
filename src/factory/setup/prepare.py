"""Preparação do projeto da pessoa: planeja com leitura e entrega por PR."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Final

import yaml

from factory.assets import assets_dir
from factory.contracts import (
    REQUIRED_CHECK,
    CheckItem,
    Clock,
    FactoryConfig,
    GitHub,
    PermanentError,
    PlannedFile,
    PreparationPlan,
    PreparationResult,
    UnknownOutcomeError,
)
from factory.setup.checks import LOGIN, MISSING_SCOPE, github_check, machine_checks, project_checks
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
    git,
    github_project,
    repository_root,
)
from factory.setup.tools import SPECIFY_VERSION, specify_path, specify_python

AGENTS_PATH: Final = "AGENTS.md"
MANIFEST_PATH: Final = ".factory/managed.json"
MANAGED_VERSION: Final = 1
TITLE: Final = "Preparar o projeto para a agentic-factory"
AUTHOR: Final = ("agentic-factory", "agentic-factory@localhost.invalid")
TEMPLATES: Final = assets_dir() / "project-kit"
_TIMESTAMP: Final = re.compile(r'"20\d\d-\d\d-\d\dT[\d:.]+(?:\+00:00|Z)"')
_BLOCK: Final = re.compile(
    r"<!-- factory:begin v\d+ sha256=(?P<sha>[0-9a-f]{64}) -->\r?\n(?P<body>.*?)<!-- factory:end -->\r?\n?", re.DOTALL
)


class FactorySetup:
    """Implementa ProjectSetup."""

    def __init__(self, home: Path, assets: Path, github: GitHub, clock: Clock) -> None:
        self._home = home
        self._assets = assets
        self._github = github
        self._clock = clock

    # ----------------------------------------------------------------------- diagnóstico

    def diagnose(self, project_path: Path | None) -> Sequence[CheckItem]:
        github = github_check()
        problems = self._github.auth_problems()
        if github.ok and problems:
            github = CheckItem(github.name, False, "; ".join(problems), LOGIN)
        return [
            *machine_checks(self._home, self._assets),
            github,
            *(project_checks(project_path) if project_path else []),
        ]

    # ----------------------------------------------------------------------- plano

    def plan(self, project_path: Path) -> PreparationPlan:
        root = repository_root(project_path)
        project_id = github_project(root)
        base_branch, base_sha = self._base(root, project_id)
        tree = Tree.load(root, base_sha)
        config = detect(tree, project_id, base_branch)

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
        return PreparationPlan(
            project_id=project_id,
            project_path=root,
            base_branch=base_branch,
            base_sha=base_sha,
            files=tuple(files),
            kept=tuple(sorted({*kept, *workflows} - changed - _unchanged(tree, wanted))),
            github_changes=(
                f"Abrir um PR para `{base_branch}`. Nada é escrito direto nela.",
                f"Se `{base_branch}` não tem proteção: exigir PR atualizado com a base e o check `{REQUIRED_CHECK}` "
                "aprovado, inclusive de administradores. PRs já abertos também passam a precisar do check.",
                f"Se `{base_branch}` já tem proteção: só acrescentar essas duas exigências.",
                "Permitir squash merge no repositório.",
            ),
        )

    def _base(self, root: Path, project_id: str) -> tuple[str, str]:
        for branch in base_candidates(root):
            sha = self._github.branch_head(project_id, branch)
            if sha is not None:
                return branch, sha
        raise PermanentError(
            f"Não achei a branch principal de {project_id} no GitHub. Publique a `main` e peça de novo."
        )

    def _spec_kit(self) -> dict[str, str]:
        """Gera os arquivos do spec-kit em uma pasta vazia da factory, sem rede."""
        specify = specify_path(self._home)
        preset = self._assets / "spec-kit-preset" / "factory-cycle"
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
        problems = self._github.auth_problems()
        if problems:
            raise PermanentError(f"O GitHub ainda não está pronto: {'; '.join(problems)}. {LOGIN}")
        check = github_check()
        if check.detail.startswith(MISSING_SCOPE):  # sem o escopo `workflow`, o GitHub recusa o push do CI
            raise PermanentError(f"O GitHub ainda não está pronto: {check.detail}. {check.fix}")
        url = self._open_pr(plan) if plan.files else None
        pending = list(self._github.configure_repository(plan.project_id, plan.base_branch, REQUIRED_CHECK))
        if url is not None:
            pending = ["Revise o PR e faça o merge. A primeira feature começa depois dele.", *pending]
            pending += _notes(plan)
        return PreparationResult(url, tuple(pending))

    def _open_pr(self, plan: PreparationPlan) -> str:
        """O nome da branch vem do conteúdo: o mesmo plano acha o mesmo PR."""
        content = json.dumps([[item.path, item.content] for item in plan.files], ensure_ascii=False)
        branch = f"factory/setup-{sha256(content.encode())[:12]}"
        existing = self._github.find_pr(plan.project_id, branch)
        if existing is not None and existing.open:
            return existing.url
        if self._github.branch_head(plan.project_id, branch) is None:
            with self._work_dir() as name:
                source = Path(name) / "project.git"
                sha = _commit(plan, source, branch)
                self._github.push(plan.project_id, source, sha, branch)
        try:
            return self._github.open_pr(plan.project_id, branch, plan.base_branch, TITLE, _pr_body(plan)).url
        except UnknownOutcomeError:
            opened = self._github.find_pr(plan.project_id, branch)
            if opened is None or not opened.open:
                raise
            return opened.url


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


def _pr_body(plan: PreparationPlan) -> str:
    changed = [item.path for item in plan.files if item.replaces]
    return _template(
        "pr-body.md",
        SPECKIT=SPECIFY_VERSION,
        CHANGED=_bullets(f"`{path}`" for path in changed),
        KEPT=_bullets(f"`{path}`" for path in plan.kept),
        NOTES=_bullets(_notes(plan)),
    )


def _bullets(items: Iterable[str]) -> str:
    return "\n".join(f"- {item}" for item in items) or "Nenhum."


def _notes(plan: PreparationPlan) -> list[str]:
    text = next((item.content for item in plan.files if item.path == CONFIG_PATH), None)
    if text is None:
        return []
    return config_notes(yaml.safe_load(text))


# --------------------------------------------------------------------------- commit


def _commit(plan: PreparationPlan, repository: Path, branch: str) -> str:
    """Commit em repositório próprio, que só lê os objetos do repositório da pessoa.

    Sem checkout: nenhum hook, filtro ou arquivo dela é executado ou alterado. Mesma entrada, mesmo SHA.
    """
    objects = git(plan.project_path, "rev-parse", "--path-format=absolute", "--git-path", "objects").text.rstrip("\n")
    repository.mkdir()
    isolated = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

    def own(*args: str, stdin: bytes = b"", env: Mapping[str, str] | None = None) -> str:
        result = git(repository, *args, env={**isolated, **(env or {})}, stdin=stdin)
        if not result.ok:
            raise PermanentError(f"Não consegui montar o commit da preparação: {result.error}.")
        return result.text.strip()

    own("init", "--bare", "--quiet", ".")
    (repository / "objects" / "info" / "alternates").write_text(f"{objects}\n", encoding="utf-8")
    own("read-tree", plan.base_sha)
    modes = {}
    for row in own("ls-files", "-s", "-z").split("\0"):  # "<modo> <blob> <estágio>\t<caminho>"
        meta, _, path = row.partition("\t")
        modes[path] = meta.split(" ")[0]
    rows = []
    for item in plan.files:
        _check_path(item.path)
        blob = own("hash-object", "-w", "--stdin", stdin=item.content.encode())
        mode = modes.get(item.path, "100755" if item.content.startswith("#!") else "100644")
        rows.append(f"{mode} {blob}\t{item.path}")
    own("update-index", "-z", "--index-info", stdin="".join(f"{row}\0" for row in rows).encode())
    date = own("show", "-s", "--format=%cI", plan.base_sha)
    name, email = AUTHOR
    identity = {
        f"GIT_{who}_{key}": value
        for who in ("AUTHOR", "COMMITTER")
        for key, value in (("NAME", name), ("EMAIL", email), ("DATE", date))
    }
    tree = own("write-tree")
    sha = own("commit-tree", tree, "-p", plan.base_sha, "-m", TITLE, env=identity)
    own("update-ref", f"refs/heads/{branch}", sha)
    return sha


def _check_path(path: str) -> None:
    parts = path.split("/")
    if path.startswith("/") or {"", ".", "..", ".git"} & {part.lower() for part in parts}:
        raise PermanentError(f"Caminho inválido na preparação: {path}")
