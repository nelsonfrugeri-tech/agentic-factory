"""Um `orca` falso em disco, no formato dos testes do adaptador. Cada terminal é um processo de verdade.

Pasta em FAKE_ORCA_DIR: `<n>.json` é um terminal aberto, e `<n>.done` aparece quando o comando dele acaba.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(os.environ["FAKE_ORCA_DIR"])


def main(args: list[str]) -> dict[str, Any]:
    def value(flag: str) -> str:
        return args[args.index(flag) + 1]

    match args[:2]:
        case ["status", *_]:
            return {"runtime": {"state": "ready", "reachable": True}}
        case ["worktree", "list"]:
            trees = [{"displayName": path.name, "path": str(path)} for path in (ROOT / "trees").glob("*")]
            return {"worktrees": trees, "truncated": False}
        case ["worktree", "create"]:
            path = ROOT / "trees" / value("--name")
            repo = value("--repo").removeprefix("path:")
            new = ["-b", value("--branch"), str(path), value("--base-branch")]
            subprocess.run(["git", "-C", repo, "worktree", "add", "--quiet", *new], check=True)
            return {"worktree": {"displayName": path.name, "path": str(path)}}
        case ["terminal", "create"]:
            return {"terminal": _open(value("--title"), value("--command"))}
        case ["terminal", "list"]:
            return {"terminals": _terminals(), "truncated": False}
        case ["agent", "list"]:
            state = {True: "done", False: "working"}
            agents = [{"paneKey": f"{item['tabId']}:1", "state": state[item["ended"]]} for item in _terminals()]
            return {"agents": agents}
        case ["terminal", "close"]:
            (ROOT / f"{value('--terminal')}.json").unlink(missing_ok=True)
    return {}


def _open(title: str, command: str) -> dict[str, str]:
    number = str(len(list(ROOT.glob("*.log"))) + 1)
    (ROOT / f"{number}.json").write_text(json.dumps({"title": title, "command": command}), encoding="utf-8")
    with (ROOT / f"{number}.log").open("wb") as output:
        subprocess.Popen(
            ["/bin/sh", "-c", f"({command}); touch {ROOT}/{number}.done"],
            env={**os.environ, "ORCA_TAB_ID": number},
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=output,
            start_new_session=True,
        )
    return {"handle": number}


def _terminals() -> list[dict[str, Any]]:
    found = []
    for path in ROOT.glob("*.json"):
        saved = json.loads(path.read_text(encoding="utf-8"))
        ended = path.with_suffix(".done").exists()
        # Quem trabalha sem interação sai no fim. O outro continua aberto, esperando a pessoa.
        headless = "stream_view" in Path(saved["command"].split()[-1]).read_text(encoding="utf-8")
        found.append(
            {
                "handle": path.stem,
                "title": saved["title"],
                "tabId": path.stem,
                "leafId": "1",
                "connected": not (headless and ended),
                "ended": ended,
            }
        )
    return found


if __name__ == "__main__":
    print(json.dumps({"ok": True, "result": main(sys.argv[1:])}))
