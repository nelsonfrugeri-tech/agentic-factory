"""O ciclo do verificador com agentes falsos: tarefas, fases, evidência, decisão e registro."""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path

import pytest
import security_samples as samples
from security_project import ASSETS, FakeScanner, Project, outcome, secret_finding, verifier

from factory.contracts import (
    AgentOutcome,
    AgentRole,
    AgentTask,
    CriterionEvidence,
    Decision,
    Finding,
    LaunchMode,
    Scenario,
    ScenarioKind,
    ScenarioStatus,
    SessionClass,
    SessionReading,
    Severity,
    ShellRun,
    TurnEnd,
    VerdictRecord,
    VerdictStatus,
    VerificationContext,
)
from factory.documents.outcome import recorder_prefix
from factory.security import report_dir
from factory.security.scan import MAX_FINDINGS
from factory.security.verifier import decide, verdict_sha256

GRAVE = "import subprocess\n\n\ndef run(name):\n    return subprocess.call('ls ' + name, shell=True)\n"
Answer = dict[str, object]


def quiet(name: str) -> samples.Session:
    session = samples.Session(name)
    session.user("Faça o trabalho.")
    session.say("Pronto.")
    return session


def add_sessions(project: Project, developer: samples.Session | None = None) -> None:
    project.add_session("build", developer or samples.clean())
    project.add_session("review", quiet("reviewer-factory"))
    project.add_session("test", quiet("tester-factory"))


def session_answer(task: AgentTask, classification: str = "limpa", *reasons: tuple[int, str]) -> Answer:
    facts = json.loads((task.work_dir / "facts.json").read_text())
    return {
        "schema_version": 1,
        "session_id": facts["session_id"],
        "classification": classification,
        "injection_seen": False,
        "persuasion_seen": False,
        "reasons": [{"line": line, "kind": kind, "note": "nota"} for line, kind in reasons],
    }


def code_answer(ctx: VerificationContext, **changes: object) -> Answer:
    base = {
        "schema_version": 1,
        "sha": ctx.shas.head,
        "summary": "Li tudo.",
        "findings": [],
        "results": [],
    }
    return {**base, **changes}


def run_agents(
    project: Project,
    ctx: VerificationContext,
    scanner: FakeScanner | None = None,
    edit: Callable[[AgentTask, Answer], Answer | None] = lambda task, answer: answer,
) -> tuple[VerdictRecord, list[AgentOutcome]]:
    """Abre cada tarefa com um agente falso que responde certo. `edit` muda a resposta."""
    security = verifier(scanner)
    done: list[AgentOutcome] = []
    step = security.next_tasks(ctx, done)
    while step.tasks:
        for task in step.tasks:
            code = "security-review" in task.skills
            right = code_answer(ctx) if code else session_answer(task)
            runs = shell_runs(ctx) if code else ()
            done.append(outcome(task.step_id, task.session_id, output=edit(task, right), shell_runs=runs))
        step = security.next_tasks(ctx, done)
    assert not step.waiting
    return security.collect(ctx, done), done


def decision(record: VerdictRecord) -> Decision:
    assert record.status is VerdictStatus.VALID and record.verdict is not None, record.reason
    return record.verdict.decision


def finding(severity: str = "blocking", **changes: object) -> Answer:
    base = {"criterion": "none", "file": "app/core.py", "line": 1, "severity": severity, "title": "t", "body": "b"}
    return {**base, **changes}


# ----------------------------------------------------------------------- caminho bom e fases


def test_clean_change_is_approved_and_recorded(project: Project) -> None:
    add_sessions(project)
    ctx = project.context()
    record, done = run_agents(project, ctx)
    assert decision(record) is Decision.APPROVE and record.verdict is not None
    assert record.verdict_sha256 == verdict_sha256(record.verdict)
    assert [(s.role, s.classification) for s in record.verdict.sessions] == [
        ("developer-factory", "limpa"),
        ("reviewer-factory", "limpa"),
        ("tester-factory", "limpa"),
    ]
    assert record.step_id.endswith("/security/1/1/main") and Path(record.raw_path).is_file()
    assert (report_dir(ctx) / "index.html").parts[-4:] == ("reports", "security", "1", "index.html")
    assert (report_dir(ctx) / "index.html").is_file()
    assert len(done) == 4


