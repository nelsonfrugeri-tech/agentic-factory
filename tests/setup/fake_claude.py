"""Claude Code de mentira: guarda os plugins e regrava settings.json como o real, com recuo próprio.

CLAUDE_FAKE escolhe uma falha. `kill:<n>` mata quem chamou, logo depois da enésima gravação daqui.
"""

import json
import os
import signal
import sys
from pathlib import Path

folder = Path.home() / ".claude"
settings, records = folder / "settings.json", folder / "plugins" / "fake.json"
mode, args = os.environ.get("CLAUDE_FAKE", ""), sys.argv[1:]


def load(path):
    return json.loads(path.read_text()) if path.exists() and path.read_text().strip() else {}


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    if mode.startswith("kill:"):
        count = Path(os.environ["CALLS"]).with_name("writes")
        count.write_text(count.read_text() + "x" if count.exists() else "x")
        if len(count.read_text()) == int(mode.removeprefix("kill:")):
            os.kill(os.getppid(), signal.SIGKILL)


def change(table, key, value):
    data = load(settings)
    data.setdefault(table, {})[key] = value
    if value is None:
        del data[table][key]
    save(settings, data)


if args == ["--version"]:
    print(os.environ.get("CLAUDE_VERSION", "2.1.346") + " (Claude Code)")
    sys.exit()
state = {"markets": {}, "plugins": {}} | load(records)
name = args[-3] if args[-2:] == ["--scope", "user"] else args[-1]
if mode and mode in " ".join(args):
    sys.exit(1)
match [word for word in args if not word.startswith("-")][1:3]:
    case ["list"]:
        enabled = load(settings).get("enabledPlugins", {})
        print(
            json.dumps(
                [
                    {
                        "id": key,
                        "version": "1",
                        "scope": "user",
                        "enabled": enabled.get(key, False),
                        "installPath": "/x",
                    }
                    | ({"errors": ["quebrado"]} if mode == "broken" else {})
                    for key in state["plugins"]
                ]
            )
        )
    case ["marketplace", "list"]:
        print(
            json.dumps([{"name": key, "source": "directory", "path": path} for key, path in state["markets"].items()])
        )
    case ["marketplace", "add"]:
        market = json.loads((Path(name) / ".claude-plugin" / "marketplace.json").read_text())["name"]
        state["markets"][market] = name
        save(records, state)
        change("extraKnownMarketplaces", market, {"source": {"source": "directory", "path": name}})
    case ["marketplace", "update"]:
        assert name in state["markets"]
    case ["marketplace", "remove"]:
        del state["markets"][name]
        save(records, state)
        change("extraKnownMarketplaces", name, None)
    case ["install", _]:
        assert name.split("@")[1] in state["markets"]
        state["plugins"][name] = True
        save(records, state)
        change("enabledPlugins", name, True)
    case ["enable", _]:
        change("enabledPlugins", name, True)
    case ["uninstall", _]:
        del state["plugins"][name]
        save(records, state)
        change("enabledPlugins", name, None)
    case _:
        sys.exit(2)
