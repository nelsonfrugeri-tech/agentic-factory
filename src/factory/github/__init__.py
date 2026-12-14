"""GitHub. É o único módulo que usa a credencial da pessoa, e sai no commit 3.5."""

from factory.github.cli import GhCli

__all__ = ["GhCli"]
