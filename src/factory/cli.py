"""Comando `factory`. A pessoa só digita os quatro primeiros; os outros são chamados pelo harness e pela factory.

Os módulos pesados são importados dentro de cada comando: a ajuda responde na hora, e o servidor do agente não carrega
o da pessoa. `mcp` e `mcp-agent` usam o stdout só para o protocolo; todo aviso vai para o stderr.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from factory.assets import INSTALL_COMMAND, assets_dir, own_root
from factory.contracts import FactoryError, PermanentError

PASS_THROUGH: Final = ("install", "uninstall")  # têm as próprias opções


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    options, rest = parser.parse_known_args(argv)
    if rest and options.command not in PASS_THROUGH:
        parser.error(f"opção desconhecida: {' '.join(rest)}")
    try:
        return _run(options, rest)
    except (FactoryError, OSError) as error:
        print(f"factory: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="factory", description="Fábrica de software com agentes de IA.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="comando")
    commands.add_parser("install", add_help=False, help="instala a factory neste Mac")
    commands.add_parser("uninstall", add_help=False, help="tira a factory deste Mac")
    doctor = commands.add_parser("doctor", help="diz o que falta e como resolver")
    doctor.add_argument(
        "--project", nargs="?", type=Path, const=Path(), metavar="PASTA", help="confere também o projeto; padrão: aqui"
    )
    commands.add_parser("home", help="mostra a pasta da factory")
    commands.add_parser("mcp", help="uso interno: servidor da sua conversa")
    agent = commands.add_parser("mcp-agent", help="uso interno: servidor de um agente")
    agent.add_argument("step_id")
    executor = commands.add_parser("executor", help="uso interno: conduz um run")
    executor.add_argument("run_id")
    return parser


def _run(options: argparse.Namespace, rest: Sequence[str]) -> int:
    home, assets = _home(), assets_dir()
    if options.command == "install":  # o único que roda sem raiz: é ele que pergunta qual será
        from factory import setup

        return setup.install(home, assets, rest)
    if home is None:
        raise PermanentError(f"A factory não está instalada. Para instalar: {INSTALL_COMMAND}")
    os.environ["FACTORY_HOME"] = str(home)  # o executor e os comandos de entrega herdam
    match options.command:
        case "home":
            print(home)
        case "uninstall":
            from factory import setup

            return setup.uninstall(home, assets, rest)
        case "doctor":
            from factory import setup

            return setup.doctor(home, assets, options.project and options.project.absolute())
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
