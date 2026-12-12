"""O GitHub visto pelo `gh` da pessoa. O conteúdo do PR entra só como dado, conferido antes de ir ao disco."""

from __future__ import annotations

import io
import json
import re
import shutil
import tempfile
import unicodedata
import zipfile
import zlib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote

from factory.contracts import (
    REQUIRED_CHECK,
    CiResult,
    CiState,
    CoverageReport,
    ExternalCheck,
    InvalidContractError,
    MergeOutcome,
    PermanentError,
    PullRequest,
    Redactor,
    ShaPair,
    StaleShaError,
    TransientError,
    UnknownOutcomeError,
)
from factory.github.api import GhApi, NotFoundError, RefusedError
from factory.github.mirror import Mirror

ACTIONS_APP: Final = "github-actions"
COVERAGE_ARTIFACT: Final = "coverage-json"
COVERAGE_FILE: Final = "coverage.json"
MAX_ZIP_BYTES: Final = 20_000_000
MAX_COVERAGE_BYTES: Final = 50_000_000
MAX_LOG_BYTES: Final = 200_000
MAX_FILES: Final = 300
MAX_FILE_BYTES: Final = 2_000_000
MAX_TOTAL_BYTES: Final = 20_000_000
MAX_LINK_CHARS: Final = 300
MAX_BODY_CHARS: Final = 60_000  # o GitHub aceita 65.536

_PROJECT: Final = re.compile(r"(?!\.)[A-Za-z0-9_.-]+/(?!\.)[A-Za-z0-9_.-]+")
_SHA: Final = re.compile(r"[0-9a-f]{40}")
_BRANCH: Final = re.compile(r"(?![-/.])(?!.*(?:\.\.|//|@\{|\.lock(?:/|$)))[A-Za-z0-9_./-]+(?<![/.])")
_GOOD: Final = frozenset({"success", "neutral", "skipped"})
# Sem usuário antes do host, espaço, aspas nem colchetes: o link aparece no form da pessoa.
_LINK: Final = re.compile(r"https://[A-Za-z0-9.-]+(?::\d{1,5})?(?:/[A-Za-z0-9._~:/?#@!$&*+,;=%-]*)?")
_HUNK: Final = re.compile(rb"^@@ -\S+ \+(\d+)(?:,(\d+))? @@")


