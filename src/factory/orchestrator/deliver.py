"""`delivering`: instala a versão mesclada, prova que ela funciona e, se não funcionar, volta à anterior."""

from __future__ import annotations

import json
import shlex
import shutil
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

from factory.contracts import (
    ActionKind,
    DecisionKind,
    FactoryError,
    PermanentError,
    Run,
    RunEvent,
    RunState,
    Step,
    StepName,
    StepStatus,
)
from factory.documents import load_scenarios
from factory.orchestrator.consult import Consult
from factory.orchestrator.folder import write_private
from factory.orchestrator.session import Session

INSTALL_S: Final = 600
CHECK_S: Final = 120
OK: Final = "ok"


class Deliver:
    def __init__(self, session: Session, consult: Consult) -> None:
        self.s = session
        self.consult = consult

    def advance(self, run: Run) -> bool:
        sha = self.s.folder.load("merge")["sha"]
        step = self._step(run, sha)
        logs = self.s.folder.dir("logs", "deliver", str(step.attempt))
        done = self._result(step)
        if done is None:
            done = self._try(run, step, sha, logs)
            self.s.folder.save(f"delivery/{step.attempt}", {"result": done})
        if done == OK:
            self._remember_good(run, sha)
            self.s.go(RunEvent.SMOKE_PASSED, RunState.DELIVERED)
            self.close(StepStatus.DONE)
            return True
        return self._give_up(run, step, sha, logs, done)

    def _step(self, run: Run, sha: str) -> Step:
        """Uma tentativa por vez. A anterior, se falhou, já foi encerrada."""
        tries = [
            step for step in self.s.registry.steps(run.run_id) if step.name is StepName.DELIVER and step.item == "main"
        ]
        if tries and tries[-1].status is StepStatus.RUNNING:
            return tries[-1]
        attempt = len(tries) + 1
        step = Step(
            f"{run.run_id}/{StepName.DELIVER}/{run.round_no}/{attempt}/main", run.run_id, StepName.DELIVER, None,
            run.round_no, sha, attempt, "main", StepStatus.RUNNING, None, None, None, None, None, False,
            self.s.ports.clock.now(), None,
        )  # fmt: skip
        self.s.registry.save_step(self.s.lease, step)
        return step

    def _result(self, step: Step) -> str | None:
        known = self.s.folder.load(f"delivery/{step.attempt}")
        return str(known["result"]) if known else None

    def close(self, status: StepStatus) -> None:
        """Só depois da transição ou da resposta: antes disso, uma queda abriria outra tentativa."""
        for step in self.s.registry.steps(self.s.lease.run_id):
            if step.name is StepName.DELIVER and step.item == "main" and step.status is StepStatus.RUNNING:
                ended = replace(step, status=status, ended_at=self.s.ports.clock.now())
                self.s.registry.save_step(self.s.lease, ended)

    # ----------------------------------------------------------------------- instalar e provar

    def _try(self, run: Run, step: Step, sha: str, logs: Path) -> str:
        """`ok`, ou o que falhou. Instalar pode repetir depois de uma queda; a prova roda sempre de novo."""
        config = self.s.config().delivery

        def install() -> str:
            code = self._command(run, _argv(config.install, sha), logs / "install.log", INSTALL_S)
            return OK if code == 0 else f"a instalação saiu com {_code(code)}"

        key = self.s.key(StepName.DELIVER, sha, ActionKind.DEPLOY, str(step.attempt))
        installed = self.s.perform(key, config.install, lambda: None, install)
        return installed if installed != OK else self._prove(run, logs, "smoke")

    def _prove(self, run: Run, logs: Path, name: str) -> str:
        smoke = _argv(self.s.config().delivery.smoke, "")
        code = self._command(run, smoke, logs / f"{name}.log", CHECK_S)
        if code != 0:
            return f"o teste de fumaça saiu com {_code(code)}"
        main = next(item for item in load_scenarios(self.s.frozen(run) / "scenarios.json") if item.main)
        code = self._command(run, main.command, logs / f"{name}-scenario.log", CHECK_S)
        if code != main.expect_exit:
            return f"o cenário {main.id} saiu com {_code(code)}, e o esperado era {main.expect_exit}"
        return OK

    def _command(self, run: Run, argv: Sequence[str], log: Path, timeout_s: int) -> int | None:
        result = self.s.ports.commands.run(argv, run.repo_path, log, timeout_s)
        self.s.event("command", f"{log.parent.name}-{log.stem}", {"argv": " ".join(argv), "exit": result.exit_code})
        return result.exit_code

    # ----------------------------------------------------------------------- voltar atrás

    def _give_up(self, run: Run, step: Step, sha: str, logs: Path, problem: str) -> bool:
        config = self.s.config().delivery
        good = self._last_good(run, sha)

        def restore() -> str:
            command = _argv(config.install, good) if good else _argv(config.uninstall, "")
            code = self._command(run, command, logs / "rollback.log", INSTALL_S)
            if code == 0 and good:  # o cenário é da feature nova; a versão antiga só passa pelo teste de fumaça
                code = self._command(run, _argv(config.smoke, ""), logs / "rollback-smoke.log", CHECK_S)
            return OK if code == 0 else f"saiu com {_code(code)}"

        key = self.s.key(StepName.DELIVER, sha, ActionKind.ROLLBACK, str(step.attempt))
        restored = self.s.perform(key, good or config.uninstall, lambda: None, restore)
        files = {path.name: _tail(path) for path in sorted(logs.glob("*.log"))}
        files["summary.md"] = f"Commit: {sha}\nFalha: {problem}\nVolta à versão anterior: {restored}\n"
        explanation = self.consult.explain_delivery(run, step.attempt, sha, files)
        if explanation is None:
            return False
        before = f"voltou a versão {good[:12]}" if good else "não havia versão anterior, e o programa foi removido"
        if restored != OK:
            before = f"voltar atrás também falhou: {restored}. Confira o programa à mão"
        context = f"{problem}. Situação agora: {before}.\n{self._revert(run, sha)}\n{explanation}"
        title = "A entrega no seu Mac falhou"
        self.s.ask(DecisionKind.DELIVERY_FAILED, step.step_id, title, context, RunEvent.SMOKE_FAILED)
        return True

    def _revert(self, run: Run, sha: str) -> str:
        """Abre um PR que desfaz o merge. Ele nunca é mesclado pela factory."""
        github, project, branch = self.s.ports.github, self.s.github_project, f"{run.branch}-revert"
        base = str(self.s.folder.load("base")["branch"])

        def find() -> str | None:
            pr = github.find_pr(project, branch)
            return str(pr.number) if pr else None

        def act() -> str:
            folder, head = self._revert_commit(run, sha, base)
            github.push(project, folder, head, branch)
            body = f"Desfaz o merge do PR {run.pr}, commit `{sha}`: a entrega local falhou. A pessoa decide se mescla."
            return str(github.open_pr(project, branch, base, f"Desfazer {run.feature}", body).number)

        try:
            key = self.s.key(StepName.DELIVER, sha, ActionKind.REVERT_PR, round_no=0)
            number = self.s.perform(key, branch, find, act)
        except PermanentError as error:
            return f"O PR que desfaz a mudança não foi aberto: {error}."
        return f"O PR {number} desfaz a mudança na branch {base}, se você quiser mesclar."

    def _revert_commit(self, run: Run, sha: str, base: str) -> tuple[Path, str]:
        """Em uma pasta git nova, que não lê a configuração do repositório em que o agente escreveu."""
        folder = self.s.folder.dir("work") / "revert"
        try:
            head = self.s.ports.workspace.head(folder)
            if head != sha:
                return folder, head
        except FactoryError, OSError:
            pass  # a pasta não existe, ou ficou pela metade
        shutil.rmtree(folder, ignore_errors=True)
        tip = self.s.ports.github.branch_head(self.s.github_project, base)
        if tip is None:
            raise PermanentError(f"a branch {base} não existe no GitHub")
        self.s.ports.github.push(self.s.github_project, run.repo_path, tip, base)  # só traz os commits
        git = ["git", "-c", "user.name=agentic-factory", "-c", "user.email=factory@example.invalid"]
        git += ["-c", "core.hooksPath=/dev/null", "-c", "commit.gpgSign=false", "-C", str(folder)]
        source = f"refs/factory/{base}"
        steps = [
            ["git", "init", "--quiet", "--template=", str(folder)],
            [*git, "fetch", "--quiet", "--no-tags", str(run.repo_path), source],
            [*git, "checkout", "--quiet", "--detach", sha],
            [*git, "revert", "--no-edit", sha],
        ]
        for number, argv in enumerate(steps):
            log = self.s.folder.dir("logs", "revert") / f"{number}.log"
            if self.s.ports.commands.run(argv, self.s.folder.root, log, CHECK_S).exit_code != 0:
                shutil.rmtree(folder, ignore_errors=True)
                raise PermanentError("o git não conseguiu desfazer o commit")
        return folder, self.s.ports.workspace.head(folder)

    # ----------------------------------------------------------------------- última versão boa

    def _record(self, run: Run) -> Path:
        return self.s.ports.home / "deliveries" / f"{self.s.github_project.replace('/', '__')}.json"

    def _good(self, run: Run) -> dict[str, Any]:
        try:
            return dict(json.loads(self._record(run).read_text("utf-8")))
        except FileNotFoundError:
            return {}

    def _last_good(self, run: Run, failed: str) -> str | None:
        known = self._good(run)
        return next((sha for sha in (known.get("sha"), known.get("previous")) if sha and sha != failed), None)

    def _remember_good(self, run: Run, sha: str) -> None:
        known = self._good(run)
        if known.get("sha") != sha:
            data = {"sha": sha, "previous": known.get("sha"), "run_id": run.run_id}
            write_private(self._record(run), json.dumps(data).encode())


def _argv(command: str, ref: str) -> tuple[str, ...]:
    """Sem shell: `{ref}` entra depois da separação, então nunca vira outro argumento."""
    return tuple(part.replace("{ref}", ref) for part in shlex.split(command))


def _code(code: int | None) -> str:
    return "tempo esgotado" if code is None else f"código {code}"


def _tail(path: Path, limit: int = 20_000) -> str:
    return path.read_text("utf-8", errors="replace")[-limit:]
