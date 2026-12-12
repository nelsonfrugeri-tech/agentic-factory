"""OrcaCli com uma CLI falsa. As respostas copiam o formato visto no Orca 1.4.282."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from adapter_lab import Lab, git, script

from factory.adapters import OrcaCli
from factory.adapters.orca import TERMINAL_VARS, launch_script
from factory.contracts import LaunchSpec, PermanentError, TerminalState, TransientError, UnknownOutcomeError

FAKE = r"""
import json, os, subprocess, sys, time
from pathlib import Path
here = Path(__file__).parent
state = json.loads((here / "state.json").read_text())
args = sys.argv[1:]
with (here / "calls.jsonl").open("a") as file:
    file.write(json.dumps({"args": args, "remote": os.environ.get("ORCA_ENVIRONMENT")}) + "\n")
name = " ".join(args[:2]) if args[0] != "status" else "status"
def value(flag): return args[args.index(flag) + 1]
def reply(result): print(json.dumps({"ok": True, "result": result})); sys.exit()
def fail(message):
    code = "runtime_error" if message == "tab_not_found" else message
    print(json.dumps({"ok": False, "error": {"code": code, "message": message}})); sys.exit(1)
def save(): (here / "state.json").write_text(json.dumps(state))
if name in state["hang"]: time.sleep(30)
if name in state["fail"]: fail(state["fail"][name])
if name == "status": reply({"runtime": {"state": "ready", "reachable": True}})
if name == "repo add": reply({"repo": {}})
if name == "worktree list": reply({"worktrees": state["worktrees"], "truncated": state["truncated"]})
if name == "worktree create":
    path = here / "trees" / value("--name")
    repo = value("--repo").removeprefix("path:")
    command = ["git", "-C", repo, "worktree", "add", "-q", "-b", value("--branch"), str(path), value("--base-branch")]
    subprocess.run(command, check=True)
    tree = {"displayName": value("--name"), "path": str(path), "isMainWorktree": False}
    state["worktrees"].append(tree); save()
    reply({"worktree": tree})
if name == "terminal list": reply({"terminals": state["terminals"], "truncated": state["truncated"]})
if name == "agent list": reply({"agents": state["agents"]})
if name == "terminal create": reply({"terminal": {"handle": "term_1"}})
if name == "terminal show": reply({"terminal": {"tabId": "t1", "leafId": "l1"}})
if name == "terminal send":
    if state["turn"]: state["agents"][0]["updatedAt"] += 1; save()
    reply({"send": {"prompt": {"stages": state["stages"]}}})