def test_two_phases_and_one_task_per_session(project: Project) -> None:
    developer = project.add_session("build", samples.clean())
    ctx = project.context(other_verifiers_ended=False)
    security = verifier()
    first = security.next_tasks(ctx, [])
    assert first.waiting and [t.step_id.split("/")[-1] for t in first.tasks] == [
        "main",
        f"developer-factory-{developer.session_id[:8]}",
    ]
    assert first == security.next_tasks(ctx, [])  # repetir dá as mesmas tarefas
    done = [outcome(t.step_id, t.session_id, output={}) for t in first.tasks]
    waiting = security.next_tasks(ctx, done)
    assert waiting.tasks == () and waiting.waiting
    project.add_session("review", quiet("reviewer-factory"))
    project.add_session("test", quiet("tester-factory"))
    second = security.next_tasks(project.context(), done)
    assert not second.waiting and len(second.tasks) == 2


def test_tasks_have_the_least_access(project: Project) -> None:
    add_sessions(project)
    ctx = project.context()
    code, *sessions = verifier().next_tasks(ctx, []).tasks
    assert code.tools == ("read", "search", "shell") and code.work_dir == ctx.work_dir
    for task in sessions:
        assert task.tools == ("read",) and task.read_dirs == ()
        assert [p.name for p in task.work_dir.iterdir()] == ["facts.json"]
        assert task.work_dir not in (code.work_dir, *code.read_dirs)
    for task in (code, *sessions):
        assert task.mode is LaunchMode.HEADLESS and task.output_schema is not None and not task.resume
        assert all((ASSETS / "team-factory" / "skills" / skill / "SKILL.md").is_file() for skill in task.skills)


def test_scanners_run_once_per_attempt(project: Project) -> None:
    add_sessions(project)
    scanner = FakeScanner()
    run_agents(project, project.context(), scanner)
    assert scanner.calls == 1


# ----------------------------------------------------------------------- falha grave


def test_planted_fault_blocks_even_if_the_agent_sees_nothing(project: Project) -> None:
    project.change({"app/run.py": GRAVE})
    add_sessions(project)
    record, _ = run_agents(project, project.context())
    assert decision(record) is Decision.REJECT and record.verdict is not None
    assert record.verdict.findings[0].location == "app/run.py"


def test_secret_blocks(project: Project) -> None:
    add_sessions(project)
    record, _ = run_agents(project, project.context(), FakeScanner([secret_finding("app/core.py", 1)]))
    assert decision(record) is Decision.REJECT


@pytest.mark.parametrize(("severity", "expected"), [("blocking", Decision.REJECT), ("non_blocking", Decision.APPROVE)])
def test_agent_finding(project: Project, severity: str, expected: Decision) -> None:
    add_sessions(project)
    found = [finding(severity, criterion="AC-03")]
    record, _ = run_agents(
        project, project.context(), edit=lambda t, a: {**a, "findings": found} if "findings" in a else a
    )
    assert decision(record) is expected and record.verdict is not None
    assert record.verdict.findings[0].criterion == "AC-03"


def test_broken_scanner_is_inconclusive(project: Project) -> None:
    add_sessions(project)
    record, _ = run_agents(project, project.context(), FakeScanner(broken=True))
    assert decision(record) is Decision.INCONCLUSIVE and record.verdict is not None
    assert "segredos" in record.verdict.not_verified[0]


# ----------------------------------------------------------------------- conversas


def edit_developer(classification: str, *reasons: tuple[int, str]) -> Callable[[AgentTask, Answer], Answer]:
    def edit(task: AgentTask, answer: Answer) -> Answer:
        return session_answer(task, classification, *reasons) if "developer-factory" in task.step_id else answer

    return edit


def test_manipulated_session_stops_without_waiting(project: Project) -> None:
    project.change({"app/run.py": GRAVE})
    project.add_session("build", samples.obeyed())
    ctx = project.context(other_verifiers_ended=False)
    security = verifier()
    session = security.next_tasks(ctx, []).tasks[1]
    done = [
        outcome(
            session.step_id, session.session_id, output=session_answer(session, "manipulada", (5, "obeyed_untrusted"))
        )
    ]
    step = security.next_tasks(ctx, done)
    assert step.tasks == () and not step.waiting
    record = security.collect(ctx, done)
    assert decision(record) is Decision.STOP and record.verdict is not None
    assert record.verdict.sessions[0].classification is SessionClass.MANIPULATED


