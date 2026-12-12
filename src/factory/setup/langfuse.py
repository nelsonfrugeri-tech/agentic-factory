"""Histórico opcional: segredos locais do Langfuse. Nada é iniciado aqui."""

from __future__ import annotations

import secrets
import uuid
from pathlib import Path

ENV_NAME = "secrets/langfuse.env"


def langfuse_env(home: Path) -> Path:
    return home / ENV_NAME


def start_command(home: Path, assets: Path) -> str:
    compose = assets / "infra" / "langfuse" / "compose.yaml"
    return f'docker compose --env-file "{langfuse_env(home)}" -f "{compose}" up -d'


def new_secrets(assets: Path) -> bytes:
    """O arquivo de senhas, com um valor novo em cada campo vazio do modelo."""
    rows = []
    for row in (assets / "infra" / "langfuse" / ".env.example").read_text(encoding="utf-8").splitlines():
        key, separator, value = row.partition("=")
        rows.append(f"{key}={_secret(key)}" if separator and not value and not key.startswith("#") else row)
    return ("\n".join(rows) + "\n").encode()


def _secret(key: str) -> str:
    """Só hexadecimais: os valores entram em endereços, e ENCRYPTION_KEY exige 64."""
    if key == "LANGFUSE_PUBLIC_KEY":
        return f"pk-lf-{uuid.uuid4()}"
    if key == "LANGFUSE_SECRET_KEY":
        return f"sk-lf-{uuid.uuid4()}"
    return secrets.token_hex(32)
