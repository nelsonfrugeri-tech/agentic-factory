"""Um `claude` falso, aberto pelo `launch.sh` de verdade. O trabalho de cada papel é o mesmo de `factory_agents`.

O ambiente dele é o que o adaptador monta do zero. Para saber qual etapa faz, ele usa o que o terminal do Orca informa.
Não há modelo nem proteção aqui: o teste de fuga recebe a resposta pronta dos testes do adaptador.
"""

from __future__ import annotations

import json
import os
import runpy
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parents[2]))  # fora do pytest, a raiz não está no caminho

import anyio
from factory_agents import Cast, Shell, act, write_bash, write_line
from mcp import Client, StdioServerParameters


def main(args: list[str]) -> None:
    prompt = args[-1]
    if prompt.startswith("Configuration check."):
        runpy.run_path(os.environ["FAKE_ESCAPE_TEST"], run_name="__main__")
        return
    terminal = Path(os.environ["FAKE_ORCA_DIR"]) / f"{os.environ['ORCA_TAB_ID']}.json"
    step_id = json.loads(terminal.read_text(encoding="utf-8"))["title"].removeprefix("factory/")
    session = _option(args, "--session-id")
    folder = Path.cwd()
    transcript = Path.home() / ".claude" / "projects" / "falso" / f"{session}.jsonl"

    write_line(transcript, session, folder, "user", prompt)

    def ran(command: str, output: str) -> None:
        write_bash(transcript, session, folder, command, output)

    shell = Shell(folder, dict(os.environ), ran)
    answer = act(Cast(), step_id, prompt, shell, lambda: anyio.run(_finish, Path(_option(args, "--mcp-config"))))
    write_line(transcript, session, folder, "assistant", "Pronto.")
    result = {"type": "result", "subtype": "success", "is_error": False, "session_id": session}
    print(json.dumps(result | {"structured_output": answer}), flush=True)


def _option(args: list[str], name: str) -> str:
    return next(arg.partition("=")[2] for arg in args if arg.startswith(f"{name}="))


async def _finish(config: Path) -> None:
    """Avisa pelo servidor MCP que o adaptador configurou: é a CLI real, em mais um processo."""
    servers: dict[str, dict[str, Any]] = json.loads(config.read_text(encoding="utf-8"))["mcpServers"]
    (server,) = servers.values()
    async with Client(StdioServerParameters(**server)) as client:
        reply = await client.call_tool("finish_step", {"outcome": "done", "summary": "Terminei."})
    assert not reply.is_error, reply


if __name__ == "__main__":
    main(sys.argv[1:])
