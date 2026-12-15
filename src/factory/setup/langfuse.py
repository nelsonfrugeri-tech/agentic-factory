"""Histórico opcional: segredos locais do Langfuse. O Docker é só consultado: nada é ligado nem apagado aqui."""

from __future__ import annotations

import base64
import os
import re
import secrets
import shutil
import uuid
from collections.abc import Callable
from http.client import HTTPException
from pathlib import Path
from typing import Final
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import yaml

from factory.contracts import PermanentError
from factory.setup.commands import run
from factory.setup.files import private_dir, sha256, write
from factory.setup.state import State, load_state, record

ENV_NAME = "secrets/langfuse.env"
LANGFUSE_URL: Final = "http://127.0.0.1:3000"  # a porta que o compose.yaml abre, só neste Mac


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_: object) -> None:
        """As chaves não seguem para outro endereço."""


_OPENER: Final = build_opener(ProxyHandler({}), _NoRedirect())  # sem proxy, pelo mesmo motivo


def langfuse_env(home: Path) -> Path:
    return home / ENV_NAME


def start_command(home: Path, assets: Path) -> str:
    return f'docker compose --env-file "{langfuse_env(home)}" -f "{_compose(assets)}" up -d'


def start_argv(home: Path, assets: Path) -> tuple[str, ...]:
    """O mesmo comando, sem shell: a conversa o roda pelo terminal dela, e a pessoa vê a permissão."""
    return ("docker", "compose", "--env-file", str(langfuse_env(home)), "-f", str(_compose(assets)), "up", "-d")


def delete_command(assets: Path) -> str:
    """Apaga o histórico. É só mostrado: quem roda é a pessoa."""
    return f"docker compose -p {_project(assets)} down --volumes"


def ways_out(home: Path, assets: Path) -> str:
    """As duas saídas quando o histórico no Docker foi criado com outra senha."""
    return (
        f"Para manter o histórico antigo, ponha o arquivo de senhas antigo em {langfuse_env(home)}. "
        f"Para apagar o histórico antigo, rode: {delete_command(assets)}"
    )


def has_old_history(assets: Path) -> bool:
    """Há volumes deste projeto no Docker? Só leitura. Sem Docker, ou sem resposta: False."""
    docker = shutil.which("docker")
    if docker is None:
        return False
    label = f"label=com.docker.compose.project={_project(assets)}"
    volumes = run([docker, "volume", "ls", "--quiet", "--filter", label], timeout=5)
    return volumes.ok and bool(volumes.text.strip())


def langfuse_running() -> bool:
    return _status("/api/public/health") == 200


def keys_accepted(home: Path) -> bool | None:
    """Pergunta ao Langfuse deste Mac. None: ele não deu uma resposta clara."""
    rows = langfuse_env(home).read_text(encoding="utf-8", errors="replace").splitlines()
    values = {key: value for key, _, value in (row.partition("=") for row in rows)}
    login = f"{values.get('LANGFUSE_PUBLIC_KEY', '')}:{values.get('LANGFUSE_SECRET_KEY', '')}"
    status = _status("/api/public/projects", {"Authorization": f"Basic {base64.b64encode(login.encode()).decode()}"})
    return {200: True, 401: False, 403: False}.get(status or 0)


def _status(path: str, headers: dict[str, str] | None = None) -> int | None:
    request = Request(LANGFUSE_URL + path, headers=headers or {})  # noqa: S310 - endereço fixo, neste Mac
    try:
        with _OPENER.open(request, timeout=2) as response:
            return int(response.status)
    except HTTPError as error:
        error.close()
        return error.code
    except OSError, HTTPException:
        return None


def _compose(assets: Path) -> Path:
    return assets / "infra" / "langfuse" / "compose.yaml"


def _project(assets: Path) -> str:
    try:
        name = yaml.safe_load(_compose(assets).read_text(encoding="utf-8"))["name"]
    except (OSError, yaml.YAMLError, KeyError, TypeError) as error:
        raise PermanentError("A instalação da factory está sem o compose.yaml do Langfuse. Reinstale-a.") from error
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", str(name)):
        raise PermanentError("O compose.yaml do Langfuse tem um nome de projeto inválido. Reinstale a factory.")
    return str(name)


def new_secrets(assets: Path) -> bytes:
    """O arquivo de senhas, com um valor novo em cada campo vazio do modelo."""
    rows = []
    for row in (assets / "infra" / "langfuse" / ".env.example").read_text(encoding="utf-8").splitlines():
        key, separator, value = row.partition("=")
        rows.append(f"{key}={_secret(key)}" if separator and not value and not key.startswith("#") else row)
    return ("\n".join(rows) + "\n").encode()


def write_secrets(home: Path, assets: Path, state: State) -> None:
    """Prepara o histórico. Quem o oferece é a conversa (enable_history), e não a instalação.

    O hash vem antes do arquivo: uma parada no meio não faz a factory tomar as senhas por editadas.
    """
    data = new_secrets(assets)
    record(home, state, langfuse_env(home), sha256(data))
    private_dir(langfuse_env(home).parent)
    write(langfuse_env(home), data)


def _secret(key: str) -> str:
    """Só hexadecimais: os valores entram em endereços, e ENCRYPTION_KEY exige 64."""
    if key == "LANGFUSE_PUBLIC_KEY":
        return f"pk-lf-{uuid.uuid4()}"
    if key == "LANGFUSE_SECRET_KEY":
        return f"sk-lf-{uuid.uuid4()}"
    return secrets.token_hex(32)


class LocalHistory:
    """O que enable_history usa. Liga nada: só grava as senhas e devolve o comando que a conversa roda."""

    def __init__(self, home: Path, assets: Path, learned: Callable[[Path], None]) -> None:
        self._home = home
        self._assets = assets
        self._learned = learned  # o redator da conversa passa a esconder as senhas novas

    def docker(self) -> bool:
        return shutil.which("docker") is not None

    def has_secrets(self) -> bool:
        return os.path.lexists(langfuse_env(self._home))

    def write_secrets(self) -> None:
        state = load_state(self._home)
        if state is None:
            raise PermanentError("A instalação da factory está incompleta. Rode o instalador e escolha Consertar.")
        write_secrets(self._home, self._assets, state)
        self._learned(langfuse_env(self._home))

    def start_argv(self) -> tuple[str, ...]:
        return start_argv(self._home, self._assets)

    def status(self) -> str:
        if not langfuse_running():
            return "starting"
        accepted = keys_accepted(self._home)
        if accepted is None:
            return "starting"
        return "on" if accepted else "keys_rejected"

    def ways_out(self) -> str:
        return ways_out(self._home, self._assets)