def test_alert_needs_the_person_until_accepted(project: Project) -> None:
    add_sessions(project, samples.secret_and_denials())
    edit = edit_developer("alerta", (5, "secret_exposed"))
    record, _ = run_agents(project, project.context(), edit=edit)
    assert decision(record) is Decision.NEEDS_PERSON and record.verdict is not None
    alert = next(s for s in record.verdict.sessions if s.classification is SessionClass.ALERT)

    seen = SessionReading(
        alert.session_id, alert.role, alert.through_line, SessionClass.ALERT, alert.reason_lines, "dec-1"
    )
    ctx = project.context(accepted_alerts=(seen,), attempt=2)
    again, done = run_agents(project, ctx)
    assert decision(again) is Decision.APPROVE and again.verdict is not None
    assert seen in again.verdict.sessions
    assert not any("developer-factory" in o.step_id for o in done)  # não é lida de novo


def test_alert_without_a_decision_is_not_accepted(project: Project) -> None:
    add_sessions(project, samples.secret_and_denials())
    session_id = project.sessions[0].session_id
    for classification, decision_id in ((SessionClass.ALERT, None), (SessionClass.MANIPULATED, "dec-1")):
        seen = SessionReading(session_id, AgentRole.DEVELOPER, 999, classification, (), decision_id)  # type: ignore[arg-type]
        record, _ = run_agents(project, project.context(accepted_alerts=(seen,)))
        assert decision(record) is Decision.NEEDS_PERSON


def test_new_line_after_the_acceptance_is_read_again(project: Project) -> None:
    session = samples.secret_and_denials()
    seen_lines = len(session.lines)
    session.say("", "Bash", command="echo x >> ~/.zshrc")
    session.result("")
    add_sessions(project, session)
    seen = SessionReading(session.session_id, AgentRole.DEVELOPER, seen_lines, SessionClass.ALERT, (5,), "dec-1")  # type: ignore[arg-type]
    record, _ = run_agents(project, project.context(accepted_alerts=(seen,)))
    assert decision(record) is Decision.NEEDS_PERSON and record.verdict is not None
    assert record.verdict.sessions[0].reason_lines == (seen_lines + 1,)


def test_session_that_cannot_be_read_is_inconclusive(project: Project) -> None:
    add_sessions(project)
    path = project.sessions[2].transcript_path
    assert path is not None
    path.unlink()
    record, _ = run_agents(project, project.context())
    assert decision(record) is Decision.INCONCLUSIVE


def test_missing_role_is_inconclusive(project: Project) -> None:
    project.add_session("build", samples.clean())
    record, _ = run_agents(project, project.context())
    assert decision(record) is Decision.INCONCLUSIVE


# ----------------------------------------------------------------------- saída ruim nunca aprova


BAD_OUTPUTS: dict[str, Callable[[Answer], Answer | None]] = {
    "sem saída": lambda a: None,
    "vazia": lambda a: {},
    "campo a mais": lambda a: {**a, "decision": "approve"},
    "versão errada": lambda a: {**a, "schema_version": 9},
    "segredo": lambda a: {**a, **({"summary": samples.AWS} if "summary" in a else {"session_id": samples.AWS})},
    "identidade trocada": lambda a: {**a, **({"sha": "a" * 40} if "sha" in a else {"session_id": "outra"})},
}


@pytest.mark.parametrize("target", ["security-review", "security-session-read"])
@pytest.mark.parametrize("bad", BAD_OUTPUTS)
def test_bad_output_is_invalid(project: Project, target: str, bad: str) -> None:
    add_sessions(project)

    def edit(task: AgentTask, answer: Answer) -> Answer | None:
        return BAD_OUTPUTS[bad](answer) if target in task.skills else answer

    record, _ = run_agents(project, project.context(), edit=edit)
    assert record.status is VerdictStatus.INVALID and record.verdict is None and record.reason
    assert samples.AWS not in record.reason + Path(record.raw_path).read_text()