reply({})
"""


class Fake:
    def __init__(self, root: Path) -> None:
        root.mkdir()
        self.root = root
        self.orca = OrcaCli(script(root / "orca", FAKE))
        self.state: dict[str, object] = {
            "hang": [],
            "fail": {},
            "worktrees": [],
            "truncated": False,
            "terminals": [],
            "agents": [{"paneKey": "t1:l1", "state": "done", "updatedAt": 1}],
            "turn": True,
            "stages": ["input_accepted"],
        }
        self.set()

    def set(self, **changes: object) -> None:
        self.state |= changes
        (self.root / "state.json").write_text(json.dumps(self.state))

    def calls(self, name: str) -> list[list[str]]:
        log = (self.root / "calls.jsonl").read_text().splitlines()
        return [args for line in log if " ".join(args := json.loads(line)["args"]).startswith(name)]


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    monkeypatch.setattr("factory.adapters.orca.CALL_SECONDS", 1.0)
    monkeypatch.setattr("factory.adapters.orca.WORKTREE_SECONDS", 1.0)
    return Fake(tmp_path / "orca-falso")


def test_available(fake: Fake, tmp_path: Path) -> None:
    assert fake.orca.available()
    fake.set(hang=["status"])
    assert not fake.orca.available()
    assert not OrcaCli(tmp_path / "não-existe").available()


def test_remote_orca_is_never_used(fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORCA_ENVIRONMENT", "outra-máquina")
    fake.orca.available()
    assert json.loads((fake.root / "calls.jsonl").read_text())["remote"] is None


# ------------------------------------------------------------------ worktree


def test_worktree_is_created_once(fake: Fake, lab: Lab) -> None:
    sha = git(lab.repo, "rev-parse", "HEAD")
    first = fake.orca.ensure_worktree(lab.repo, "factory/r-1", sha, "factory-r-1-build")
    assert fake.orca.ensure_worktree(lab.repo, "factory/r-1", sha, "factory-r-1-build") == first
    (create,) = fake.calls("worktree create")
    assert create[create.index("--setup") + 1] == "skip"  # o setup do projeto roda depois, fora do adaptador


def test_worktree_in_other_commit_or_branch_is_refused(fake: Fake, lab: Lab) -> None:
    sha = git(lab.repo, "rev-parse", "HEAD")
    path = fake.orca.ensure_worktree(lab.repo, "factory/r-1", sha, "factory-r-1-build")
    with pytest.raises(PermanentError):
        fake.orca.ensure_worktree(lab.repo, "factory/outra", sha, "factory-r-1-build")
    git(path, "commit", "--allow-empty", "-qm", "novo")
    with pytest.raises(PermanentError):
        fake.orca.ensure_worktree(lab.repo, "factory/r-1", sha, "factory-r-1-build")


def test_worktree_errors(fake: Fake, lab: Lab) -> None:
    def ensure() -> Path:
        return fake.orca.ensure_worktree(lab.repo, "factory/r-1", "0" * 40, "x")

    fake.set(hang=["worktree create"])
    with pytest.raises(UnknownOutcomeError):
        ensure()
    fake.set(hang=[], fail={"worktree create": "create_failed"})
    with pytest.raises(TransientError):
        ensure()
    fake.set(fail={}, truncated=True)  # lista incompleta não prova que o worktree não existe
    with pytest.raises(TransientError):
        ensure()


# ------------------------------------------------------------------ terminais


def test_find_by_title_with_state(fake: Fake) -> None:
    def terminal(number: int, title: str, connected: bool = True) -> dict[str, object]:
        return {
            "handle": f"h{number}",
            "title": title,
            "tabId": f"t{number}",
            "leafId": f"l{number}",
            "connected": connected,
        }

    fake.set(
        terminals=[
            terminal(1, "r-1/build/1/1/main"),
            terminal(2, "r-1/review/1/1/main"),
            terminal(3, "r-1/scan/1/1/main"),
            terminal(4, "r-1/security/1/1/main", connected=False),
            terminal(5, "da pessoa"),
        ],
        agents=[{"paneKey": "t1:l1", "state": "working"}, {"paneKey": "t2:l2", "state": "done"}],
    )
    found = [(terminal.terminal_id, terminal.state) for terminal in fake.orca.find_terminals("r-1/")]
    assert found == [
        ("h1", TerminalState.WORKING),
        ("h2", TerminalState.IDLE),
        ("h3", TerminalState.UNKNOWN),
        ("h4", TerminalState.EXITED),
    ]
    fake.set(fail={"terminal list": "runtime_error"})
    with pytest.raises(TransientError):
        fake.orca.find_terminals("r-1/")


def spec(lab: Lab, argv: tuple[str, ...], output: Path | None = None, cwd: Path | None = None) -> LaunchSpec:
    config = lab.home / "runs/r-1/config/build"
    config.mkdir(parents=True, exist_ok=True)
    return LaunchSpec(
        argv, {"HOME": "/casa com espaço", "B": "1'2"}, cwd or lab.worktree, "sessão", config, "hash", output
    )


def test_open_uses_our_command_in_the_worktree(fake: Fake, lab: Lab) -> None:
    opened = fake.orca.open_terminal("r-1/build/1/1/main", spec(lab, ("/usr/bin/true",)))
    assert (opened.terminal_id, opened.state) == ("term_1", TerminalState.WORKING)
    (create,) = fake.calls("terminal create")
    launch = lab.home / "runs/r-1/config/build/launch.sh"
    assert create[create.index("--command") + 1] == f"exec /bin/sh {launch}"
    assert create[create.index("--worktree") + 1] == f"path:{lab.worktree}"
    assert launch.stat().st_mode & 0o777 == 0o600


def test_folder_that_is_not_a_worktree_opens_under_runs(fake: Fake, lab: Lab) -> None:
    folder = lab.home / "runs/r-1/work/review"
    folder.mkdir(parents=True)
    fake.orca.open_terminal("r-1/review/1/1/main", spec(lab, ("/usr/bin/true",), cwd=folder))
    (add,) = fake.calls("repo add")
    assert add[add.index("--path") + 1] == str(lab.home / "runs")
    (create,) = fake.calls("terminal create")
    assert create[create.index("--worktree") + 1] == f"path:{lab.home / 'runs'}"


def test_open_errors(fake: Fake, lab: Lab) -> None:
    ready = spec(lab, ("/usr/bin/true",))
    with pytest.raises(PermanentError):
        fake.orca.open_terminal("título; rm", ready)
    fake.set(hang=["terminal create"])
    with pytest.raises(UnknownOutcomeError):
        fake.orca.open_terminal("r-1/build/1/1/main", ready)
    fake.set(hang=[], fail={"terminal create": "selector_not_found"})
    with pytest.raises(TransientError):
        fake.orca.open_terminal("r-1/build/1/1/main", ready)


def run_launch(text: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["/bin/sh", "-c", text], env=env, capture_output=True, text=True, check=True, timeout=10)


def test_launch_script_has_only_the_given_environment(lab: Lab) -> None:
    text = launch_script(spec(lab, ("/bin/sh", "-c", 'pwd; env; echo "$0"', "a b; $(whoami)")))
    inherited = {"GITHUB_TOKEN": "vaza", "ORCA_PANE_KEY": "t1:l1", "PATH": "/usr/bin:/bin"}
    lines = run_launch(text, inherited).stdout.splitlines()
    assert str(lab.worktree) in lines
    assert {"HOME=/casa com espaço", "B=1'2", "ORCA_PANE_KEY=t1:l1", "a b; $(whoami)"} <= set(lines)
    assert not [line for line in lines if "vaza" in line]
    names = {line.split("=")[0] for line in lines if "=" in line}
    assert names <= {"HOME", "B", "PWD", "OLDPWD", "SHLVL", "_", *TERMINAL_VARS}


def test_launch_script_records_headless_output(lab: Lab) -> None:
    output = lab.home / "runs/r-1/saida.jsonl"
    run_launch(launch_script(spec(lab, ("/bin/echo", '{"type":"result"}'), output)), {})
    assert output.read_text() == '{"type":"result"}\n'


# ------------------------------------------------------------------ mensagem


@pytest.mark.parametrize(("turn", "stages"), [(False, ["turn_started"]), (True, ["input_accepted"])])
def test_send_is_confirmed_by_receipt_or_by_the_agent(fake: Fake, turn: bool, stages: list[str]) -> None:
    fake.set(turn=turn, stages=stages)
    fake.orca.send("term_1", "--texto\ncom duas linhas")
    (call,) = fake.calls("terminal send")
    assert "--text=--texto\ncom duas linhas" in call
    assert "--enter" in call


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"turn": False}, UnknownOutcomeError),  # a mensagem pode ter chegado: ninguém reenvia
        ({"hang": ["terminal send"]}, UnknownOutcomeError),
        ({"fail": {"terminal send": "qualquer"}}, UnknownOutcomeError),
        ({"fail": {"terminal send": "terminal_handle_stale"}}, TransientError),
        ({"fail": {"terminal show": "terminal_handle_stale"}}, TransientError),
        ({"agents": []}, TransientError),
    ],
)
def test_send_errors(fake: Fake, changes: dict[str, object], error: type[Exception]) -> None:
    fake.set(**changes)
    with pytest.raises(error):
        fake.orca.send("term_1", "oi")


# ------------------------------------------------------------------ fechar e mostrar


def test_close_is_idempotent(fake: Fake) -> None:
    fake.orca.close("term_1")
    for gone in ("terminal_handle_stale", "tab_not_found"):
        fake.set(fail={"terminal close": gone})
        fake.orca.close("term_1")
    fake.set(fail={"terminal close": "runtime_error"})
    with pytest.raises(TransientError):
        fake.orca.close("term_1")


def test_show_page(fake: Fake, lab: Lab) -> None:
    page = lab.home / "runs/r-1/parecer final.html"
    page.parent.mkdir(parents=True)
    page.write_text("<title>Parecer</title>")
    fake.orca.show_page("Parecer", page)
    (call,) = fake.calls("tab create")
    assert call[call.index("--url") + 1].endswith("parecer%20final.html")
    fake.set(fail={"tab create": "x"})
    with pytest.raises(TransientError):
        fake.orca.show_page("Parecer", page)
