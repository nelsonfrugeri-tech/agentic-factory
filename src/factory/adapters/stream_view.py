"""Grava o fluxo JSON de um agente sem interação e mostra uma versão legível no terminal.

Uso: claude ... | python -I stream_view.py ARQUIVO_DE_SAIDA. Roda como script: só biblioteca padrão.
"""

from __future__ import annotations

import json
import os
import re
import sys

CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")  # texto do agente não pode controlar o terminal da pessoa


def readable(line: bytes) -> list[str]:
    try:
        event = json.loads(line)
        kind = event["type"]
        if kind == "result":
            return [f"-- fim: {event.get('subtype')}"]
        if kind != "assistant":
            return []
        shown = []
        for block in event["message"]["content"]:
            if block["type"] == "text":
                shown.append(block["text"])
            elif block["type"] == "tool_use":
                shown.append(f"> {block['name']} {json.dumps(block['input'], ensure_ascii=False)[:200]}")
        return [CONTROL.sub("", text) for text in shown]
    except ValueError, KeyError, TypeError, AttributeError:
        return []


def main() -> None:
    fd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    with os.fdopen(fd, "wb", buffering=0) as output:
        for line in sys.stdin.buffer:
            output.write(line)
            for text in readable(line):
                print(text, flush=True)


if __name__ == "__main__":
    main()
