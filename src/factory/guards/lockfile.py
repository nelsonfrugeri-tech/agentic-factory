"""Lê um uv.lock e diz, para cada pacote, de onde ele vem e quem precisa dele."""

from __future__ import annotations

import tomllib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from factory.contracts import InvalidContractError

OFFICIAL_SOURCE: Final = (("registry", "https://pypi.org/simple"),)
PROJECT_SOURCES: Final = ((("editable", "."),), (("virtual", "."),))


@dataclass(frozen=True, slots=True)
class LockedFile:
    url: str
    sha256: str  # "" quando o lock não traz o hash


@dataclass(frozen=True, slots=True)
class LockedPackage:
    """Dois pacotes são iguais quando origem, arquivos e papel são iguais. Quem eles usam não entra na conta."""

    name: str
    version: str
    source: tuple[tuple[str, str], ...]
    wheels: tuple[LockedFile, ...]
    sdist: LockedFile | None
    direct: bool
    needs: tuple[tuple[str, str | None], ...] = field(compare=False)

    @property
    def label(self) -> str:
        return f"{self.name} {self.version}"

    @property
    def files(self) -> tuple[LockedFile, ...]:
        return (*self.wheels, *((self.sdist,) if self.sdist else ()))


@dataclass(frozen=True, slots=True)
class Lock:
    packages: tuple[LockedPackage, ...]  # sem o próprio projeto

    def needed_by(self, root: LockedPackage) -> set[LockedPackage]:
        """Tudo o que entra por causa deste pacote."""
        found: set[LockedPackage] = set()
        pending = [root]
        while pending:
            for name, version in pending.pop().needs:
                for package in self.packages:
                    if package.name == name and version in (None, package.version) and package not in found:
                        found.add(package)
                        pending.append(package)
        return found


def parse_lock(content: bytes) -> Lock:
    try:
        data = tomllib.loads(content.decode("utf-8"))
        if data["version"] != 1:
            raise InvalidContractError("uv.lock: versão de formato desconhecida")
        entries: list[dict[str, Any]] = data["package"]
        projects = [entry for entry in entries if _source(entry) in PROJECT_SOURCES]
        if len(projects) != 1:
            raise InvalidContractError("uv.lock: precisa ter exatamente um projeto, na raiz")
        direct = set(_needs(projects[0]))
        return Lock(tuple(_package(entry, direct) for entry in entries if entry is not projects[0]))
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise InvalidContractError(f"uv.lock ilegível ({type(error).__name__})") from error


def _package(entry: Mapping[str, Any], direct: set[tuple[str, str | None]]) -> LockedPackage:
    name, version = str(entry["name"]), str(entry.get("version", ""))
    return LockedPackage(
        name=name,
        version=version,
        source=_source(entry),
        wheels=tuple(_file(item) for item in entry.get("wheels", [])),
        sdist=_file(entry["sdist"]) if "sdist" in entry else None,
        direct=bool(direct & {(name, None), (name, version)}),
        needs=tuple(_needs(entry)),
    )


def _source(entry: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    return tuple(sorted((str(key), str(value)) for key, value in entry["source"].items()))


def _file(item: Mapping[str, Any]) -> LockedFile:
    algorithm, _, digest = str(item.get("hash", "")).partition(":")
    return LockedFile(str(item.get("url", "")), digest if algorithm == "sha256" else "")


def _needs(entry: Mapping[str, Any]) -> Iterator[tuple[str, str | None]]:
    groups = [entry.get("dependencies", [])]
    groups += [*entry.get("optional-dependencies", {}).values(), *entry.get("dev-dependencies", {}).values()]
    for group in groups:
        for item in group:
            yield str(item["name"]), item.get("version")