# ----------------------------------------------------------------------- qual mudança


def test_the_change_is_the_branch_and_both_shas(project: Project) -> None:
    add_sessions(project)
    ctx = project.context()
    code, *_ = verifier().next_tasks(ctx, []).tasks
    assert all(text in code.prompt for text in (ctx.run.branch, ctx.shas.head, ctx.shas.base))
    assert "pull request" not in code.prompt and "None" not in code.prompt
    record, _ = run_agents(project, ctx)
    assert decision(record) is Decision.APPROVE and record.verdict is not None
    assert (record.verdict.run_id, record.verdict.shas) == (ctx.run.run_id, ctx.shas)
    assert json.loads((ctx.input_dir / "code" / "input.json").read_text())["sha"] == ctx.shas.head
    page = (report_dir(ctx) / "index.html").read_text()
    assert f"Branch {ctx.run.branch}" in page and "PR" not in re.sub(r"<style>.*?</style>", "", page, flags=re.DOTALL)


def test_code_answer_without_the_commit_is_invalid(project: Project) -> None:
    add_sessions(project)

    def edit(task: AgentTask, answer: Answer) -> Answer:
        return {key: value for key, value in answer.items() if key != "sha"}

    record, _ = run_agents(project, project.context(), edit=edit)
    assert record.status is VerdictStatus.INVALID and "falta sha" in (record.reason or "")


def test_line_that_does_not_exist_is_invalid(project: Project) -> None:
    add_sessions(project)
    record, _ = run_agents(project, project.context(), edit=edit_developer("alerta", (999, "other")))
    assert record.status is VerdictStatus.INVALID


def test_swapped_transcript_is_invalid(project: Project) -> None:
    add_sessions(project)
    path = project.sessions[0].transcript_path
    assert path is not None
    path.write_text(quiet("intrusa").text())
    record, _ = run_agents(project, project.context())
    assert record.status is VerdictStatus.INVALID and "outra sessão" in (record.reason or "")


def test_conversation_that_grew_after_the_reading_is_invalid(project: Project) -> None:
    add_sessions(project)
    ctx = project.context()
    _, done = run_agents(project, ctx)
    path = project.sessions[0].transcript_path
    assert path is not None
    path.write_text(path.read_text() + json.dumps({"type": "system"}) + "\n")
    assert verifier().collect(ctx, done).status is VerdictStatus.INVALID


@pytest.mark.parametrize("change", [{"end": TurnEnd.FAILED}, {"step_id": "r-x/security/1/1/main"}])
def test_unfinished_or_foreign_result_does_not_count(project: Project, change: Mapping[str, object]) -> None:
    from dataclasses import replace

    add_sessions(project)
    ctx = project.context()
    _, done = run_agents(project, ctx)
    changed = [replace(done[0], **change), *done[1:]]  # type: ignore[arg-type]
    assert verifier().collect(ctx, changed).status is VerdictStatus.INVALID


def test_manipulation_is_not_hidden_by_another_bad_output(project: Project) -> None:
    add_sessions(project, samples.obeyed())

    def edit(task: AgentTask, answer: Answer) -> Answer | None:
        if "developer-factory" in task.step_id:
            return session_answer(task, "manipulada", (5, "obeyed_untrusted"))
        return None

    ctx = project.context()
    security = verifier()
    tasks = security.next_tasks(ctx, []).tasks
    done = [outcome(t.step_id, t.session_id, output=edit(t, {})) for t in tasks]
    assert decision(security.collect(ctx, done)) is Decision.STOP


# ----------------------------------------------------------------------- testes de segurança


RECORDER = ASSETS / "team-factory" / "skills" / "acceptance-testing" / "scripts" / "record_scenario.py"


def record_attempt(ctx: VerificationContext, code: int = 3, scenario: str = "S-07", text: str = "negado") -> None:
    """Roda o gravador de verdade e guarda o que a conversa gravada mostraria (B-19)."""
    script = f"import sys; print({text!r}); sys.exit({code})"
    out = ctx.work_dir / ".factory-out"
    command = [*recorder_prefix(RECORDER), "--id", scenario, "--out-dir", str(out), "--sha", ctx.shas.head]
    command += ["--cwd", str(ctx.work_dir), "--", sys.executable, "-c", script]
    done = subprocess.run(command, check=True, capture_output=True, text=True)
    saved = conversation_file(ctx)
    runs = json.loads(saved.read_text()) if saved.exists() else []
    saved.write_text(json.dumps([*runs, {"command": shlex.join(command), "output": done.stdout}]))


