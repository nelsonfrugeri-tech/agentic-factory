"""Registro do run em SQLite, com uma interface por papel."""

from pathlib import Path

from factory.contracts import AgentRegistry, Clock, ExecutorRegistry, PersonRegistry
from factory.registry.agent import SqliteAgentRegistry
from factory.registry.database import Database
from factory.registry.executor import SqliteExecutorRegistry
from factory.registry.person import SqlitePersonRegistry

__all__ = ["open_agent_registry", "open_executor_registry", "open_person_registry"]


def open_person_registry(home: Path, clock: Clock) -> PersonRegistry:
    return SqlitePersonRegistry(Database(home, clock))


def open_agent_registry(home: Path, step_id: str, clock: Clock) -> AgentRegistry:
    return SqliteAgentRegistry(Database(home, clock), step_id)


def open_executor_registry(home: Path, clock: Clock) -> ExecutorRegistry:
    return SqliteExecutorRegistry(Database(home, clock))