class GhCli:
    def __init__(self, home: Path, redactor: Redactor, gh: str = "gh", git: str = "git") -> None:
        self._home = home
        self._redactor = redactor
        self._gh = gh
        self._git = git
        self._api = GhApi(gh, redactor)

    # ------------------------------------------------------------------- conta e branches

    def auth_problems(self) -> Sequence[str]:
        done = self._api.call(["auth", "status", "--active", "--hostname", "github.com"], 30)
        return () if done.ok else ("o gh não está conectado ao github.com",)

    def branch_head(self, project_id: str, branch: str) -> str | None:
        try:
            found = self._api.get(f"repos/{_project(project_id)}/git/ref/heads/{_branch(branch)}")
        except NotFoundError:
            return None
        return _sha(found["object"]["sha"])

    def push(self, project_id: str, source: Path, sha: str, branch: str) -> None:
        self._mirror(project_id).push(source, _sha(sha), _branch(branch))

    # ------------------------------------------------------------------- pull request

    def find_pr(self, project_id: str, branch: str) -> PullRequest | None:
        owner = _project(project_id).split("/")[0]
        query = f"head={quote(owner)}:{quote(_branch(branch), safe='')}&state=all&per_page=100"
        found = [pr for pr in self._api.pages(f"repos/{project_id}/pulls?{query}") if pr["head"]["ref"] == branch]
        if not found:
            return None
        return self._pull_request(project_id, max(found, key=lambda pr: (pr["state"] == "open", pr["number"])))

    def get_pr(self, project_id: str, pr: int) -> PullRequest:
        return self._pull_request(project_id, self._raw_pr(project_id, pr))

    def open_pr(self, project_id: str, branch: str, base: str, title: str, body: str) -> PullRequest:
        refs = {"head": _branch(branch), "base": _branch(base)}
        payload = {**refs, "title": self._title(title), "body": self._body(body)}
        raw = self._api.write("POST", f"repos/{_project(project_id)}/pulls", payload)
        try:
            return self._pull_request(project_id, raw)
        except TransientError as error:  # o PR já existe: dizer "nada mudou" faria abrir outro
            raise UnknownOutcomeError("o PR foi aberto, mas a leitura dele falhou") from error

    def set_pr_body(self, project_id: str, pr: int, body: str) -> None:
        text = self._body(body)
        if (self._raw_pr(project_id, pr).get("body") or "") != text:
            self._api.write("PATCH", f"repos/{project_id}/pulls/{pr}", {"body": text})

    def find_comment(self, project_id: str, pr: int, marker: str) -> str | None:
        login = self._api.get("user")["login"]
        for comment in self._api.pages(f"repos/{_project(project_id)}/issues/{int(pr)}/comments?per_page=100"):
            if comment["body"].startswith(marker) and comment["user"]["login"] == login:
                return str(comment["id"])
        return None

    def add_comment(self, project_id: str, pr: int, body: str) -> str:
        endpoint = f"repos/{_project(project_id)}/issues/{int(pr)}/comments"
        return str(self._api.write("POST", endpoint, {"body": self._body(body)})["id"])

    def merge(self, project_id: str, pr: int, shas: ShaPair) -> MergeOutcome:
        current = self.get_pr(project_id, pr)
        if current.merged:
            if current.shas.head != shas.head:
                raise StaleShaError("o PR já foi mesclado com outro commit")
            return MergeOutcome.ALREADY_MERGED
        if current.shas != shas:
            return MergeOutcome.HEAD_MOVED
        if not current.open:
            return MergeOutcome.NOT_ALLOWED
        # squash: um commit só, que o PR de reversão consegue desfazer
        payload = {"sha": _sha(shas.head), "merge_method": "squash"}
        try:
            self._api.write("PUT", f"repos/{project_id}/pulls/{pr}/merge", payload)
        except RefusedError as error:
            return MergeOutcome.HEAD_MOVED if error.status == 409 else MergeOutcome.NOT_ALLOWED
        return MergeOutcome.MERGED

    def snapshot_pr(self, project_id: str, pr: int, sha: str, out_dir: Path) -> Sequence[str]:
        """`pr.diff`, `pr.md` e `files/<caminho>`. Link e submódulo viram pasta vazia: nunca são seguidos."""
        before = self._raw_pr(project_id, pr)
        shas = self._pull_request(project_id, before).shas
        self._expect_open(before, sha)
        mirror = self._mirror(project_id)
        mirror.fetch()
        if not mirror.has(sha) or not mirror.has(shas.base):
            raise StaleShaError("o commit do PR não está mais no GitHub")
        entries = _raw_entries(mirror.diff(shas, "--raw", "-z", "--no-abbrev"))
        _check_paths([path for path, _, _ in entries])
        diff = mirror.diff(shas)
        if len(diff) > MAX_TOTAL_BYTES:
            raise PermanentError("o diff do PR é grande demais")
        out_dir.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(dir=out_dir.parent, prefix=".snapshot-") as name:
            draft = Path(name) / "pr"
            (draft / "files").mkdir(parents=True)
            (draft / "pr.diff").write_bytes(diff)
            (draft / "pr.md").write_text(f"# {before.get('title') or ''}\n\n{before.get('body') or ''}\n", "utf-8")
            total = len(diff)
            for path, mode, blob in entries:
                total += _write_entry(mirror, draft / "files" / path, mode, blob)
                if total > MAX_TOTAL_BYTES:
                    raise PermanentError("o PR é grande demais")
            self._expect_open(self._raw_pr(project_id, pr), sha)  # o PR pode ter mudado enquanto a cópia era feita
            if out_dir.exists():
                shutil.rmtree(out_dir)
            draft.rename(out_dir)
        return tuple(path for path, _, _ in entries)

    def _expect_open(self, raw: Mapping[str, Any], sha: str) -> None:
        if raw["head"]["sha"] != sha or raw["state"] != "open":
            raise StaleShaError("o PR mudou")

    # ------------------------------------------------------------------- CI

    def ci(self, project_id: str, sha: str, out_dir: Path) -> CiResult:
        commit = f"repos/{_project(project_id)}/commits/{_sha(sha)}"
        runs = self._api.pages(f"{commit}/check-runs?per_page=100", "check_runs")
        statuses = self._api.pages(f"{commit}/status?per_page=100", "statuses")
        ours = [r for r in runs if _app(r) == ACTIONS_APP]
        if any(r["status"] != "completed" for r in runs) or any(s["state"] == "pending" for s in statuses):
            return CiResult(sha, CiState.PENDING, (), (), ())
        outside = [
            ExternalCheck(str(r["name"]), _link(r.get("html_url")))
            for r in runs
            if _app(r) != ACTIONS_APP and r["conclusion"] not in _GOOD
        ]
        outside += [
            ExternalCheck(str(s["context"]), _link(s.get("target_url")))
            for s in statuses
            if s["state"] in ("failure", "error")
        ]
        if failed := [r for r in ours if r["conclusion"] not in _GOOD]:
            names = tuple(str(r["name"]) for r in failed)
            return CiResult(sha, CiState.FAILED, names, self._logs(project_id, failed, out_dir), tuple(outside))
        # Outro app pode usar o mesmo nome, e um check pulado não prova nada.
        if not any(r["name"] == REQUIRED_CHECK and r["conclusion"] == "success" for r in ours):
            return CiResult(sha, CiState.MISSING, (), (), ())
        return CiResult(sha, CiState.FAILED if outside else CiState.PASSED, (), (), tuple(outside))

    def _logs(self, project_id: str, runs: Sequence[Mapping[str, Any]], out_dir: Path) -> tuple[Path, ...]:
        out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        paths = []
        for number, check in enumerate(runs[:10], 1):
            try:
                raw = self._api.read([f"repos/{project_id}/actions/jobs/{int(check['id'])}/logs"])
            except NotFoundError, TransientError:
                continue
            path = out_dir / f"ci-{number}.log"
            text = raw[-MAX_LOG_BYTES:].decode("utf-8", "replace")
            path.write_text(self._redactor.redact(text), encoding="utf-8")
            paths.append(path)
        return tuple(paths)

    def coverage(self, project_id: str, shas: ShaPair, out_dir: Path) -> CoverageReport:
        missing = CoverageReport(shas.head, False, {})
        query = f"name={COVERAGE_ARTIFACT}&per_page=100"
        artifacts = self._api.get(f"repos/{_project(project_id)}/actions/artifacts?{query}")["artifacts"]
        mine = [
            a
            for a in artifacts
            if a["name"] == COVERAGE_ARTIFACT
            and not a["expired"]
            and (a.get("workflow_run") or {}).get("head_sha") == shas.head
            and a["size_in_bytes"] <= MAX_ZIP_BYTES
        ]
        if not mine:
            return missing
        newest = max(mine, key=lambda a: int(a["id"]))
        raw = self._api.read([f"repos/{project_id}/actions/artifacts/{int(newest['id'])}/zip"])
        try:
            content = _only_member(raw, COVERAGE_FILE)
            uncovered = _missing_lines(json.loads(content))
        except InvalidContractError, ValueError, zipfile.BadZipFile, zlib.error, RecursionError:
            return missing
        out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        (out_dir / COVERAGE_FILE).write_bytes(content)
        mirror = self._mirror(project_id)
        mirror.fetch()
        added = _added_lines(mirror.diff(shas, "--unified=0", "--src-prefix=a/", "--dst-prefix=b/"))
        new = {path: tuple(sorted(added[path] & lines)) for path, lines in uncovered.items() if path in added}
        return CoverageReport(shas.head, True, {path: lines for path, lines in sorted(new.items()) if lines})

    # ------------------------------------------------------------------- configuração

    def configure_repository(self, project_id: str, base_branch: str, required_check: str) -> Sequence[str]:
        """Só acrescenta exigências. Uma proteção que a pessoa já tem nunca é trocada por outra mais fraca."""
        repo = f"repos/{_project(project_id)}"
        pending = []
        try:
            if not self._api.get(repo).get("allow_squash_merge", True):
                self._api.write("PATCH", repo, {"allow_squash_merge": True})
        except PermanentError as error:
            pending.append(f"Permitir squash merge no repositório: {error}")
        try:
            self._protect(f"{repo}/branches/{quote(_branch(base_branch), safe='')}/protection", required_check)
        except PermanentError as error:
            pending.append(f"Proteger a branch {base_branch} e exigir o check {required_check}: {error}")
        return pending

    def _protect(self, endpoint: str, required_check: str) -> None:
        try:
            current = self._api.get(endpoint)
        except NotFoundError:
            rule = {
                "required_status_checks": {"strict": True, "contexts": [required_check]},
                "enforce_admins": True,
                "required_pull_request_reviews": {"required_approving_review_count": 0},
                "restrictions": None,
            }
            self._api.write("PUT", endpoint, rule)
            return
        checks = current.get("required_status_checks")
        if checks is None:
            raise PermanentError("a branch já tem proteção, mas sem checks exigidos; acrescente o check no GitHub")
        contexts = list(checks.get("contexts") or [])
        if not checks.get("strict") or required_check not in contexts:
            payload = {"strict": True, "contexts": list(dict.fromkeys([*contexts, required_check]))}
            self._api.write("PATCH", f"{endpoint}/required_status_checks", payload)

    # ------------------------------------------------------------------- interno

    def _mirror(self, project_id: str) -> Mirror:
        return Mirror(self._home, _project(project_id), self._gh, self._git)

    def _raw_pr(self, project_id: str, pr: int) -> dict[str, Any]:
        raw: dict[str, Any] = self._api.get(f"repos/{_project(project_id)}/pulls/{int(pr)}")
        return raw

    def _pull_request(self, project_id: str, raw: Mapping[str, Any]) -> PullRequest:
        base = raw["base"]["ref"]
        tip = self.branch_head(project_id, base)
        if tip is None:
            raise PermanentError(f"a branch base {base} não existe no GitHub")
        merged = raw.get("merged_at") is not None
        return PullRequest(
            number=int(raw["number"]),
            url=str(raw["html_url"]),
            open=raw["state"] == "open",
            merged=merged,
            merge_sha=_sha(raw["merge_commit_sha"]) if merged else None,
            shas=ShaPair(_sha(raw["head"]["sha"]), tip),
        )

    def _body(self, text: str) -> str:
        return self._redactor.redact(text)[:MAX_BODY_CHARS]

    def _title(self, text: str) -> str:
        return " ".join(self._redactor.redact(text).split())[:200]


