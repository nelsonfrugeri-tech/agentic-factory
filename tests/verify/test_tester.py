"""TestVerifier: tarefa do tester-factory e conferência de `.factory-out/`."""

from __future__ import annotations

import hashlib
import json
import shlex
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from verify_support import (
    CMD_TEST,
    HEAD,
    OTHER,
    RUN_ID,
    SCENARIOS,
    FakeGit,
    FakeRedactor,
    OutWorld,
    World,
    result,
    write_attempt,
)

from factory.assets import assets_dir
from factory.contracts import (
    AgentRole,
    Decision,
    LaunchMode,
    PermanentError,
    ScenarioStatus,
    Severity,
    ShaPair,
    ShellRun,
    StepName,
    TurnEnd,
    VerdictRecord,
    VerdictStatus,
)
from factory.documents.outcome import recorder_prefix
from factory.verify import TestVerifier, verdict_sha256
from factory.verify.worktree import LocalGit

S1, S2 = SCENARIOS[0], SCENARIOS[1]


def verifier(redactor: FakeRedactor, git: Any = None) -> TestVerifier:
    return TestVerifier(assets_dir(), redactor, git or FakeGit())


def run(tw: OutWorld, redactor: FakeRedactor, git: Any = None, **changes: Any) -> VerdictRecord:
    outcome = tw.world.outcome(StepName.TEST, None, shell_runs=changes.pop("shell_runs", None) or tw.runs())
    ctx = tw.ctx(**changes)
    return verifier(redactor, git).collect(ctx, (outcome,))


def assert_invalid(record: VerdictRecord, *words: str) -> None:
    assert record.status is VerdictStatus.INVALID
    assert record.verdict is None and record.verdict_sha256 is None
    assert record.reason
    assert all(w in record.reason for w in words), record.reason


# --------------------------------------------------------------------------- next_tasks


def test_task_is_interactive_and_has_the_scenarios_and_the_sha(world: World, redactor: FakeRedactor) -> None:
    (task,) = verifier(redactor).next_tasks(world.ctx(), ()).tasks
    assert task.mode is LaunchMode.INTERACTIVE and task.role is AgentRole.TESTER
    assert task.output_schema is None
    assert task.tools == ("read", "search", "edit", "shell", "factory")
    assert task.skills == ("acceptance-testing",)
    recorder = assets_dir() / "team-factory/skills/acceptance-testing/scripts"
    assert task.read_dirs == (world.frozen, recorder)
    assert task.step_id == f"{RUN_ID}/test/1/1/main"
    assert HEAD in task.prompt and str(world.frozen / "scenarios.json") in task.prompt
    assert ".factory-out" in task.prompt and "acceptance" in task.prompt


def test_next_tasks_is_repeatable_and_empty_after_the_output(world: World, redactor: FakeRedactor) -> None:
    v = verifier(redactor)
    assert v.next_tasks(world.ctx(), ()) == v.next_tasks(world.ctx(), ())
    done = (world.outcome(StepName.TEST, None),)
    assert v.next_tasks(world.ctx(), done).tasks == ()


def test_attempt_two_gets_another_step_and_session(world: World, redactor: FakeRedactor) -> None:
    first = verifier(redactor).next_tasks(world.ctx(), ()).tasks[0]
    world.attempt = 2
    second = verifier(redactor).next_tasks(world.ctx(), ()).tasks[0]
    assert first.step_id != second.step_id and first.session_id != second.session_id


def test_missing_skill_is_an_error(world: World, redactor: FakeRedactor, tmp_path: Path) -> None:
    with pytest.raises(PermanentError):
        TestVerifier(tmp_path / "vazio", redactor).next_tasks(world.ctx(), ())


# --------------------------------------------------------------------------- collect: o que vale


