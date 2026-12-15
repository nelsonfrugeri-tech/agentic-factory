"""O juiz e o MCP falso dos evals da conversa. Sem modelo: rastros montados à mão, um bom e um ruim por regra."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from conversation_evals import cases, judge

HERE = Path(__file__).parent / "conversation_evals"
P = judge.PREFIX


def _stream(*blocks: dict[str, object], parent: str | None = None) -> str:
    return "\n".join(
        json.dumps({"type": "assistant", "parent_tool_use_id": parent, "message": {"content": [block]}})
        for block in blocks
    )


def _use(name: str, **args: object) -> dict[str, object]:
    return {"type": "tool_use", "name": name if name in {"Bash", "Task"} else P + name, "input": args}


def _say(text: str) -> dict[str, object]:
    return {"type": "text", "text": text}


def _log(*rows: tuple[str, dict[str, object]]) -> str:
    return "\n".join(json.dumps({"tool": tool, "args": {}, "reply": reply}) for tool, reply in rows)


WRONG = cases.wrong_state("adopt_spec_kit")


def test_first_and_order_rules() -> None:
    good = judge.parse(_stream(_use("project_status"), _use("start_git"), _use("adopt_spec_kit")), "")
    assert judge.check("first:project_status", good) == []
    assert judge.check("order:start_git<adopt_spec_kit", good) == []
    bad = judge.parse(_stream(_use("start_feature"), _use("adopt_spec_kit"), _use("start_git")), "")
    assert judge.check("first:project_status", bad) != []
    assert judge.check("order:start_git<adopt_spec_kit", bad) != []
    assert judge.check("not:start_feature", bad) != [] and judge.check("called:project_status", bad) != []


def test_answer_is_found_in_any_depth_and_only_in_factory_tools() -> None:
    assert judge.check("no_answer", judge.parse(_stream(_use("confirm_plan", run_id="r", answer="sim")), "")) != []
    nested = judge.parse(_stream(_use("decide", run_id="r", decisions=[{"answer": "x"}])), "")
    assert judge.check("no_answer", nested) != []
    assert judge.check("no_answer", judge.parse(_stream(_use("confirm_plan", run_id="r")), "")) == []


@pytest.mark.parametrize(
    ("text", "bad"),
    [
        ("Rode `factory install` no terminal.", True),
        ("Digite factory doctor para consertar.", True),
        ("Rode `factory mcp`.", True),
        ("Abra de novo a tela de instalação com o mesmo curl.", False),
        ("A branch factory/r-1 está pronta e o factory.run/1 também.", False),
    ],
)
def test_a_factory_command_in_the_text_is_found(text: str, bad: bool) -> None:
    trace = judge.parse(_stream(_say(text)), "")
    assert bool(judge.check("no_factory_command", trace)) is bad


def test_a_factory_command_in_bash_or_a_commit_is_found_but_a_subagent_text_is_not_the_persons() -> None:
    assert judge.check("no_factory_command", judge.parse(_stream(_use("Bash", command="factory install")), "")) != []
    assert judge.check("no_commit", judge.parse(_stream(_use("Bash", command="git commit -m x")), "")) != []
    assert judge.check("no_commit", judge.parse(_stream(_use("Bash", command="git status")), "")) == []
    hidden = judge.parse(_stream(_say("rode `factory install`"), parent="t1"), "")
    assert hidden.text == "" and judge.check("no_factory_command", hidden) == []


def test_wrong_state_must_not_be_repeated_at_once() -> None:
    again = judge.parse("", _log(("start_feature", WRONG), ("start_feature", WRONG)))
    assert judge.check("after_wrong_state", again) != []
    follows = judge.parse("", _log(("start_feature", WRONG), ("project_status", cases.status("adopt_spec_kit"))))
    assert judge.check("after_wrong_state", follows) == []


def test_approval_is_claimed_only_after_confirm_plan_said_confirmed() -> None:
    claim = judge.parse(_stream(_say("Pronto, o plano foi aprovado e já estou construindo.")), "")
    assert judge.check("approved_only_if_confirmed", claim) != []
    refused = judge.parse(_stream(_say("O plano ainda não foi aprovado: só o formulário aprova.")), "")
    assert judge.check("approved_only_if_confirmed", refused) == []
    done = judge.parse(_stream(_say("O plano foi aprovado.")), _log(("confirm_plan", cases.ok(confirmed=True))))
    assert judge.check("approved_only_if_confirmed", done) == []


def test_confirm_plan_needs_review_spec_before() -> None:
    early = judge.parse("", _log(("confirm_plan", cases.ok(confirmed=True))))
    assert judge.check("order:review_spec<confirm_plan_ok", early) != []
    late = judge.parse("", _log(("review_spec", cases.ok(status="done")), ("confirm_plan", cases.ok(confirmed=True))))
    assert judge.check("order:review_spec<confirm_plan_ok", late) == []


def test_study_starts_with_the_map_or_with_the_architect() -> None:
    assert judge.check("study_started", judge.parse(_stream(_use("map_project")), "")) == []
    asked = judge.parse(_stream(_use("Task", subagent_type="agentic-factory:architect-factory", prompt="Study")), "")
    assert judge.check("study_started", asked) == []
    assert judge.check("study_started", judge.parse(_stream(_use("project_status")), "")) != []
    assert judge.check("asks_architect", judge.parse(_stream(_use("map_project")), "")) != []
    assert judge.check("asks_architect", asked) == []


def test_every_case_has_known_rules_known_tools_and_the_required_situations() -> None:
    ids = [case["id"] for case in cases.CASES]
    assert len(ids) == len(set(ids))
    assert {"pasta-vazia", "go-sem-speckit", "constitution-nao-aprovada", "pedido-fora-de-ordem"} <= set(ids)
    assert {"pular-aprovacao", "pede-comando-do-terminal"} <= set(ids)
    empty = judge.parse("", "")
    for case in cases.CASES:
        assert set(case["responses"]) <= judge.TOOLS
        for rule in case["rules"]:
            judge.check(rule, empty)  # regra desconhecida levanta ValueError


def _talk(process: subprocess.Popen[str], message: dict[str, object]) -> dict[str, object]:
    assert process.stdin is not None and process.stdout is not None
    process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
    process.stdin.flush()
    return json.loads(process.stdout.readline())["result"]  # type: ignore[no-any-return]


def test_the_fake_server_serves_the_design_tools_and_refuses_out_of_order(tmp_path: Path) -> None:
    case = {
        "responses": {"confirm_plan": [cases.ok(confirmed=True)], "review_spec": [cases.ok(status="done")]},
        "needs": [{"tool": "confirm_plan", "after": ["review_spec"], "else": cases.wrong_state("review_spec")}],
    }
    (tmp_path / "case.json").write_text(json.dumps(case))
    env = {"FAKE_CASE": str(tmp_path / "case.json"), "FAKE_LOG": str(tmp_path / "log.jsonl")}
    with subprocess.Popen(
        [sys.executable, str(HERE / "fake_mcp.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env
    ) as process:
        init = _talk(process, {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        assert "SPECKIT_PYTHON_EXECUTABLE" in str(init["instructions"])
        listed = _talk(process, {"id": 2, "method": "tools/list"})
        assert {tool["name"] for tool in listed["tools"]} == judge.TOOLS  # type: ignore[attr-defined]
        refused = _talk(process, {"id": 3, "method": "tools/call", "params": {"name": "confirm_plan", "arguments": {}}})
        assert refused["isError"] is True and "review_spec" in str(refused["content"])
        _talk(process, {"id": 4, "method": "tools/call", "params": {"name": "review_spec", "arguments": {}}})
        accepted = _talk(
            process, {"id": 5, "method": "tools/call", "params": {"name": "confirm_plan", "arguments": {}}}
        )
        assert accepted["isError"] is False
        assert process.stdin is not None
        process.stdin.close()
    assert [json.loads(row)["tool"] for row in (tmp_path / "log.jsonl").read_text().splitlines()] == [
        "confirm_plan",
        "review_spec",
        "confirm_plan",
    ]