# --------------------------------------------------------------------------- entrada conferida


def _project(project_id: str) -> str:
    if not _PROJECT.fullmatch(project_id):
        raise PermanentError("projeto deve ser OWNER/REPO")
    return project_id


def _branch(name: str) -> str:
    if not _BRANCH.fullmatch(name):
        raise PermanentError("nome de branch não aceito")
    return name


def _sha(value: str) -> str:
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        raise PermanentError("SHA deve ter 40 caracteres hexadecimais minúsculos")
    return value


def _app(check: Mapping[str, Any]) -> str | None:
    return (check.get("app") or {}).get("slug")


def _link(value: object) -> str | None:
    """Link de terceiro. O que não é https comum é descartado, e não consertado."""
    return value if isinstance(value, str) and len(value) <= MAX_LINK_CHARS and _LINK.fullmatch(value) else None


def _raw_entries(raw: bytes) -> list[tuple[str, str, str]]:
    """(caminho, modo novo, blob novo) de `git diff --raw -z`."""
    fields = raw.split(b"\0")
    entries = []
    for meta, name in zip(fields[0::2], fields[1::2], strict=False):
        _, mode, _, blob, _ = meta.decode("ascii").split(" ")
        try:
            entries.append((name.decode("utf-8"), mode, blob))
        except UnicodeDecodeError as error:
            raise PermanentError("o PR tem um nome de arquivo que não é UTF-8") from error
    return entries