def test_all_passed_approves_with_evidence_recomputed_by_code(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    tw = tester_world
    record = run(tw, redactor)
    assert record.status is VerdictStatus.VALID, record.reason
    v = record.verdict
    assert v.decision is Decision.APPROVE and v.kind is StepName.TEST and v.findings == ()
    assert [(c.criterion, c.scenario_id, c.producer, c.status) for c in v.criteria] == [
        ("AC-01", "S-01", AgentRole.TESTER, ScenarioStatus.PASSED),
        ("AC-02", "S-02", AgentRole.TESTER, ScenarioStatus.PASSED),
    ]
    first = v.criteria[0]
    assert first.expected == S1.expected and first.observed == "3 linhas, saída 0" and first.reason is None
    (rec,) = first.records
    copy = tw.world.evidence / "step-1" / "S-01/attempt-1.json"
    assert rec.path == "step-1/S-01/attempt-1.json"
    assert rec.sha256 == hashlib.sha256(copy.read_bytes()).hexdigest()
    assert (rec.sha, rec.command, rec.exit_code, rec.timed_out) == (HEAD, ("app", "runs"), 0, False)
    assert rec.started_at.isoformat() == "2026-12-12T14:05:00+00:00"
    assert rec.ended_at.microsecond == 200_000
    assert record.verdict_sha256 == verdict_sha256(v)
    assert v.summary == (
        "2 cenários de aceite: 2 passed, 0 failed, 0 blocked, 0 not_run. "
        "1 comandos confirmados: 1 passed, 0 failed, 0 blocked, 0 not_run."
    )
    (command,) = v.commands
    assert (command.scenario_id, command.producer, command.status) == ("CMD-test-1", None, ScenarioStatus.PASSED)
    assert v.not_verified == () and v.risks == ()


def test_the_copy_is_what_counts_not_the_live_worktree(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    tw = tester_world
    record = run(tw, redactor)
    shutil.rmtree(tw.out)  # o agente ainda vivo apaga depois da cópia
    first = record.verdict.criteria[0].records[0]
    assert hashlib.sha256((tw.world.evidence / first.path).read_bytes()).hexdigest() == first.sha256


def test_failed_scenario_rejects_with_a_blocking_finding_and_stable_fingerprint(
    tester_world: OutWorld, redactor: FakeRedactor
) -> None:
    tw = tester_world
    tw.report["results"][0] = result(
        "S-01", "failed", S1.expected, [write_attempt(tw.out, "S-01", 1, exit_code=1)], observed="2 linhas"
    )
    tw.report["results"][1] = result("S-02", "not_run", S2.expected, [], reason="S-01 falhou")
    shutil.rmtree(tw.out / "S-02")
    tw.save()
    record = run(tw, redactor)
    assert record.status is VerdictStatus.VALID, record.reason
    v = record.verdict
    assert v.decision is Decision.REJECT
    (finding,) = v.findings
    assert finding.severity is Severity.BLOCKING
    assert (finding.criterion, finding.location, finding.line) == ("AC-01", "S-01", None)
    assert finding.fingerprint == hashlib.sha256(b"AC-01\nS-01").hexdigest()
    assert "2 linhas" in finding.body and S1.expected in finding.body


def test_blocked_or_not_run_without_failed_is_inconclusive_and_reasons_go_to_not_verified(
    tester_world: OutWorld, redactor: FakeRedactor
) -> None:
    tw = tester_world
    tw.report["results"][1] = result(
        "S-02", "not_run", S2.expected, [], observed="não rodou", reason="S-01 depende de serviço"
    )
    tw.report["contract_gaps"] = ["comando start não encontrado"]
    shutil.rmtree(tw.out / "S-02")
    tw.save()
    v = run(tw, redactor).verdict
    assert v.decision is Decision.INCONCLUSIVE
    assert any("S-02" in line and "depende de serviço" in line for line in v.not_verified)
    assert "comando start não encontrado" in v.not_verified


def test_failed_wins_over_blocked(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    tw = tester_world
    tw.report["results"][0] = result("S-01", "failed", S1.expected, [write_attempt(tw.out, "S-01", 1, exit_code=3)])
    tw.report["results"][1] = result("S-02", "blocked", S2.expected, [], reason="sem serviço")
    shutil.rmtree(tw.out / "S-02")
    tw.save()
    assert run(tw, redactor).verdict.decision is Decision.REJECT


def test_only_acceptance_scenarios_count_and_the_security_one_is_ignored(
    tester_world: OutWorld, redactor: FakeRedactor
) -> None:
    tw = tester_world
    tw.report["results"].append(result("S-03", "not_run", SCENARIOS[2].expected, [], reason="é do security-factory"))
    tw.save()
    v = run(tw, redactor).verdict
    assert [c.scenario_id for c in v.criteria] == ["S-01", "S-02"]
    assert v.decision is Decision.APPROVE


def test_secrets_in_the_reported_text_are_redacted(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    tw = tester_world
    tw.report["results"][0]["observed"] = "vazou SECRET-abc123"
    tw.save()
    assert "SECRET" not in run(tw, redactor).verdict.criteria[0].observed


def test_worktree_check_ignores_the_evidence_folder_only(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    git = FakeGit()
    run(tester_world, redactor, git)
    assert git.ignored == [(tester_world.wt, [".factory-out"])]


# --------------------------------------------------------------------------- collect: o que nunca vale


def mutate_report(tw: OutWorld, how: str) -> None:
    r = tw.report
    if how == "sha":
        r["sha"] = OTHER
    elif how == "cenarios_trocados":
        r["scenarios_sha256"] = "0" * 64
    elif how == "cenario_ausente":
        r["results"].pop()
    elif how == "cenario_desconhecido":
        r["results"].append(result("S-99", "not_run", "x", [], reason="r"))
    elif how == "cenario_duplicado":
        r["results"].append(dict(r["results"][0]))
    elif how == "campo_extra":
        r["extra"] = 1
    elif how == "campo_extra_no_resultado":
        r["results"][0]["extra"] = 1
    elif how == "expected_alterado":
        r["results"][0]["expected"] = "mostra 2 runs"
    elif how == "status_desconhecido":
        r["results"][0]["status"] = "ok"
    elif how == "observed_vazio":
        r["results"][0]["observed"] = " "
    elif how == "blocked_sem_motivo":
        r["results"][1] = result("S-02", "blocked", S2.expected, [])
        shutil.rmtree(tw.out / "S-02")
    elif how == "passed_sem_registro":
        r["results"][0]["records"] = []
        shutil.rmtree(tw.out / "S-01")
    elif how == "not_run_com_registro":
        r["results"][1]["status"] = "not_run"
        r["results"][1]["reason"] = "x"
    elif how == "registro_de_outro_cenario":
        r["results"][0]["records"] = ["S-02/attempt-1.json"]
    elif how == "registro_repetido":
        r["results"][0]["records"] *= 2
    elif how == "caminho_fora":
        r["results"][0]["records"] = ["../S-01/attempt-1.json"]
    elif how == "passed_com_saida_errada":
        write_attempt(tw.out, "S-01", 1, exit_code=1)
    elif how == "passed_com_tempo_esgotado":
        write_attempt(tw.out, "S-01", 1, exit_code=0, timed_out=True)
    elif how == "passed_sem_comando_executado":
        write_attempt(tw.out, "S-01", 1, exit_code=None)
    elif how == "registro_de_outro_sha":
        write_attempt(tw.out, "S-01", 1, sha=OTHER)
    elif how == "dependencia_nao_passou":
        r["results"][0] = result("S-01", "failed", S1.expected, r["results"][0]["records"])
        write_attempt(tw.out, "S-01", 1, exit_code=1)
        r["results"][1]["status"] = "passed"
    elif how == "tentativa_omitida":
        write_attempt(tw.out, "S-01", 2, exit_code=1)
    elif how == "tentativa_apagada":
        write_attempt(tw.out, "S-01", 2, exit_code=0)
        write_attempt(tw.out, "S-01", 3, exit_code=0)
        r["results"][0]["records"] = ["S-01/attempt-1.json", "S-01/attempt-3.json"]
        (tw.out / "S-01/attempt-2.json").unlink()
    elif how == "hash_do_log_adulterado":
        (tw.out / "S-01/stdout-1.log").write_text("3 linhas\n")
    elif how == "registro_com_cenario_trocado":
        rec = json.loads((tw.out / "S-01/attempt-1.json").read_text())
        rec["scenario_id"] = "S-02"
        (tw.out / "S-01/attempt-1.json").write_text(json.dumps(rec))
    elif how == "log_apagado":
        (tw.out / "S-01/stderr-1.log").unlink()
    elif how == "registro_adulterado_so_o_tempo":
        rec = json.loads((tw.out / "S-01/attempt-1.json").read_text())
        rec["started_at"] = "2026-12-12T14:05:00.000"
        (tw.out / "S-01/attempt-1.json").write_text(json.dumps(rec))
    elif how == "artefato_adulterado":
        art = tw.out / "S-01/artifacts-1"
        art.mkdir()
        (art / "a.txt").write_text("a")
        rec = json.loads((tw.out / "S-01/attempt-1.json").read_text())
        rec["artifacts"] = [{"path": "S-01/artifacts-1/a.txt", "sha256": "0" * 64}]
        (tw.out / "S-01/attempt-1.json").write_text(json.dumps(rec))
    elif how == "link_simbolico":
        (tw.out / "S-01/fora.log").symlink_to(tw.wt / "app.py")
    elif how == "sem_relatorio":
        (tw.out / "report.json").unlink()
        return
    elif how == "sem_pasta":
        shutil.rmtree(tw.out)
        return
    elif how == "relatorio_ilegivel":
        (tw.out / "report.json").write_text("{não é json")
        return
    else:
        raise AssertionError(how)
    tw.save()


CASES = [
    ("sha", "outro SHA"),
    ("cenarios_trocados", "outros cenários"),
    ("cenario_ausente", "ausente"),
    ("cenario_desconhecido", "não foi aprovado"),
    ("cenario_duplicado", "mais de uma vez"),
    ("campo_extra", "campo desconhecido"),
    ("campo_extra_no_resultado", "campo desconhecido"),
    ("expected_alterado", "expected"),
    ("status_desconhecido", "status"),
    ("observed_vazio", "observed"),
    ("blocked_sem_motivo", "motivo"),
    ("passed_sem_registro", "sem registro"),
    ("not_run_com_registro", "registro"),
    ("registro_de_outro_cenario", "outro cenário"),
    ("registro_repetido", "repetidos"),
    ("caminho_fora", "ilegível"),
    ("registro_de_outro_sha", "outro SHA"),
    ("tentativa_omitida", "omitida"),
    ("tentativa_apagada", "falha"),
    ("hash_do_log_adulterado", "hash"),
    ("log_apagado", "ausente"),
    ("registro_com_cenario_trocado", "cenário"),
    ("registro_adulterado_so_o_tempo", "fuso"),
    ("artefato_adulterado", "hash"),
    ("link_simbolico", "link simbólico"),
    ("sem_relatorio", "report.json"),
    ("sem_pasta", ".factory-out"),
    ("relatorio_ilegivel", "report.json"),
]


@pytest.mark.parametrize(("how", "word"), CASES)
def test_tampered_or_incomplete_evidence_is_invalid_with_a_reason(
    tester_world: OutWorld, redactor: FakeRedactor, how: str, word: str
) -> None:
    mutate_report(tester_world, how)
    assert_invalid(run(tester_world, redactor), word)


def test_tampered_record_json_is_caught_by_the_hash_of_what_it_points_to(
    tester_world: OutWorld, redactor: FakeRedactor
) -> None:
    tw = tester_world
    rec = json.loads((tw.out / "S-01/attempt-1.json").read_text())
    rec["stdout"]["sha256"] = hashlib.sha256(b"outra coisa").hexdigest()
    (tw.out / "S-01/attempt-1.json").write_text(json.dumps(rec))
    assert_invalid(run(tw, redactor), "hash")


@pytest.mark.parametrize("end", [TurnEnd.FAILED, TurnEnd.KILLED, TurnEnd.QUOTA])
def test_a_turn_that_did_not_complete_is_invalid_even_with_perfect_evidence(
    tester_world: OutWorld, redactor: FakeRedactor, end: TurnEnd
) -> None:
    outcome = tester_world.world.outcome(StepName.TEST, None, end=end)
    assert_invalid(verifier(redactor).collect(tester_world.ctx(), (outcome,)), end.value)


def test_no_outcome_or_outcome_of_another_run_is_invalid(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    v, ctx = verifier(redactor), tester_world.ctx()
    assert_invalid(v.collect(ctx, ()))
    other = tester_world.world.outcome(StepName.TEST, None, step_id="r-20261212-zzzzzz/test/1/1/main")
    assert_invalid(v.collect(ctx, (other,)))


def test_the_pr_cannot_own_the_evidence_folder(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    assert_invalid(run(tester_world, redactor, changed_paths=(".factory-out/report.json",)), ".factory-out")


def test_no_acceptance_scenario_is_invalid_not_a_vacuous_approval(world: World, redactor: FakeRedactor) -> None:
    world.scenarios = (SCENARIOS[2],)
    world.build()
    tw = OutWorld(world)
    tw.report["results"] = []
    tw.save()
    assert_invalid(run(tw, redactor), "aceite")


# --------------------------------------------------------------------------- worktree


def test_dirty_worktree_or_other_sha_is_invalid(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    assert_invalid(run(tester_world, redactor, FakeGit(clean=False)), "mudou")
    assert_invalid(run(tester_world, redactor, FakeGit(head=OTHER)), "SHA")


def test_real_git_dirty_clean_and_other_sha(real_git_repo: tuple[Path, str], tmp_path: Path) -> None:
    repo, sha = real_git_repo
    git = LocalGit()
    assert git.head(repo) == sha
    assert git.is_clean(repo, [".factory-out"])
    (repo / ".factory-out").mkdir()
    (repo / ".factory-out" / "report.json").write_text("{}")
    assert git.is_clean(repo, [".factory-out"])  # evidência não suja
    (repo / "app.py").write_text("print('mudou')\n")
    assert not git.is_clean(repo, [".factory-out"])  # arquivo rastreado alterado
    (repo / "app.py").write_text("print('ok')\n")
    assert git.is_clean(repo, [".factory-out"])
    (repo / "novo.py").write_text("x = 1\n")
    assert not git.is_clean(repo, [".factory-out"])  # arquivo novo fora da evidência


def test_real_git_end_to_end_with_the_verifier(
    world: World, redactor: FakeRedactor, real_git_repo: tuple[Path, str]
) -> None:
    repo, sha = real_git_repo
    tw = OutWorld(world, sha=sha)
    assert tw.wt == repo
    tw.save()
    ctx = tw.ctx(shas=ShaPair(sha, "a" * 40))
    outcome = world.outcome(StepName.TEST, None, shell_runs=tw.runs())
    v = TestVerifier(assets_dir(), redactor)
    assert v.collect(ctx, (outcome,)).status is VerdictStatus.VALID
    (repo / "app.py").write_text("print('sujo')\n")
    assert_invalid(v.collect(ctx, (outcome,)), "mudou")
    (repo / "app.py").write_text("print('ok')\n")
    assert_invalid(v.collect(tw.ctx(shas=ShaPair(OTHER, "a" * 40)), (outcome,)), "SHA")


# --------------------------------------------------------------------------- compatível com o gravador real da skill


def test_evidence_made_by_the_real_recorder_script_and_the_real_git_is_accepted(
    world: World, redactor: FakeRedactor, real_git_repo: tuple[Path, str]
) -> None:
    repo, sha = real_git_repo
    script = assets_dir() / "team-factory/skills/acceptance-testing/scripts/record_scenario.py"
    tw = OutWorld(world, sha=sha)
    shutil.rmtree(tw.out)
    tw.out.mkdir()
    runs = []
    commands = {}
    for n, (sid, code) in enumerate((("S-01", 0), ("S-02", 2), ("CMD-test-1", 0))):
        argv = [sys.executable, "-c", f"import sys; print('3 linhas'); sys.exit({code})"]
        commands[sid] = tuple(argv)
        call = [*recorder_prefix(script), "--id", sid, "--out-dir", str(tw.out), "--", *argv]  # /usr/bin/python3
        done = subprocess.run(call, cwd=repo, capture_output=True, text=True, check=False)
        assert done.returncode == 0, done.stderr
        runs.append(ShellRun(shlex.join(call), done.stdout, False))  # o que o harness grava na conversa
        if n < 2:
            tw.report["results"][n]["records"] = [f"{sid}/attempt-1.json"]
    tw.save()
    outcome = world.outcome(StepName.TEST, None, shell_runs=tuple(runs))
    scenarios = tuple(replace(item, command=commands.get(item.id, item.command)) for item in world.scenarios)
    ctx = tw.ctx(
        shas=ShaPair(sha, "a" * 40), scenarios=scenarios, commands=(replace(CMD_TEST, command=commands["CMD-test-1"]),)
    )
    record = TestVerifier(assets_dir(), redactor).collect(ctx, (outcome,))
    assert record.status is VerdictStatus.VALID, record.reason
    assert record.verdict.decision is Decision.APPROVE
    assert record.verdict.criteria[1].records[0].exit_code == 2


def test_evidence_over_the_size_limit_is_invalid(
    tester_world: OutWorld, redactor: FakeRedactor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("factory.verify.evidence.MAX_EVIDENCE_BYTES", 10)
    assert_invalid(run(tester_world, redactor), "limite")


def test_real_git_a_move_into_the_evidence_folder_is_not_clean(real_git_repo: tuple[Path, str]) -> None:
    repo, _ = real_git_repo
    (repo / ".factory-out").mkdir()
    env = {
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "PATH": "/usr/bin:/bin:/opt/homebrew/bin",
    }
    subprocess.run(["git", "-C", str(repo), "mv", "app.py", ".factory-out/app.py"], env=env, check=True)
    assert not LocalGit().is_clean(repo, [".factory-out"])  # o app.py rastreado sumiu


def test_real_git_does_not_run_the_fsmonitor_the_worktree_configures(real_git_repo: tuple[Path, str]) -> None:
    repo, _ = real_git_repo
    marker = repo.parent / "fsmonitor-ran"
    hook = repo.parent / "hook.sh"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    env = {
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "PATH": "/usr/bin:/bin:/opt/homebrew/bin",
    }
    subprocess.run(["git", "-C", str(repo), "config", "core.fsmonitor", str(hook)], env=env, check=True)
    probe = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], env=env, capture_output=True, check=False)
    assert marker.exists(), "o ambiente de teste não dispara o fsmonitor: o teste não prova nada"
    marker.unlink()
    assert LocalGit().is_clean(repo, [])
    assert not marker.exists(), probe.stderr


def test_real_git_a_rename_inside_the_evidence_folder_is_clean(real_git_repo: tuple[Path, str]) -> None:
    repo, _ = real_git_repo
    env = {
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "PATH": "/usr/bin:/bin:/opt/homebrew/bin",
    }
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]

    def git(*args: str) -> None:
        subprocess.run(["git", *ident, "-C", str(repo), *args], env=env, check=True, capture_output=True)

    (repo / ".factory-out").mkdir()
    (repo / ".factory-out" / "a.txt").write_text("a\n")
    git("add", ".factory-out/a.txt")
    git("commit", "-q", "-m", "evidência rastreada")
    git("mv", ".factory-out/a.txt", ".factory-out/b.txt")
    assert LocalGit().is_clean(repo, [".factory-out"])


def test_real_git_untracked_tool_artifacts_do_not_dirty_but_everything_else_does(
    real_git_repo: tuple[Path, str],
) -> None:
    repo, _ = real_git_repo
    git = LocalGit()
    for rel in ("src/pkg.egg-info/PKG-INFO", "pkg/__pycache__/m.cpython-314.pyc", ".coverage", "sub/coverage.json"):
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text("x")
    assert git.is_clean(repo, [".factory-out"])  # nada foi escrito no repositório da pessoa
    assert not (repo / ".gitignore").exists() and not (repo / ".git/info/exclude").read_text().count("coverage")
    for dirty in ("novo.py", "coverage.json.bak", "outro.egg-info.txt", "src/coverage/data.py"):
        (repo / dirty).parent.mkdir(parents=True, exist_ok=True)
        (repo / dirty).write_text("x")
        assert not git.is_clean(repo, [".factory-out"]), dirty
        (repo / dirty).unlink()
    assert git.is_clean(repo, [".factory-out"])


def test_real_git_tracked_file_with_an_artifact_name_still_dirties(real_git_repo: tuple[Path, str]) -> None:
    repo, _ = real_git_repo
    env = {
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "PATH": "/usr/bin:/bin:/opt/homebrew/bin",
    }
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]

    def git(*args: str) -> None:
        subprocess.run(["git", *ident, "-C", str(repo), *args], env=env, check=True, capture_output=True)

    (repo / "coverage.json").write_text("{}")
    git("add", "coverage.json")
    git("commit", "-q", "-m", "rastreado")
    assert LocalGit().is_clean(repo, [".factory-out"])
    (repo / "coverage.json").write_text('{"mudou": true}')
    assert not LocalGit().is_clean(repo, [".factory-out"])
