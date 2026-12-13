"""Diagnóstico: o que falta e como resolver. Nenhum texto sai da saída crua de um programa."""

from __future__ import annotations

import platform
import re
import shutil
from collections.abc import Sequence
from pathlib import Path

from factory.assets import kit_fix, kit_problems
from factory.contracts import CLAUDE_MIN_VERSION, CheckItem, FactoryError
from factory.documents import load_factory_config
from factory.setup.claude_plugin import plugin_check
from factory.setup.commands import Done, run
from factory.setup.files import REINSTALL, read, sha256
from factory.setup.harnesses import CLAUDE, find_program
from factory.setup.langfuse import ENV_NAME, keys_accepted, langfuse_env, langfuse_running, start_command, ways_out
from factory.setup.project import CI_PATH, CONFIG_PATH, PRESETS_PATH, github_project, repository_root
from factory.setup.state import load_state
from factory.setup.tools import GITLEAKS_VERSION, SPECIFY_VERSION, gitleaks_path, specify_ready

ORCA_APP = Path("/Applications/Orca.app")
LOGIN = "Rode no terminal: gh auth login -h github.com -s workflow"
MISSING_SCOPE = "falta permissão no gh: "
PREPARE = 'Peça na conversa: "prepare este projeto".'


def is_macos() -> bool:
    return platform.system() == "Darwin"


def machine_checks(home: Path, assets: Path) -> list[CheckItem]:
    return [
        _item("macOS", is_macos(), "sistema suportado", "esta entrega só funciona no macOS", "Use um Mac."),
        _kit(assets),
        *_claude_checks(home, assets),
        *_home_checks(home),
        _orca(),
        _langfuse(home, assets),
    ]


def logged_in() -> bool:
    gh = shutil.which("gh")
    return gh is not None and _login_status(gh).ok


def github_check() -> CheckItem:
    """Confere o login e o escopo `workflow`, exigido para publicar o CI. Não mostra conta nem token."""
    name = "GitHub"
    gh = shutil.which("gh")
    if gh is None:
        return _gh()
    status = _login_status(gh)
    if not status.ok:
        return CheckItem(name, False, "o gh não está conectado", LOGIN)
    scopes = re.search(r"Token scopes:(.*)", status.text)
    if scopes is None:
        return CheckItem(name, False, "o gh está conectado, mas não informa as permissões do acesso", LOGIN)
    missing = ",".join(sorted({"repo", "workflow"} - set(re.findall(r"[\w:]+", scopes[1]))))
    if missing:
        fix = f"Rode no terminal: gh auth refresh -h github.com -s {missing}"
        return CheckItem(name, False, f"{MISSING_SCOPE}{missing}", fix)
    return CheckItem(name, True, "gh conectado, com permissão para publicar o CI", None)


def project_checks(path: Path) -> list[CheckItem]:
    try:
        root = repository_root(path)
        project = github_project(root)
    except FactoryError as error:
        return [CheckItem("Projeto", False, str(error), "Abra a conversa na pasta de um projeto com GitHub.")]
    items = [CheckItem("Projeto", True, project, None)]
    try:
        load_factory_config(root / CONFIG_PATH)
        items.append(CheckItem(CONFIG_PATH, True, "válido", None))
    except FactoryError as error:
        items.append(CheckItem(CONFIG_PATH, False, str(error), PREPARE))
    for name, relative in (("CI da factory", CI_PATH), ("spec-kit", PRESETS_PATH)):
        items.append(_item(name, (root / relative).exists(), "presente", f"não achei {relative} aqui", PREPARE))
    return items


def claude_program() -> CheckItem:
    """Instalado, respondendo e na versão que abre os agentes."""
    name, found = "Claude Code", find_program(CLAUDE)
    if found is None:
        return CheckItem(name, False, "não achei", "Instale o Claude Code: https://code.claude.com/docs/en/setup")
    numbers = re.match(r"\d+\.\d+\.\d+", found.version or "")
    if numbers is None:
        return CheckItem(name, False, "não respondeu", "Veja o que houve, no terminal: claude --version")
    detail = f"{found.version}, em {found.executable}"
    if tuple(map(int, numbers[0].split("."))) < CLAUDE_MIN_VERSION:
        needed = ".".join(map(str, CLAUDE_MIN_VERSION))
        return CheckItem(name, False, f"{detail}; preciso da {needed} ou mais nova", "Rode no terminal: claude update")
    return CheckItem(name, True, detail, None)


