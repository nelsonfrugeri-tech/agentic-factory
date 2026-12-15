"""Confere toda dependência nova de um uv.lock, direta ou indireta, sem instalar nada."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from itertools import batched
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote

from factory.contracts import Clock, DependencyReport, DependencyStatus, InvalidContractError
from factory.guards.fetch import JsonFetcher, NotFound, Unverifiable
from factory.guards.lockfile import OFFICIAL_SOURCE, Lock, LockedPackage, parse_lock
from factory.guards.policy import load_policy

OFFICIAL_FILES: Final = "https://files.pythonhosted.org/"
WARNING: Final = "aviso: "
BUDGET_S: Final = 110  # o contrato dá 120 s
WORKERS: Final = 8
OSV_BATCH: Final = 500
GITHUB_BATCH: Final = 50  # mantém o endereço curto
GITHUB_PAGE: Final = 100
_SAFE_NAME: Final = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?")
_SAFE_VERSION: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9.!+_-]*")

type Flaws = Mapping[LockedPackage, Sequence[str]]


class LockfileGuard:
    """Só o que é novo ou mudou em relação à base é cobrado.

    Motivo que começa com "aviso: " é informação e não reprova.
    """

    def __init__(
        self,
        policy_file: Path,
        clock: Clock,
        *,
        pypi_url: str = "https://pypi.org",
        osv_url: str = "https://api.osv.dev",
        github_url: str = "https://api.github.com",
    ) -> None:
        self._policy = load_policy(policy_file)
        self._clock = clock
        self._pypi_url = pypi_url
        self._osv_url = osv_url
        self._github_url = github_url

    def check(self, lockfile: Path, base_lockfile: Path | None) -> DependencyReport:
        content = b""
        try:
            content = lockfile.read_bytes()
            lock = parse_lock(content)
            problems = self._problems(lock, _base_packages(base_lockfile))
        except OSError:
            status, problems = DependencyStatus.VIOLATION, {lockfile.name: ["arquivo não encontrado ou sem leitura"]}
        except InvalidContractError as error:  # repetir não ajuda: quem decide é a pessoa
            status, problems = DependencyStatus.VIOLATION, {lockfile.name: [str(error)]}
        except Unverifiable as error:
            status, problems = DependencyStatus.UNVERIFIABLE, {lockfile.name: [f"não foi possível verificar: {error}"]}
        else:
            blocked = any(_blocked(reasons) for reasons in problems.values())
            status = DependencyStatus.VIOLATION if blocked else DependencyStatus.APPROVED
        return DependencyReport(
            status=status,
            problems={label: tuple(reasons) for label, reasons in problems.items()},
            subject_sha256=hashlib.sha256(content).hexdigest(),
        )

    def _problems(self, lock: Lock, base: Sequence[LockedPackage]) -> dict[str, list[str]]:
        known = set(base)
        changed = [package for package in lock.packages if package not in known]
        reasons: dict[LockedPackage, list[str]] = {package: _offline_reasons(package) for package in changed}
        remote = [package for package in changed if not reasons[package]]
        if remote:
            fetch = JsonFetcher(self._clock, BUDGET_S)
            flaws = self._known_flaws(fetch, remote)
            with ThreadPoolExecutor(WORKERS) as pool:
                facts = dict(zip(remote, pool.map(lambda item: self._pypi_facts(fetch, item), remote), strict=True))
            for package, found in facts.items():
                reasons[package] += [*flaws[package], *found.reasons]
            self._judge_recent(fetch, base, reasons, facts)
            self._judge_young(lock, reasons, facts)
        return {package.label: found for package, found in reasons.items() if found}

    # ----------------------------------------------------------------------- idade

    def _judge_recent(
        self,
        fetch: JsonFetcher,
        base: Sequence[LockedPackage],
        reasons: dict[LockedPackage, list[str]],
        facts: Mapping[LockedPackage, _Facts],
    ) -> None:
        for package, found in facts.items():
            age = found.release_age_days
            if age is None or age >= self._policy.min_release_age_days:
                continue
            previous = [old for old in base if old.name == package.name and not _offline_reasons(old)]
            fixed = [flaw for flaws in self._known_flaws(fetch, previous).values() for flaw in flaws]
            if fixed and not reasons[package]:
                reasons[package].append(f"{WARNING}versão com {age} dias, aceita porque corrige {fixed[0]}")
            else:
                minimum = self._policy.min_release_age_days
                reasons[package].append(f"versão publicada há {age} dias; o mínimo é {minimum}")

    def _judge_young(
        self, lock: Lock, reasons: dict[LockedPackage, list[str]], facts: Mapping[LockedPackage, _Facts]
    ) -> None:
        minimum = self._policy.min_project_age_days
        young = {
            package: found.project_age_days
            for package, found in facts.items()
            if found.project_age_days is not None and found.project_age_days < minimum
        }
        for package, age in young.items():
            if package.direct:
                reasons[package].append(f"projeto com {age} dias; o mínimo é {minimum}")
        approved = [item for item in lock.packages if item.direct and not _blocked(reasons.get(item, []))]
        needed = {item: lock.needed_by(item) for item in approved} if young else {}
        for package, age in young.items():
            if package.direct:
                continue
            parents = [item.name for item, inside in needed.items() if package in inside]
            if parents:
                reasons[package].append(f"{WARNING}projeto com {age} dias, aceito porque {parents[0]} precisa dele")
            else:
                reasons[package].append(f"projeto com {age} dias, sem dependência direta aprovada que precise dele")

    # ----------------------------------------------------------------------- PyPI

    def _pypi_facts(self, fetch: JsonFetcher, package: LockedPackage) -> _Facts:
        name, version = quote(package.name), quote(package.version)
        try:
            release = fetch.get(f"{self._pypi_url}/pypi/{name}/{version}/json")
            project = fetch.get(f"{self._pypi_url}/simple/{name}/", "application/vnd.pypi.simple.v1+json")
        except NotFound:
            return _Facts(["não existe no PyPI"], None, None)
        try:
            return self._read_facts(package, release, project)
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise Unverifiable(f"resposta inesperada do PyPI sobre {package.label}") from error

    def _read_facts(self, package: LockedPackage, release: Any, project: Any) -> _Facts:
        info, files = release["info"], release["urls"]
        classifiers: list[str] = info["classifiers"]
        uploads = [datetime.fromisoformat(item["upload_time_iso_8601"]) for item in files]
        history = [datetime.fromisoformat(item["upload-time"]) for item in project["files"]]
        status = str(project.get("project-status", {}).get("status", "active"))
        official = {item["digests"]["sha256"] for item in files}
        found = {
            "yanked": "versão retirada pelo autor (yanked)"
            if info["yanked"] or any(item["yanked"] for item in files)
            else None,
            "archived": "projeto arquivado" if status == "archived" else None,
            "deprecated": "projeto abandonado pelo autor"
            if status == "deprecated" or "Development Status :: 7 - Inactive" in classifiers
            else None,
            "no_license": None if _has_license(info, classifiers) else "sem licença informada",
        }
        reasons = [text for rule, text in found.items() if text and rule in self._policy.rejected]
        if status == "quarantined":
            reasons.append("projeto em quarentena no PyPI")
        if any(item.sha256 not in official for item in package.files):
            reasons.append("hash diferente do publicado no PyPI")
        now = self._clock.now()
        return _Facts(reasons, (now - max(uploads)).days, (now - min(history)).days)

    # ----------------------------------------------------------------------- falhas conhecidas

    def _known_flaws(self, fetch: JsonFetcher, packages: Sequence[LockedPackage]) -> Flaws:
        found: dict[LockedPackage, list[str]] = defaultdict(list)
        try:
            for package, ids in (*self._ask_osv(fetch, packages), *self._ask_github(fetch, packages)):
                more = f" e mais {len(ids) - 1}" if len(ids) > 1 else ""
                found[package].append(f"falha conhecida: {ids[0]}{more}")
        except NotFound as error:
            raise Unverifiable(f"{error} não existe") from error
        except (KeyError, TypeError, AttributeError) as error:
            raise Unverifiable("resposta inesperada da base de falhas") from error
        return found

    def _ask_osv(
        self, fetch: JsonFetcher, packages: Sequence[LockedPackage]
    ) -> Iterator[tuple[LockedPackage, list[str]]]:
        for batch in batched(packages, OSV_BATCH, strict=False):
            queries = [{"package": {"name": p.name, "ecosystem": "PyPI"}, "version": p.version} for p in batch]
            results = fetch.post(f"{self._osv_url}/v1/querybatch", {"queries": queries})["results"]
            if len(results) != len(batch):
                raise Unverifiable("resposta incompleta do OSV")
            for package, result in zip(batch, results, strict=True):
                if ids := [str(flaw["id"]) for flaw in result.get("vulns", [])]:
                    yield package, ids

    def _ask_github(
        self, fetch: JsonFetcher, packages: Sequence[LockedPackage]
    ) -> Iterator[tuple[LockedPackage, list[str]]]:
        """Sem login são 60 consultas por hora. Por isso pergunta em lote e só detalha quando há aviso."""
        for batch in batched(packages, GITHUB_BATCH, strict=False):
            for kind in ("reviewed", "malware"):
                advisories = self._advisories(fetch, kind, batch)
                if not advisories:
                    continue
                named = {_normal(flaw["package"]["name"]) for item in advisories for flaw in item["vulnerabilities"]}
                suspects = [package for package in batch if package.name in named]
                if len(advisories) >= GITHUB_PAGE or not suspects:
                    suspects = list(batch)
                for package in suspects:
                    own = advisories if len(batch) == 1 else self._advisories(fetch, kind, [package])
                    if own:
                        yield package, [str(item["ghsa_id"]) for item in own]

    def _advisories(self, fetch: JsonFetcher, kind: str, packages: Sequence[LockedPackage]) -> list[Any]:
        affects = ",".join(quote(f"{package.name}@{package.version}") for package in packages)
        answer = fetch.get(
            f"{self._github_url}/advisories?ecosystem=pip&type={kind}&per_page={GITHUB_PAGE}&affects={affects}",
            "application/vnd.github+json",
        )
        if not isinstance(answer, list):
            raise Unverifiable("resposta inesperada dos avisos do GitHub")
        return answer


class _Facts:
    def __init__(self, reasons: list[str], release_age_days: int | None, project_age_days: int | None) -> None:
        self.reasons = reasons
        self.release_age_days = release_age_days
        self.project_age_days = project_age_days


def _base_packages(path: Path | None) -> Sequence[LockedPackage]:
    """Base ausente ou ilegível: tudo conta como novo."""
    if path is None:
        return ()
    try:
        return parse_lock(path.read_bytes()).packages
    except OSError, InvalidContractError:
        return ()


def _offline_reasons(package: LockedPackage) -> list[str]:
    if package.source != OFFICIAL_SOURCE:
        return ["fonte não oficial: só https://pypi.org/simple é aceita"]
    if not _SAFE_NAME.fullmatch(package.name) or not _SAFE_VERSION.fullmatch(package.version):
        return ["nome ou versão em formato inválido"]
    reasons = []
    if not package.wheels:
        reasons.append("sem pacote pronto (wheel): instalar executaria código do pacote")
    if any(not item.url.startswith(OFFICIAL_FILES) for item in package.files):
        reasons.append("arquivo fora de files.pythonhosted.org")
    if any(not item.sha256 for item in package.files):
        reasons.append("arquivo sem hash")
    return reasons


def _blocked(reasons: Sequence[str]) -> bool:
    return any(not reason.startswith(WARNING) for reason in reasons)


def _has_license(info: Mapping[str, Any], classifiers: Sequence[str]) -> bool:
    declared = str(info.get("license_expression") or info.get("license") or "").strip().lower()
    return declared not in ("", "unknown", "none") or any(item.startswith("License ::") for item in classifiers)


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()
