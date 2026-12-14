"""O executável interno da factory. A pessoa nunca o digita: quem chama é o `curl`, o harness e a própria factory.

Os módulos pesados são importados dentro de cada subcomando: a ajuda responde na hora, e o servidor do agente não
carrega o da pessoa. `mcp` e `mcp-agent` usam o stdout só para o protocolo; todo aviso vai para o stderr.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import sys
from collections.abc import Sequence
from pathlib import Path

from factory.assets import assets_dir, own_root
from factory.contracts import INSTALL_COMMAND, FactoryError, PermanentError


def main(argv: Sequence[str] | None = None) -> int:
    options = _parser().parse_args(argv)
    try:
        return _run(options)
    except (FactoryError, OSError) as error:
        print(f"factory: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="factory", description="Uso interno da agentic-factory.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="parte")
    commands.add_parser("setup", help="a tela que o curl abre")
    commands.add_parser("mcp", help="servidor da conversa")
    agent = commands.add_parser("mcp-agent", help="servidor de um agente")
    agent.add_argument("step_id")
    executor = commands.add_parser("executor", help="conduz um run")
    executor.add_argument("run_id")
    return parser


def _run(options: argparse.Namespace) -> int:
    assets = assets_dir()
    if options.command == "setup":  # o único que roda sem raiz: é a tela que pergunta qual será
        from factory import setup

        return setup.open_screen(assets, _check_data)
    home = _home()
    if home is None:
        raise PermanentError(f"A factory não está instalada. Para instalar: {INSTALL_COMMAND}")
    os.environ["FACTORY_HOME"] = str(home)  # o executor e os comandos de entrega herdam
    os.environ["PATH"] = f"{home / 'tools' / 'uv'}{os.pathsep}{os.environ.get('PATH', os.defpath)}"  # o uv da raiz
    match options.command:
        case "mcp":
            from factory.wiring import serve_conversation

            serve_conversation(home, assets)
        case "mcp-agent":
            from factory.wiring import serve_step

            serve_step(home, assets, options.step_id)
        case "executor":
            from factory.wiring import conduct_run

            conduct_run(home, assets, options.run_id)
    return 0


def _check_data(home: Path) -> None:
    """Recusa, antes de instalar por cima, o registro que esta versão não sabe ler (B-28)."""
    import sqlite3

    from factory.registry.migration import look

    path = home / "factory.db"
    if path.exists():
        with contextlib.suppress(sqlite3.Error):  # ocupado ou ilegível: quem diz é a conversa, ao abri-lo
            look(path, timeout_s=5)


def _home() -> Path | None:
    """A raiz: FACTORY_HOME vence; sem ela, é onde este programa está instalado."""
    given = os.environ.get("FACTORY_HOME")
    if not given:
        return own_root()
    if not os.path.isabs(given) or re.search(r"\s", given):
        raise PermanentError("FACTORY_HOME precisa ser um caminho completo e sem espaço.")
    return Path(os.path.realpath(given))


if __name__ == "__main__":
    sys.exit(main())