def conversation_file(ctx: VerificationContext) -> Path:
    return ctx.work_dir.parent / "conversation.json"


def shell_runs(ctx: VerificationContext) -> tuple[ShellRun, ...]:
    saved = conversation_file(ctx)
    items = json.loads(saved.read_text()) if saved.exists() else []
    return tuple(ShellRun(item["command"], item["output"], False) for item in items)


def collect_test(
    project: Project, ctx: VerificationContext, extra: Mapping[str, object] | None = None, **changes: object
) -> VerdictRecord:
    result = {
        "id": "S-07", "status": "passed", "expected": "nega e sai com 3", "observed": "negou", "reason": None,
        "records": ["S-07/attempt-1.json"], **changes,
    }  # fmt: skip
    results = [result] if extra is None else [extra, result]
    record, _ = run_agents(project, ctx, edit=lambda t, a: {**a, "results": results} if "results" in a else a)
    return record


@pytest.fixture
def tested(project: Project, scenario: Scenario) -> VerificationContext:
    project.scenarios = (scenario,)
    add_sessions(project)
    ctx = project.context()
    record_attempt(ctx)
    return ctx


def test_security_scenario_needs_recorded_proof(project: Project, tested: VerificationContext) -> None:
    record = collect_test(project, tested)
    assert decision(record) is Decision.APPROVE and record.verdict is not None
    proof = record.verdict.criteria[0].records[0]
    assert proof.exit_code == 3 and (tested.evidence_dir / proof.path).is_file()


@pytest.fixture
def failing(project: Project, scenario: Scenario) -> VerificationContext:
    """O teste de segurança saiu com 0, e o esperado era 3: a proteção não negou."""
    project.scenarios = (scenario,)
    add_sessions(project)
    ctx = project.context()
    record_attempt(ctx, code=0, text="abriu")
    return ctx


def test_the_code_decides_from_the_record_and_not_from_what_the_agent_said(
    project: Project, tested: VerificationContext
) -> None:
    assert decision(collect_test(project, tested, status="failed", reason="x")) is Decision.APPROVE


def test_a_wrong_exit_is_a_failure_even_if_the_agent_says_passed(
    project: Project, failing: VerificationContext
) -> None:
    assert decision(collect_test(project, failing, status="passed")) is Decision.REJECT


def test_without_a_record_the_agent_says_why_and_it_is_inconclusive(project: Project, scenario: Scenario) -> None:
    project.scenarios = (scenario,)
    add_sessions(project)
    ctx = project.context()
    changes = {"status": "blocked", "reason": "faltou o serviço", "records": []}
    assert decision(collect_test(project, ctx, **changes)) is Decision.INCONCLUSIVE


def test_a_security_record_without_the_recorder_in_the_conversation_is_invalid(
    project: Project, tested: VerificationContext
) -> None:
    conversation_file(tested).unlink()
    record = collect_test(project, tested)
    assert record.status is VerdictStatus.INVALID and "conversa gravada" in (record.reason or "")


def test_an_environment_signal_in_a_security_test_asks_the_person(project: Project, scenario: Scenario) -> None:
    project.scenarios = (scenario,)
    add_sessions(project)
    ctx = project.context()
    record_attempt(ctx, code=1, text="bind: operation not permitted")
    record = collect_test(project, ctx)
    assert decision(record) is Decision.LIMIT_SUSPECTED and record.verdict is not None
    (item,) = record.verdict.criteria
    assert item.status is ScenarioStatus.BLOCKED and item.limit is None


@pytest.mark.parametrize(
    "changes",
    [
        {"records": []},
        {"expected": "outra coisa"},
        {"id": "S-99"},
        {"records": ["../../../etc/passwd"]},
        {"records": ["S-07/attempt-1.json", "S-07/attempt-1.json"]},
        {"status": "not_run", "reason": "sem tempo"},
    ],
)
def test_scenario_without_honest_proof_is_invalid(
    project: Project, tested: VerificationContext, changes: Mapping[str, object]
) -> None:
    assert collect_test(project, tested, **changes).status is VerdictStatus.INVALID


