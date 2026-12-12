"""Responde um pedido de acesso: proibido, já liberado, ou a pessoa decide. Nesta ordem."""

from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Callable, Sequence
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from factory.contracts import AccessKind, AccessStatus, ExtraAccess
from factory.guards.policy import AccessPolicy, load_policy


def access_rule(policy_file: Path) -> Callable[[AccessKind, str, Sequence[ExtraAccess]], AccessStatus]:
    policy = load_policy(policy_file)

    def decide(kind: AccessKind, target: str, extra: Sequence[ExtraAccess]) -> AccessStatus:
        target = target.strip()
        if not target or kind.value in policy.never_kinds or _forbidden(policy, kind, target):
            return AccessStatus.DENIED_BY_RULE
        if kind is AccessKind.REGISTRY and _registry_host(target) in policy.registries:
            return AccessStatus.GRANTED_BY_RULE
        if any(item.kind is kind and _covers(kind, item.target.strip(), target) for item in extra):
            return AccessStatus.GRANTED_BY_RULE
        return AccessStatus.PENDING_PERSON

    return decide


def _forbidden(policy: AccessPolicy, kind: AccessKind, target: str) -> bool:
    if kind is AccessKind.READ_PATH:
        return _is_personal_path(policy.never_paths, target)
    if kind is AccessKind.REGISTRY:
        return _is_local_host(target)
    if kind is AccessKind.OTHER:
        return bool(policy.never_words & set(re.findall(r"\w+", target.lower())))
    return False


def _covers(kind: AccessKind, granted: str, target: str) -> bool:
    if kind is AccessKind.REGISTRY:
        host = _registry_host(target)
        return host is not None and host == _registry_host(granted)
    if kind is AccessKind.READ_PATH:
        return _inside(_real(target), _real(granted))
    return granted == target


# --------------------------------------------------------------------------- caminhos


def _is_personal_path(never: Sequence[str], target: str) -> bool:
    if target.startswith("~") or "$" in target or ".." in PurePosixPath(target).parts:
        return True
    if not target.startswith("/"):
        return False
    roots = [form for root in never for form in _forms(os.path.expanduser(root))]
    # Uma pasta acima também é proibida: liberar "/" liberaria a pasta da pessoa.
    return any(_inside(path, root) or _inside(root, path) for path in _forms(target) for root in roots)


def _forms(path: str) -> set[str]:
    """O caminho escrito e o caminho real, para um link não esconder o destino."""
    return {os.path.normpath(path).casefold(), _real(path)}


def _real(path: str) -> str:
    return os.path.realpath(path).casefold()


def _inside(path: str, folder: str) -> bool:
    return PurePosixPath(path).is_relative_to(folder)


# --------------------------------------------------------------------------- endereços


def _registry_host(target: str) -> str | None:
    """Só um nome puro ou https na porta padrão. O resto não é reconhecido, e a pessoa decide."""
    try:
        url = urlsplit(target if "://" in target else f"https://{target}")
        if url.scheme != "https" or "@" in url.netloc or url.port not in (None, 443):
            return None
    except ValueError:
        return None
    return url.hostname


def _is_local_host(target: str) -> bool:
    try:
        host = urlsplit(target if "://" in target else f"https://{target}").hostname or ""
    except ValueError:
        return True
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        return "." not in host.rstrip(".") or host.rstrip(".").endswith((".local", ".localhost", ".internal"))