def _check_paths(paths: Sequence[str]) -> None:
    if len(paths) > MAX_FILES:
        raise PermanentError(f"o PR altera {len(paths)} arquivos; o máximo é {MAX_FILES}")
    seen: dict[str, str] = {}
    for path in paths:
        parts = path.split("/")
        unsafe = "\\" in path or any(unicodedata.category(char) in ("Cc", "Cf", "Zl", "Zp") for char in path)
        if unsafe or path.startswith("/") or {"", ".", ".."} & set(parts) or len(path) > 400:
            raise PermanentError(f"o PR tem um caminho não aceito: {path[:60]!a}")
        # O disco do Mac não diferencia maiúsculas: um arquivo apagaria o outro sem aviso.
        # O mesmo vale para uma pasta e um arquivo com o mesmo nome.
        for depth in range(1, len(parts) + 1):
            prefix = "/".join(parts[:depth])
            folded = unicodedata.normalize("NFC", prefix).casefold()
            kind = prefix if depth < len(parts) else f"{prefix}\0"
            if seen.setdefault(folded, kind) != kind:
                raise PermanentError(f"dois caminhos do PR se confundem no Mac: {path[:60]!a}")


def _write_entry(mirror: Mirror, target: Path, mode: str, blob: str) -> int:
    if mode == "000000":  # apagado
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    if mode not in ("100644", "100755"):
        target.mkdir()
        return 0
    size = int(mirror.read("cat-file", "-s", blob))
    if size > MAX_FILE_BYTES:
        raise PermanentError(f"um arquivo do PR tem {size} bytes; o máximo é {MAX_FILE_BYTES}")
    target.write_bytes(mirror.read("cat-file", "blob", blob))
    return size


