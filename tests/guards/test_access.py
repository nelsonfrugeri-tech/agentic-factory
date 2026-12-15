from __future__ import annotations

import sys
from pathlib import Path

import pytest

from factory.assets import assets_dir
from factory.contracts import AccessKind, AccessStatus, ExtraAccess, InvalidContractError
from factory.guards import access_rule

POLICY = assets_dir() / "defaults" / "access.yml"
GRANTED, DENIED, PENDING = (
    AccessStatus.GRANTED_BY_RULE,
    AccessStatus.DENIED_BY_RULE,
    AccessStatus.PENDING_PERSON,
)


def decide(kind: AccessKind, target: str, *extra: ExtraAccess) -> AccessStatus:
    return access_rule(POLICY)(kind, target, extra)


def test_policy_version_3_has_no_local_ports() -> None:
    text = POLICY.read_text(encoding="utf-8")
    assert "version: 3" in text
    assert "local_ports" not in text and "reserved_range" not in text


@pytest.mark.parametrize("target", ["8080", "localhost:5432", "", "postgres"])
def test_local_service_is_always_denied_even_when_listed(target: str) -> None:
    extra = ExtraAccess(AccessKind.LOCAL_SERVICE, target, "plano")
    assert decide(AccessKind.LOCAL_SERVICE, target, extra) is DENIED


@pytest.mark.parametrize("target", ["pypi.org", "PyPI.org", "https://pypi.org/simple", "files.pythonhosted.org"])
def test_official_registry_is_granted(target: str) -> None:
    assert decide(AccessKind.REGISTRY, target) is GRANTED


@pytest.mark.parametrize(
    "target",
    [
        "registry.example.org",
        "pypi.org.example.org",
        "https://pypi.org@example.org/simple",
        "http://pypi.org",
        "pypi.org:8443",
    ],
)
def test_other_registry_waits_for_the_person(target: str) -> None:
    assert decide(AccessKind.REGISTRY, target) is PENDING


@pytest.mark.parametrize("target", ["localhost", "http://127.0.0.1:3141/simple", "https://10.0.0.2", "[::1]", "nexus"])
def test_local_registry_is_denied(target: str) -> None:
    assert decide(AccessKind.REGISTRY, target) is DENIED


def test_extra_access_approved_with_the_plan_is_granted() -> None:
    extra = ExtraAccess(AccessKind.REGISTRY, "registry.example.org", "biblioteca X")
    assert decide(AccessKind.REGISTRY, "https://registry.example.org/simple", extra) is GRANTED
    assert decide(AccessKind.DEPENDENCY, "registry.example.org", extra) is PENDING


@pytest.mark.parametrize(
    "target",
    [
        "~/.ssh/id_rsa",
        "~outra/x",
        "/Users/alguem/projeto",
        "/users/ALGUEM/projeto",
        "/",
        "/System/Volumes/Data/Users/alguem",
        "/opt/../Users/alguem",
        "../outro-projeto",
        "docs/../../outro",
        "/var/run/docker.sock",
        pytest.param(
            "/private/var/run/docker.sock",
            marks=pytest.mark.skipif(sys.platform != "darwin", reason="/var só é atalho de /private/var no macOS"),
        ),
        "$HOME/.ssh",
    ],
)
def test_personal_paths_are_denied_even_when_listed(target: str) -> None:
    extra = ExtraAccess(AccessKind.READ_PATH, target, "plano")
    assert decide(AccessKind.READ_PATH, target, extra) is DENIED


def test_path_outside_home_waits_for_the_person_and_the_plan_can_grant_it() -> None:
    extra = ExtraAccess(AccessKind.READ_PATH, "/opt/dados", "amostra")
    assert decide(AccessKind.READ_PATH, "/opt/dados/a.csv") is PENDING
    assert decide(AccessKind.READ_PATH, "/opt/dados/a.csv", extra) is GRANTED
    assert decide(AccessKind.READ_PATH, "/opt/dados-2", extra) is PENDING


def test_link_to_a_personal_path_is_denied(tmp_path: Path) -> None:
    link = tmp_path / "atalho"
    link.symlink_to(Path.home())
    assert decide(AccessKind.READ_PATH, str(link / "x")) is DENIED


@pytest.mark.parametrize("target", ["git push na main", "Docker", "senha do banco"])
def test_forbidden_subjects_are_denied(target: str) -> None:
    assert decide(AccessKind.OTHER, target) is DENIED


def test_everything_else_waits_for_the_person() -> None:
    assert decide(AccessKind.OTHER, "emergência: mais memória") is PENDING
    assert decide(AccessKind.DEPENDENCY, "httpx") is PENDING
    assert decide(AccessKind.OTHER, "  ") is DENIED


def test_unreadable_policy_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(InvalidContractError):
        access_rule(tmp_path / "nada.yml")
    broken = tmp_path / "access.yml"
    broken.write_text("version: 3\n", encoding="utf-8")
    with pytest.raises(InvalidContractError):
        access_rule(broken)