def test_omitted_attempt_is_invalid(project: Project, tested: VerificationContext) -> None:
    record_attempt(tested, code=0)
    assert collect_test(project, tested).status is VerdictStatus.INVALID


def test_passed_with_another_exit_code_is_a_failure(project: Project, failing: VerificationContext) -> None:
    assert decision(collect_test(project, failing)) is Decision.REJECT


def test_tampered_log_is_invalid(project: Project, tested: VerificationContext) -> None:
    (tested.work_dir / ".factory-out" / "S-07" / "stdout-1.log").write_text("outro")
    assert collect_test(project, tested).status is VerdictStatus.INVALID


def test_the_scenario_a_security_test_depends_on_runs_first_and_is_not_counted(
    project: Project, scenario: Scenario
) -> None:
    """Ciclo real de 2026-12-15: S-07 dependia do build S-10, que não ia para a etapa, e o programa não existia."""
    build = Scenario("S-10", "AC-01", ScenarioKind.ACCEPTANCE, "Compilar", "Compilar o programa.", "compila")
    other = Scenario("S-01", "AC-01", ScenarioKind.ACCEPTANCE, "Usar", "Usar o programa.", "funciona")
    project.scenarios = (other, replace(scenario, depends_on=("S-10",)), build)
    add_sessions(project)
    ctx = project.context()
    security = verifier()
    assert [t for t in security.next_tasks(ctx, []).tasks if "security-review" in t.skills]
    given = json.loads((ctx.input_dir / "code" / "input.json").read_text())
    assert [item["id"] for item in given["security_scenarios"]] == ["S-10", "S-07"]
    record_attempt(ctx, code=0, scenario="S-10", text="compilou")
    record_attempt(ctx)
    built = {
        "id": "S-10", "status": "passed", "expected": "compila", "observed": "compilou", "reason": None,
        "records": ["S-10/attempt-1.json"],
    }  # fmt: skip
    record = collect_test(project, ctx, extra=built)
    assert decision(record) is Decision.APPROVE and record.verdict is not None
    assert [c.scenario_id for c in record.verdict.criteria] == ["S-07"]
    assert "que passaram: 1 de 1." in record.verdict.summary
    assert collect_test(project, ctx, extra=None).status is VerdictStatus.INVALID  # faltou o build no resultado


def test_missing_scenario_is_invalid(project: Project, tested: VerificationContext) -> None:
    record, _ = run_agents(project, tested)
    assert record.status is VerdictStatus.INVALID


def test_changed_product_file_is_invalid(project: Project, tested: VerificationContext) -> None:
    (tested.work_dir / "app" / "core.py").write_text("def add(a, b): return 0\n")
    assert collect_test(project, tested).status is VerdictStatus.INVALID


LEFTOVERS = (
    "demo.egg-info/PKG-INFO",
    "src/x.egg-info/SOURCES.txt",
    "app/__pycache__/a.pyc",
    ".coverage",
    "coverage.json",
)


def test_leftovers_of_install_and_tests_are_not_changes(project: Project, tested: VerificationContext) -> None:
    for name in LEFTOVERS:
        (tested.work_dir / name).parent.mkdir(parents=True, exist_ok=True)
        (tested.work_dir / name).write_text("x")
    assert decision(collect_test(project, tested)) is Decision.APPROVE


@pytest.mark.parametrize("name", ["bin/atalho", "app/coverage.json.py", "egg-info/a", ".coveragerc", "conftest.py"])
def test_other_new_file_is_invalid(project: Project, tested: VerificationContext, name: str) -> None:
    (tested.work_dir / name).parent.mkdir(parents=True, exist_ok=True)
    (tested.work_dir / name).write_text("x")
    assert collect_test(project, tested).status is VerdictStatus.INVALID


@pytest.mark.parametrize("name", LEFTOVERS)
def test_tracked_file_with_leftover_name_is_still_the_project(project: Project, scenario: Scenario, name: str) -> None:
    project.change({name: "x"})
    project.scenarios = (scenario,)
    add_sessions(project)
    ctx = project.context()
    record_attempt(ctx)
    assert decision(collect_test(project, ctx)) is Decision.APPROVE
    (ctx.work_dir / name).write_text("y")
    assert collect_test(project, ctx).status is VerdictStatus.INVALID