def _only_member(raw: bytes, name: str) -> bytes:
    """Lê um arquivo do zip na memória e com teto. Nada é extraído para o disco."""
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        found = [info for info in archive.infolist() if info.filename == name]
        if len(found) != 1 or found[0].flag_bits & 0x1:
            raise InvalidContractError("o artefato não tem o arquivo esperado")
        with archive.open(found[0]) as file:
            content = file.read(MAX_COVERAGE_BYTES + 1)
    if len(content) > MAX_COVERAGE_BYTES:
        raise InvalidContractError("o arquivo de cobertura é grande demais")
    return content


def _missing_lines(data: object) -> dict[str, set[int]]:
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict):
        raise InvalidContractError("cobertura fora do formato")
    found = {}
    for path, details in files.items():
        lines = details.get("missing_lines") if isinstance(details, dict) else None
        if not isinstance(lines, list) or not all(type(line) is int for line in lines):
            raise InvalidContractError("cobertura fora do formato")
        found[str(path)] = set(lines)
    return found


def _added_lines(diff: bytes) -> dict[str, set[int]]:
    added: dict[str, set[int]] = {}
    current: set[int] = set()
    remaining = 0  # linhas do trecho atual: o conteúdo delas pode imitar um cabeçalho
    for line in diff.split(b"\n"):
        if remaining and line[:1] in (b"+", b"-"):
            remaining -= 1
        elif line.startswith(b"+++ b/"):
            current = added.setdefault(line[6:].decode("utf-8", "replace").rstrip("\t"), set())
        elif match := _HUNK.match(line):
            start, count = int(match[1]), int(match[2] or 1)
            current.update(range(start, start + count))
            removed = re.match(rb"^@@ -\d+(?:,(\d+))? ", line)
            remaining = count + int((removed and removed[1]) or 1)
    return added