def missing_programs() -> list[CheckItem]:
    """O que a pessoa precisa instalar antes. A factory só explica."""
    return [item for item in (claude_program(), _orca(), _gh()) if not item.ok]


def _gh() -> CheckItem:
    found = shutil.which("gh") is not None
    return _item("GitHub", found, "gh instalado", "não achei o gh", "Instale o gh: https://cli.github.com/")


def _login_status(gh: str) -> Done:
    return run([gh, "auth", "status", "--active", "--hostname", "github.com"], timeout=30)


def _claude_checks(home: Path, assets: Path) -> list[CheckItem]:
    program, claude = claude_program(), shutil.which(CLAUDE.executable)
    return [program, plugin_check(home, assets, claude)] if program.ok and claude else [program]


def _kit(assets: Path) -> CheckItem:
    problems = kit_problems(assets)
    bad = f"diferente da versão oficial: {', '.join(problems[:3])}; nenhum agente abre assim"
    return _item("Arquivos da factory", not problems, "íntegros", bad, f"Rode no terminal: {kit_fix(assets)}")


def _home_checks(home: Path) -> list[CheckItem]:
    if not home.is_dir():
        return [CheckItem("Pasta da factory", False, f"não achei {home}", REINSTALL)]
    private = home.stat().st_mode & 0o077 == 0
    items = [_item("Pasta da factory", private, str(home), f"outras contas conseguem abrir {home}", REINSTALL)]
    try:
        state = load_state(home)
    except FactoryError as error:
        return [*items, CheckItem("Instalação", False, str(error), "Guarde uma cópia e peça ajuda.")]
    if state is None:
        return [*items, CheckItem("Instalação", False, "a instalação não terminou", REINSTALL)]
    program = read(gitleaks_path(home))
    key = str(gitleaks_path(home).relative_to(home))
    intact = program is not None and state.files.get(key) == sha256(program)
    items.append(_item(f"Gitleaks {GITLEAKS_VERSION}", intact, "íntegro", "ausente ou alterado", REINSTALL))
    ready = specify_ready(home)
    items.append(_item(f"spec-kit {SPECIFY_VERSION}", ready, "pronto", "ausente ou incompleto", REINSTALL))
    return items


def _orca() -> CheckItem:
    found = shutil.which("orca") is not None or ORCA_APP.exists()
    fix = "Instale o Orca: https://orca.dev"
    return _item("Orca", found, "instalado", "não achei o Orca, onde os agentes aparecem", fix)


def _langfuse(home: Path, assets: Path) -> CheckItem:
    """Opcional: a falta dele não reprova. Senha aberta a outras contas, ou que o Langfuse não aceita, reprova."""
    name = "Langfuse (opcional)"
    path = langfuse_env(home)
    if not path.exists():
        return CheckItem(name, True, "não preparado; a factory funciona sem ele", None)
    if path.stat().st_mode & 0o077:
        return CheckItem(name, False, f"outras contas conseguem ler {ENV_NAME}", f"Rode: chmod 600 {path}")
    start = start_command(home, assets)
    if not langfuse_running():
        return CheckItem(name, True, "preparado, mas parado", f"Para ligar: {start}")
    accepted = keys_accepted(home)
    if accepted:
        return CheckItem(name, True, "no ar, e aceita as senhas da factory", None)
    ways = f"{ways_out(home, assets)}\n      Depois, ligue de novo: {start}"
    if accepted is None:
        hint = "Tente de novo em um minuto. Se continuar, o histórico pode ter sido criado com outra senha. "
        return CheckItem(name, False, "no ar, mas não consegui conferir as senhas", hint + ways)
    return CheckItem(name, False, f"no ar, mas não aceita as senhas de {ENV_NAME}", ways)


def _item(name: str, ok: bool, good: str, bad: str, fix: str) -> CheckItem:
    return CheckItem(name, ok, good if ok else bad, None if ok else fix)


def render(items: Sequence[CheckItem]) -> str:
    rows = []
    for item in items:
        rows.append(f"{'ok   ' if item.ok else 'falta'} {item.name}: {item.detail}")
        if item.fix:
            rows.append(f"      {item.fix}")
    return "\n".join(rows)
