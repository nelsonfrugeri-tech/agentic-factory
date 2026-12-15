"""Dois servidores MCP. Cada processo carrega só o seu: o do agente nunca importa o da pessoa."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from factory.mcp_server.agent import serve_agent
    from factory.mcp_server.person import serve_person, serve_refusal

__all__ = ["serve_agent", "serve_person", "serve_refusal"]


def __getattr__(name: str) -> Any:
    if name == "serve_agent":
        from factory.mcp_server.agent import serve_agent

        return serve_agent
    if name == "serve_person":
        from factory.mcp_server.person import serve_person

        return serve_person
    if name == "serve_refusal":
        from factory.mcp_server.person import serve_refusal

        return serve_refusal
    raise AttributeError(name)
