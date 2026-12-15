"""A pasta do run. O estado vive no registro; aqui ficam os textos e as configurações que não cabem nele."""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from factory.contracts import (
    AccessKind,
    AgentChoice,
    AgentRole,
    AgentTask,
    ExtraAccess,
    LaunchMode,
    Toolchain,
)


def private_dir(path: Path) -> Path:
    for folder in (*reversed(path.parents), path):
        if not folder.exists():
            folder.mkdir(mode=0o700, exist_ok=True)
    return path


def write_private(path: Path, content: bytes) -> None:
    """Troca atômica: quem lê vê o conteúdo antigo ou o novo, mesmo que o processo morra no meio."""
    private_dir(path.parent)
    temporary = path.with_name(f".{path.name}.new")
    with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)


def _plain(value: object) -> object:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    raise TypeError(type(value).__name__)


def _write_json(path: Path, value: object) -> None:
    text = json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True, default=_plain)
    write_private(path, text.encode())


def slug(step_id: str) -> str:
    return step_id.split("/", 1)[1].replace("/", "-")


class RunFolder:
    def __init__(self, home: Path, run_id: str) -> None:
        self.root = home / "runs" / run_id

    def dir(self, *parts: str) -> Path:
        return private_dir(self.root.joinpath(*parts))

    def note(self, name: str) -> Path:
        return self.root / "state" / f"{name}.json"

    def save(self, name: str, value: object) -> None:
        _write_json(self.note(name), value)

    def report(self, name: str, value: object) -> None:
        """Um arquivo da raiz do run, que a conversa lê."""
        _write_json(self.root / name, value)

    def load(self, name: str) -> Any:
        try:
            return json.loads(self.note(name).read_text("utf-8"))
        except FileNotFoundError:
            return None


def task_from(data: Mapping[str, Any]) -> AgentTask:
    """O inverso de `save` para uma tarefa: depois de uma queda, o agente é acompanhado com a mesma configuração."""
    return AgentTask(
        step_id=data["step_id"],
        role=AgentRole(data["role"]),
        mode=LaunchMode(data["mode"]),
        choice=AgentChoice(**data["choice"]),
        prompt=data["prompt"],
        skills=tuple(data["skills"]),
        output_schema=data["output_schema"],
        work_dir=Path(data["work_dir"]),
        read_dirs=tuple(Path(item) for item in data["read_dirs"]),
        tools=tuple(data["tools"]),
        extra_access=tuple(
            ExtraAccess(AccessKind(item["kind"]), item["target"], item["reason"]) for item in data["extra_access"]
        ),
        session_id=data["session_id"],
        resume=data["resume"],
        toolchain=_toolchain_from(data["toolchain"]) if data["toolchain"] else None,
    )


def _toolchain_from(data: Mapping[str, Any]) -> Toolchain:
    return Toolchain(
        tuple(data["programs"]), data["env"], tuple(Path(item) for item in data["deps"]), Path(data["cache"])
    )
