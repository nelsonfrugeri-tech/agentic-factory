"""Scanners por código: Bandit e o scanner de segredos, só sobre o que a branch mudou.

O código da branch nunca é executado nem importado. Os arquivos saem do git, no SHA exato, para uma pasta temporária com
nomes trocados (f0.py, f1.py). Assim nenhuma configuração, pasta ignorada ou nome do projeto muda o que é analisado.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Final

from factory.contracts import FactoryError, Finding, SecretScanner, Severity, ShaPair
from factory.security.secrets import Secrets

GIT_TIMEOUT_S: Final = 30
BANDIT_TIMEOUT_S: Final = 120
MAX_FINDINGS: Final = 20

_SCANNER_CONFIG: Final = frozenset(
    {".bandit", "bandit.yaml", "bandit.yml", "bandit.toml", ".gitleaks.toml", ".gitleaksignore"}
)
_HARDCODED_PASSWORD: Final = frozenset({"B105", "B106", "B107"})  # a mensagem do Bandit traz o valor
_HUNK: Final = re.compile(rb"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", re.MULTILINE)
_IGNORE_MARK: Final = re.compile(r"#\s*nosec|gitleaks:allow", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class ScanResult:
    findings: tuple[Finding, ...]
    failures: tuple[str, ...]  # scanner que não rodou: nunca aprova
    notes: tuple[str, ...]  # o que a pessoa precisa saber e não é achado


class ScanError(Exception):
    """O scanner não deu uma resposta completa."""


def finding(
    severity: Severity, criterion: str | None, location: str, line: int | None, title: str, body: str
) -> Finding:
    fingerprint = hashlib.sha256(f"{criterion or 'none'}\n{location}".encode()).hexdigest()
    return Finding(severity, criterion, location, line, title, body, fingerprint)


def count_of(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def is_grave(severity: str, confidence: str, on_changed_line: bool) -> bool:
    """Falha grave: Bandit com gravidade e confiança altas em linha que a branch mudou, segredo ou `blocking` do agente.

    O agente pode acrescentar uma falha grave, mas nunca rebaixar a que o código achou.
    """
    return on_changed_line and severity == "HIGH" and confidence == "HIGH"


def scan(
    repo: Path, shas: ShaPair, changed: Sequence[str], bandit: Sequence[str], scanner: SecretScanner, secrets: Secrets
) -> ScanResult:
    findings: list[Finding] = []
    failures: list[str] = []
    notes: list[str] = []
    try:
        found, notes = _bandit(repo, shas, read_sources(repo, shas, changed), bandit)
        findings += found
    except (ScanError, OSError, ValueError, subprocess.SubprocessError) as error:
        failures.append(f"Bandit não concluiu a análise: {_why(error)}")
    try:
        for item in scanner.scan_commits(repo, shas):
            title = f"Segredo no código: {item.title}"
            findings.append(finding(Severity.BLOCKING, None, item.location, item.line, title, item.body))
    except (FactoryError, OSError, ValueError, subprocess.SubprocessError) as error:
        failures.append(f"A busca de segredos não concluiu: {_why(error)}")
    learn_code(repo, shas, changed, findings, secrets)
    for path in changed:
        if PurePosixPath(path).name in _SCANNER_CONFIG:
            notes.append(f"A branch mexe em {path}. A factory ignora essa configuração.")
    return ScanResult(
        tuple(hide_finding(item, secrets) for item in findings),
        tuple(secrets.hide(text) for text in failures),
        tuple(secrets.hide(text) for text in notes),
    )


def read_sources(repo: Path, shas: ShaPair, changed: Sequence[str]) -> dict[str, bytes]:
    return {path: content for path in changed if (content := read_file(repo, shas.head, path)) is not None}


def learn_code(
    repo: Path, shas: ShaPair, changed: Sequence[str], findings: Sequence[Finding], secrets: Secrets
) -> None:
    """Aprende os segredos do código mudado, para nenhum texto os mostrar. Se o git falhar, quem chama já sabe."""
    try:
        texts = {path: raw.decode(errors="replace") for path, raw in read_sources(repo, shas, changed).items()}
    except OSError, subprocess.SubprocessError:
        return
    for text in texts.values():
        secrets.learn(text)
    for item in findings:
        lines = texts.get(item.location, "").split("\n")
        if item.severity is Severity.BLOCKING and item.line is not None and item.line <= len(lines):
            secrets.learn_line(lines[item.line - 1])


def hide_finding(item: Finding, secrets: Secrets) -> Finding:
    """O local fica como está quando não tem segredo: ele identifica o achado entre rodadas."""
    texts = [secrets.hide(text) for text in (item.location, item.title, item.body)]
    return finding(item.severity, item.criterion, texts[0], item.line, texts[1], texts[2])


def _why(error: Exception) -> str:
    # A saída da ferramenta pode trazer trechos do código; fica só o tipo da falha.
    if isinstance(error, subprocess.TimeoutExpired):
        return "passou do tempo máximo"
    if isinstance(error, subprocess.CalledProcessError):
        return f"um comando saiu com erro {error.returncode}"
    return str(error) if isinstance(error, (ScanError, FactoryError)) else type(error).__name__


# --------------------------------------------------------------------------- git, só leitura


def git(repo: Path, *args: str) -> bytes:
    """Não usa configuração global, hooks, filtros externos nem rede."""
    env = {
        "PATH": os.environ.get("PATH", os.defpath), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C",
    }  # fmt: skip
    safe = ("-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}")
    command = ["git", *safe, "-C", str(repo), *args]
    return subprocess.run(command, env=env, capture_output=True, check=True, timeout=GIT_TIMEOUT_S).stdout


def diff(repo: Path, shas: ShaPair, *options: str, paths: Iterable[str] = ()) -> bytes:
    # --text: um .gitattributes da branch não consegue marcar o código como binário e sumir do diff.
    plain = ("--no-ext-diff", "--no-textconv", "--no-color", "--no-renames", "--text")
    literal = [f":(literal){path}" for path in paths]
    return git(repo, "diff", *plain, *options, f"{shas.base}...{shas.head}", "--", *literal)


def read_file(repo: Path, sha: str, path: str) -> bytes | None:
    """None: o arquivo não existe nesse SHA, ou é um submódulo."""
    entry = git(repo, "ls-tree", "-z", sha, "--", f":(literal){path}").decode("utf-8", errors="replace")
    kind, _, rest = entry.partition(" ")[2].partition(" ")
    return git(repo, "cat-file", "blob", rest.partition("\t")[0]) if kind == "blob" else None


def _changed_lines(repo: Path, shas: ShaPair, path: str) -> set[int]:
    lines: set[int] = set()
    for match in _HUNK.finditer(diff(repo, shas, "--unified=0", paths=[path])):
        start = int(match.group(1))
        lines.update(range(start, start + int(match.group(2) or 1)))
    return lines


def worktree_problem(repo: Path, sha: str) -> str | None:
    """O agente tem terminal. O teste só vale se o código testado é exatamente o do SHA."""
    if git(repo, "rev-parse", "HEAD").decode().strip() != sha:
        return "a pasta testada não está no SHA verificado"
    status = git(repo, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all").decode(errors="replace")
    for entry in filter(None, status.split("\0")):
        path = entry[3:]
        leftover = entry.startswith("??") and _is_tool_artifact(path)  # arquivo rastreado que mudou sempre invalida
        if path.split("/")[0] != ".factory-out" and not leftover:
            return "o agente mudou arquivos do projeto durante o teste"
    return None


# Cópia da regra de factory/verify/worktree.py, que este módulo não pode importar. Mude as duas juntas.
_ARTIFACT_FILES: Final = frozenset({".coverage", "coverage.json"})


def _is_tool_artifact(path: str) -> bool:
    parts = path.split("/")
    in_dir = any(p == "__pycache__" or p.endswith(".egg-info") for p in parts[:-1])
    return in_dir or parts[-1] in _ARTIFACT_FILES or parts[-1].endswith(".egg-info")


# --------------------------------------------------------------------------- Bandit


def _bandit(
    repo: Path, shas: ShaPair, sources: dict[str, bytes], bandit: Sequence[str]
) -> tuple[list[Finding], list[str]]:
    python = [path for path, content in sources.items() if _is_python(path, content)]
    notes = []
    others = [path for path in sources if path not in python]
    if others:
        shown = ", ".join(others[:5]) + (f" e mais {len(others) - 5}" if len(others) > 5 else "")
        notes.append(f"O Bandit só lê Python. Ele não analisou: {shown}.")
    if not python:
        return [], notes
    findings = []
    minor = untouched = 0
    changed = {path: _changed_lines(repo, shas, path) for path in python}
    for index, issue in _run_bandit([sources[path] for path in python], bandit):
        path = python[index]
        lines = {int(issue["line_number"]), *map(int, issue["line_range"])}
        severity, confidence = str(issue["issue_severity"]), str(issue["issue_confidence"])
        if not lines & changed[path]:
            untouched += 1
        elif severity == "LOW":
            minor += 1
        else:
            grave = is_grave(severity, confidence, on_changed_line=True)
            findings.append(_bandit_finding(issue, path, lines, sources[path], grave))
    marked = [path for path in python if _has_mark(sources[path], changed[path])]
    if marked:
        notes.append(f"A branch pede para o scanner ignorar linhas em {', '.join(marked[:5])}. A factory não obedece.")
    if minor:
        notes.append(f"Fora da lista: {count_of(minor, 'aviso', 'avisos')} de gravidade baixa do Bandit.")
    if untouched:
        notes.append(
            f"Fora da lista: {count_of(untouched, 'aviso', 'avisos')} do Bandit em linhas que esta branch não mudou."
        )
    return findings, notes


def _is_python(path: str, content: bytes) -> bool:
    return path.endswith((".py", ".pyw")) or (content.startswith(b"#!") and b"python" in content.split(b"\n", 1)[0])


def _has_mark(content: bytes, lines: set[int]) -> bool:
    text = content.decode("utf-8", errors="replace").split("\n")
    return any(_IGNORE_MARK.search(text[n - 1]) for n in lines if n <= len(text))


def _run_bandit(contents: Sequence[bytes], bandit: Sequence[str]) -> list[tuple[int, dict[str, Any]]]:
    with tempfile.TemporaryDirectory(prefix="factory-bandit-") as temporary:
        root = Path(temporary).resolve()
        # Nomes trocados e pasta vazia: um json.py da branch não pode ser importado no lugar do verdadeiro.
        empty, files = root / "run", root / "files"
        empty.mkdir()
        files.mkdir()
        for index, content in enumerate(contents):
            (files / f"f{index}.py").write_bytes(content)
        options = ["--ignore-nosec", "--quiet", "--format", "json", "--exclude", str(empty), "--recursive", str(files)]
        env = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(empty),
            "PYTHONSAFEPATH": "1",
            "LC_ALL": "C.UTF-8",
        }
        done = subprocess.run(
            [*bandit, *options], cwd=empty, env=env, capture_output=True, check=False, timeout=BANDIT_TIMEOUT_S
        )
        if done.returncode not in (0, 1):  # 1 quer dizer que há achados
            raise ScanError(f"o programa saiu com erro {done.returncode}")
        report = json.loads(done.stdout)
        if report["errors"]:
            raise ScanError(f"{count_of(len(report['errors']), 'arquivo', 'arquivos')} sem leitura possível")
        analysed = {Path(name).name for name in report["metrics"]}
        if not {f"f{index}.py" for index in range(len(contents))} <= analysed:
            raise ScanError("nem todos os arquivos foram analisados")
        return [(int(Path(issue["filename"]).stem[1:]), issue) for issue in report["results"]]


def _bandit_finding(issue: dict[str, Any], path: str, lines: set[int], content: bytes, grave: bool) -> Finding:
    code = str(issue["test_id"])
    text = "Há uma senha escrita no código." if code in _HARDCODED_PASSWORD else str(issue["issue_text"])
    body = f"{text} Gravidade {issue['issue_severity']}, confiança {issue['issue_confidence']}, segundo o Bandit."
    if _has_mark(content, lines):
        body += " O código pede para o scanner ignorar esta linha. A factory não obedece a esse pedido."
    severity = Severity.BLOCKING if grave else Severity.NON_BLOCKING
    return finding(severity, None, path, int(issue["line_number"]), f"{code}: {issue['test_name']}", body)


# --------------------------------------------------------------------------- arquivo na pasta de entrada


def save(result: ScanResult, shas: ShaPair, path: Path) -> None:
    write_atomic(path, json.dumps({"shas": asdict(shas), **asdict(result)}, ensure_ascii=False, indent=1))


def load(path: Path, shas: ShaPair) -> ScanResult | None:
    """None: ainda não rodou para este par de SHAs."""
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["shas"] != asdict(shas):
        return None
    findings = tuple(Finding(**{**item, "severity": Severity(item["severity"])}) for item in data["findings"])
    return ScanResult(findings, tuple(data["failures"]), tuple(data["notes"]))


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(path)
