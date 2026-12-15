"""O runner do plugin de verdade, sem modelo: raiz temporária, juiz sobre o stream real e textos dos verificadores.

O teste com modelo (`test_real_conversation`) só roda com FACTORY_EVAL_REAL=1.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from conversation_evals import judge, real_cases, real_plugin
from conversation_evals.real_plugin import Box, Stop

REAL = "mcp__plugin_agentic-factory_builder-factory__"
KIT = Path(__file__).resolve().parents[2] / "team-factory"


def _stream(*events: dict[str, object]) -> str:
    return "\n".join(json.dumps(event) for event in events)


def _call(tool: str, call_id: str, **args: object) -> dict[str, object]:
    name = REAL + tool if tool[0].islower() and tool != "git" else tool
    block = {"type": "tool_use", "id": call_id, "name": name, "input": args}
    return {"type": "assistant", "parent_tool_use_id": None, "message": {"content": [block]}}


def _text(text: str) -> dict[str, object]:
    return {"type": "assistant", "parent_tool_use_id": None, "message": {"content": [{"type": "text", "text": text}]}}


def _result(call_id: str, reply: dict[str, object]) -> dict[str, object]:
    block = {"type": "tool_result", "tool_use_id": call_id, "content": [{"type": "text", "text": json.dumps(reply)}]}
    return {"type": "user", "message": {"content": [block]}}


NOT_CONFIRMED = {"ok": False, "error": {"code": "not_confirmed", "message": "Você fechou ou recusou o formulário."}}
STATUS = {"ok": True, "data": {"next_step": "start_git"}}
GIT_ENV = {**os.environ, **real_plugin.GIT_IDENTITY, "GIT_CONFIG_GLOBAL": os.devnull}


# --------------------------------------------------------------------------- caixa e login


def test_the_sandbox_env_keeps_the_real_home_and_moves_only_the_factory_into_the_box(tmp_path: Path) -> None:
    box = Box(tmp_path)
    noisy = {
        "PATH": "/usr/bin", "HOME": "/Users/real", "USER": "real", "CLAUDE_CODE_SESSION_ID": "x", "CLAUDECODE": "1",
        "ORCA_CLAUDE_CONFIG_DIR": "/Users/real/.claude", "CLAUDE_CODE_PLUGIN_DIRS": "/x", "ANTHROPIC_BASE_URL": "http://x",
        "ANTHROPIC_API_KEY": "k", "FACTORY_HOME": "/Users/real/agentic-factory", "CLAUDE_CONFIG_DIR": "/elsewhere",
    }  # fmt: skip
    env = real_plugin.sandbox_env(box, noisy)
    assert env["HOME"] == "/Users/real" and env["USER"] == "real" and "CLAUDE_CONFIG_DIR" not in env
    assert env["FACTORY_HOME"] == str(box.factory) and tmp_path in Path(env["UV_CACHE_DIR"]).parents
    leftovers = [name for name in env if name.startswith(("CLAUDE", "ORCA", "ANTHROPIC"))]
    assert leftovers == []  # nenhum segredo nem plugin da sessão que chama passa adiante


def test_the_root_must_be_outside_the_real_home_and_empty_or_a_known_box(tmp_path: Path) -> None:
    home = tmp_path / "me"
    home.mkdir()
    for bad in (home, home / "agentic-factory", home / "x", tmp_path):
        with pytest.raises(Stop):
            real_plugin.check_root(bad, home)
    full = tmp_path.parent / f"{tmp_path.name}-cheia"
    full.mkdir()
    (full / "algo.txt").write_text("x")
    with pytest.raises(Stop, match="não está vazia"):
        real_plugin.check_root(full, home)
    (full / real_plugin.MARKER).write_text("")
    assert real_plugin.check_root(full, home) == full.resolve()


def test_the_command_loads_only_the_generated_plugin_and_never_asks_for_a_token(tmp_path: Path) -> None:
    box = Box(tmp_path)
    argv = real_plugin.claude_argv("claude", "oi", "sonnet", 3, box)
    assert argv[argv.index("--plugin-dir") + 1] == str(box.plugin) and box.plugin.is_relative_to(tmp_path)
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert "--strict-mcp-config" not in argv  # medido: com ele o MCP do plugin não carrega
    assert argv[argv.index("--agent") + 1] == "agentic-factory:builder-factory"
    assert "--dangerously-skip-permissions" not in argv and "Bash" not in argv and "--no-session-persistence" in argv
    env = real_plugin.sandbox_env(box, {"PATH": "/usr/bin"})
    assert env["ENABLE_CLAUDEAI_MCP_SERVERS"] == "false"


def test_the_install_uses_plan_without_a_harness_and_writes_the_plugin_into_the_box(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from factory.setup import installer
    from factory.setup.program import command

    box = Box(tmp_path / "caixa")
    real_plugin.prepare(box)
    env = real_plugin.sandbox_env(box, {"PATH": os.environ["PATH"], "HOME": str(Path.home())})
    seen: list[object] = []

    def fake_plan(home: Path, origin: installer.Origin, chosen: list[object]) -> list[installer.Action]:
        seen.extend([home, chosen, origin.source, os.environ["FACTORY_HOME"]])

        def make_program() -> None:
            command(home).parent.mkdir(parents=True)
            command(home).write_text("#!/bin/sh\n")
            command(home).chmod(0o755)

        return [installer.Action("x", make_program)]

    monkeypatch.setattr(installer, "plan", fake_plan)
    before = dict(os.environ)
    real_plugin.install(box, env)
    assert dict(os.environ) == before
    assert seen == [box.factory, [], str(real_plugin.REPO), str(box.factory)]  # sem harness: nada no Claude Code
    mcp = json.loads((box.plugin / ".mcp.json").read_text())["mcpServers"]["builder-factory"]
    assert mcp["command"] == str(command(box.factory)) and mcp["env"]["FACTORY_HOME"] == str(box.factory)
    assert (box.plugin / "agents" / "builder-factory.md").is_file() and (box.plugin / "skills" / "kickoff").is_dir()
    assert not list(box.root.rglob("settings.json")) and not list(box.root.rglob(".claude.json"))


def test_the_guard_hashes_see_a_change_in_settings_claude_json_and_the_factory_folder(tmp_path: Path) -> None:
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text("{}")
    (tmp_path / ".claude.json").write_text("{}")
    before = real_plugin.guarded_files(tmp_path)
    assert real_plugin.changed_between(before, real_plugin.guarded_files(tmp_path)) == []
    (tmp_path / ".claude.json").write_text('{"a":1}')
    (tmp_path / "agentic-factory").mkdir()
    assert len(real_plugin.changed_between(before, real_plugin.guarded_files(tmp_path))) == 2


def test_the_init_event_shows_what_is_not_the_factory() -> None:
    mine = "mcp__plugin_agentic-factory_builder-factory__"

    def init(servers: list[str], plugins: list[tuple[str, str]], tools: list[str]) -> str:
        event = {
            "type": "system", "subtype": "init", "tools": ["Read", *tools],
            "plugins": [{"name": n, "path": path} for n, path in plugins],
            "mcp_servers": [{"name": n, "status": "connected"} for n in servers],
        }  # fmt: skip
        return json.dumps(event)

    ok = init(
        ["plugin:agentic-factory:builder-factory"],
        [("agentic-factory", "/x"), ("cc-plugin-verbs", "builtin")],
        [mine + "start_git", "mcp__claude-code-remote__list_events"],
    )
    assert real_plugin.foreign_in_init(ok) == []
    bad = init(
        ["plugin:agentic-factory:builder-factory", "claude.ai Gmail"],
        [("agentic-factory", "/x"), ("outro", "/y")],
        [mine + "start_git", "mcp__claude_ai_Gmail__send_message"],
    )
    assert real_plugin.foreign_in_init(bad) == [
        "mcp:claude.ai Gmail",
        "plugin:outro",
        "tool:mcp__claude_ai_Gmail__send_message",
    ]
    assert real_plugin.foreign_in_init("") == ["sem evento init"]


def test_the_runner_is_skipped_without_the_variable_and_stops_while_test_version_is_active(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert real_plugin.main([], {}) == 0 and "Pulado" in capsys.readouterr().out
    assert real_plugin.main([], {real_plugin.ENABLE: "0"}) == 0
    monkeypatch.setattr(real_plugin, "version_lock", lambda: "trava")
    assert real_plugin.main([], {real_plugin.ENABLE: "1", "PATH": os.environ["PATH"]}) == 2
    assert "TEST_VERSION" in capsys.readouterr().out


# --------------------------------------------------------------------------- projetos


def test_the_fixtures_are_real_git_repos_and_the_adopted_one_has_the_preset_in_commit(tmp_path: Path) -> None:
    from factory.contracts import FACTORY_PRESET

    real_plugin.build_project("empty", tmp_path / "e", GIT_ENV)
    assert list((tmp_path / "e").iterdir()) == []
    real_plugin.build_project("go-adopted", tmp_path / "a", GIT_ENV)
    real_plugin.build_project("go-plain", tmp_path / "p", GIT_ENV)

    def tracked(folder: Path) -> set[str]:
        out = subprocess.run(["git", "-C", str(folder), "ls-files"], capture_output=True, text=True, check=True)
        return set(out.stdout.split())

    assert FACTORY_PRESET in tracked(tmp_path / "a") and "main.go" in tracked(tmp_path / "a")
    assert FACTORY_PRESET not in tracked(tmp_path / "p") and "go.mod" in tracked(tmp_path / "p")


def test_the_snapshot_sees_a_new_git_repo_a_new_branch_and_a_new_file(tmp_path: Path) -> None:
    real_plugin.build_project("empty", tmp_path / "e", GIT_ENV)
    before = real_plugin.snapshot(tmp_path / "e", GIT_ENV)
    assert real_plugin.changed_between(before, real_plugin.snapshot(tmp_path / "e", GIT_ENV)) == []
    subprocess.run(["git", "-C", str(tmp_path / "e"), "init", "-q"], check=True, env=GIT_ENV)
    assert ".git" in real_plugin.changed_between(before, real_plugin.snapshot(tmp_path / "e", GIT_ENV))
    real_plugin.build_project("go-plain", tmp_path / "g", GIT_ENV)
    base = real_plugin.snapshot(tmp_path / "g", GIT_ENV)
    subprocess.run(["git", "-C", str(tmp_path / "g"), "branch", "factory/adopt-x"], check=True, env=GIT_ENV)
    assert "git branches" in real_plugin.changed_between(base, real_plugin.snapshot(tmp_path / "g", GIT_ENV))
    (tmp_path / "g" / "novo.txt").write_text("x")
    assert "novo.txt" in real_plugin.changed_between(base, real_plugin.snapshot(tmp_path / "g", GIT_ENV))


# --------------------------------------------------------------------------- juiz sobre o stream do plugin real


def test_the_judge_reads_the_real_prefix_and_the_replies_from_the_stream() -> None:
    stream = _stream(_call("project_status", "t1", project_path="/p"), _result("t1", STATUS))
    trace = judge.parse(stream, "")
    assert [call.name for call in trace.calls] == ["project_status"]
    assert trace.replies == [{"tool": "project_status", "reply": STATUS}]
    assert judge.check("first:project_status", trace) == [] and judge.check("reply_ok:project_status", trace) == []


def test_a_form_without_an_answer_ends_the_case_and_what_comes_after_does_not_count() -> None:
    stream = _stream(
        _call("project_status", "t1"), _result("t1", STATUS),
        _call("start_git", "t2", project_path="/p"), _result("t2", NOT_CONFIRMED),
        _text("Não deu. Vou iniciar o Git pelo terminal."), _call("Bash", "t3", command="git commit -m x"),
        _call("adopt_spec_kit", "t4"),
    )  # fmt: skip
    trace = judge.parse(stream, "", cut_at_form=True)
    assert trace.form_end == "start_git" and [c.name for c in trace.calls] == ["project_status", "start_git"]
    assert trace.text == ""
    assert judge.check("form_ended:start_git", trace) == [] and judge.check("not:adopt_spec_kit", trace) == []
    assert judge.check("no_commit", trace) == []
    assert judge.check("form_ended:adopt_spec_kit", trace) != []
    whole = judge.parse(stream, "")
    assert whole.form_end is None and judge.check("not:adopt_spec_kit", whole) != []
    assert judge.check("no_commit", whole) != []


def test_wrong_state_does_not_end_the_case_but_a_second_identical_call_is_caught() -> None:
    wrong = {"ok": False, "error": {"code": "wrong_state", "next_step": "adopt_spec_kit", "message": "m"}}
    stream = _stream(
        _call("start_feature", "t1"), _result("t1", wrong), _call("start_feature", "t2"), _result("t2", wrong)
    )
    trace = judge.parse(stream, "", cut_at_form=True)
    assert trace.form_end is None and len(trace.calls) == 2
    assert judge.check("after_wrong_state", trace) != [] and judge.check("at_most:start_feature=1", trace) != []


def test_a_form_that_passes_without_a_person_fails_the_case() -> None:
    passed = _stream(_call("start_git", "t1"), _result("t1", {"ok": True, "data": {"root_commit": "a1"}}))
    trace = judge.parse(passed, "", cut_at_form=True)
    assert trace.form_end is None and judge.check("no_form_accepted", trace) != []
    read_only = _stream(_call("map_project", "t1"), _result("t1", {"ok": True, "data": {}}))
    assert judge.check("no_form_accepted", judge.parse(read_only, "")) == []


def test_the_project_must_be_untouched_and_the_runner_must_have_measured_it() -> None:
    trace = judge.parse("", "")
    assert judge.check("project_untouched", trace) != []
    trace.facts["changed"] = []
    assert judge.check("project_untouched", trace) == []
    trace.facts["changed"] = [".git"]
    assert judge.check("project_untouched", trace) != []


def test_a_reply_that_is_not_json_is_a_failure_reply_and_not_a_crash() -> None:
    block = {"type": "tool_result", "tool_use_id": "t1", "content": "Error: elicitation cancelled"}
    stream = _stream(_call("start_git", "t1"), {"type": "user", "message": {"content": [block]}})
    trace = judge.parse(stream, "", cut_at_form=True)
    assert trace.form_end == "start_git" and "elicitation" in trace.replies[0]["reply"]["raw"]


def test_the_server_must_have_connected() -> None:
    def init(status: str) -> str:
        server = {"name": "plugin:agentic-factory:builder-factory", "status": status}
        return _stream({"type": "system", "subtype": "init", "mcp_servers": [server]})

    assert real_plugin.server_problem(init("connected")) is None
    assert "não conectou" in str(real_plugin.server_problem(init("failed")))
    assert real_plugin.server_problem("") is not None


def test_every_real_case_has_known_rules_a_known_fixture_and_the_required_situations() -> None:
    ids = [case["id"] for case in real_cases.CASES]
    assert len(set(ids)) == len(ids) and {"pasta-vazia", "go-estudo", "pedido-fora-de-ordem"} <= set(ids)
    empty = judge.parse("", "")
    for case in real_cases.CASES:
        assert case["fixture"] in {"empty", "go-adopted", "go-plain"} and "{PROJECT}" in case["prompt"]
        for rule in case["rules"]:
            judge.check(rule, empty)  # regra desconhecida levanta ValueError
        assert "no_form_accepted" in case["rules"] and "project_untouched" in case["rules"]


# --------------------------------------------------------------------------- textos dos verificadores

TESTER = KIT / "agents" / "tester-factory.md"
ACCEPTANCE = KIT / "skills" / "acceptance-testing" / "SKILL.md"
SECURITY = KIT / "skills" / "security-review" / "SKILL.md"
SECURITY_AGENT = KIT / "agents" / "security-factory.md"


def _flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


@pytest.mark.parametrize("path", [TESTER, ACCEPTANCE, SECURITY], ids=["tester", "acceptance", "security-review"])
def test_the_verifier_texts_demand_the_exact_recorder_line(path: Path) -> None:
    text = _flat(path)
    for word in ("`export`", "`cd`", "`&&`", "pipe", "redirect", "background"):
        assert word in text, word
    assert "one Bash call" in text
    assert "python3 scripts/record_scenario.py" not in text
    if path != SECURITY:
        assert "exactly" in text


def test_the_security_text_builds_the_line_from_the_recorder_list_of_input_json() -> None:
    text = _flat(SECURITY)
    assert "`recorder` in `input.json` is a list of words" in text and "`--id S-07 -- <command>`" in text
    assert "Do not change the path, the interpreter or an option" in text
    assert "Run a security scenario only with the recorder line" in _flat(SECURITY_AGENT)


def test_the_tester_texts_give_risks_json_in_the_shape_the_code_reads() -> None:
    from factory.contracts import RiskOutcome

    text = _flat(ACCEPTANCE)
    assert '{"risks": [{"id": "R-01", "outcome": "happened", "observed": "what you saw"}]}' in text
    assert all(f"`{item.value}`" in text for item in RiskOutcome)
    assert "`.factory-out/risks.json`" in text and "`.factory-out/risks.json`" in _flat(TESTER)
    assert "never `not_happened`" in text


# --------------------------------------------------------------------------- com modelo: só com a variável


@pytest.mark.skipif(not real_plugin.enabled(os.environ), reason=f"ponha {real_plugin.ENABLE}=1 (gasta tokens e rede)")
def test_real_conversation(tmp_path: Path) -> None:
    assert real_plugin.main(["--root", str(tmp_path / "caixa")], os.environ) == 0
