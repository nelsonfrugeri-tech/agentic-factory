"""GitHub e git. É o único módulo que usa a credencial da pessoa."""

from factory.github.cli import GhCli
from factory.github.workspace import GitWorkspace

__all__ = ["GhCli", "GitWorkspace"]