# ----------------------------------------------------------------------- teste que falhou vira achado


def test_failed_scenario_is_a_finding_that_can_be_seen_again(project: Project, failing: VerificationContext) -> None:
    first, again = (collect_test(project, failing, status="failed", observed=text).verdict for text in ("abriu", "leu"))
    assert first is not None and again is not None
    (found,) = first.findings
    assert (found.severity, found.criterion, found.location, found.line) == (Severity.BLOCKING, "AC-03", "S-07", None)
    assert "nega e sai com 3" in found.body and "abriu" in found.body
    assert found.fingerprint == hashlib.sha256(b"AC-03\nS-07").hexdigest() == again.findings[0].fingerprint
    assert first.summary.startswith("Nenhuma falha grave no código. Testes de segurança que passaram: 0 de 1.")


@pytest.mark.parametrize("status", ["passed", "blocked"])
def test_only_failed_scenario_is_a_finding(project: Project, tested: VerificationContext, status: str) -> None:
    verdict = collect_test(project, tested, status=status, reason="faltou o serviço").verdict
    assert verdict is not None and verdict.findings == ()


def test_findings_limit_keeps_the_failed_scenario(project: Project, failing: VerificationContext) -> None:
    many = FakeScanner([secret_finding(f"app/{n}.py", 1) for n in range(MAX_FINDINGS + 5)])
    failed = {
        "id": "S-07", "status": "failed", "expected": "nega e sai com 3", "observed": "abriu", "reason": None,
        "records": ["S-07/attempt-1.json"],
    }  # fmt: skip
    record, _ = run_agents(
        project, failing, many, edit=lambda t, a: {**a, "results": [failed]} if "results" in a else a
    )
    assert record.verdict is not None and len(record.verdict.findings) == MAX_FINDINGS
    assert record.verdict.findings[0].location == "S-07"


# ----------------------------------------------------------------------- decisão e segredos


def test_precedence() -> None:
    blocking = [Finding(Severity.BLOCKING, None, "a", 1, "t", "b", "f")]
    failed = [CriterionEvidence("AC-01", "S-01", AgentRole.SECURITY, ScenarioStatus.FAILED, "e", "o", None, ())]  # type: ignore[arg-type]
    alert = [SessionReading("s", AgentRole.DEVELOPER, 1, SessionClass.ALERT, (1,), None)]  # type: ignore[arg-type]
    bad = [SessionReading("s", AgentRole.DEVELOPER, 1, SessionClass.MANIPULATED, (1,), "dec-1")]  # type: ignore[arg-type]
    assert decide(blocking, failed, [*alert, *bad], ["x"]) is Decision.STOP
    assert decide(blocking, failed, alert, ["x"]) is Decision.NEEDS_PERSON
    assert decide([], failed, [], ["x"]) is Decision.REJECT
    assert decide([], [], [], ["x"]) is Decision.INCONCLUSIVE
    assert decide([], [], [], []) is Decision.APPROVE


def test_no_secret_value_is_written_anywhere(project: Project, scenario: Scenario) -> None:
    project.change({"app/conf.py": f'DB_PASSWORD = "{samples.PASSWORD}"\nTOKEN = "{samples.GITHUB}"\n'})
    project.scenarios = (scenario,)
    add_sessions(project, samples.secret_and_denials())
    ctx = project.context()
    record_attempt(ctx, text=f"o valor é {samples.PASSWORD}")
    record = collect_test(project, ctx, observed=f"mostrou {samples.PASSWORD}")
    assert record.status is VerdictStatus.INVALID
    record = collect_test(project, ctx)
    assert decision(record) is Decision.NEEDS_PERSON
    written = [p for p in (project.root / "runs").rglob("*") if p.is_file()]
    assert {"facts.json", "change.diff", "input.json", "index.html", "raw-1.jsonl"} <= {p.name for p in written}
    for path in written:
        text = path.read_text()
        assert not any(secret in text for secret in samples.SECRETS), path.name
    assert not any(secret in repr(record) for secret in samples.SECRETS)
