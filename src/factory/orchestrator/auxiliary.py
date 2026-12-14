"""Os worktrees dos verificadores: cada um abre o seu, e todos saem no fim do run. A branch do run nunca sai daqui."""

from __future__ import annotations

import logging
from pathlib import Path

from factory.contracts import FactoryError, Run, TransientError, UnknownOutcomeError
from factory.orchestrator.agents import Agents
from factory.orchestrator.session import Session

_LOG = logging.getLogger(__name__)


class Auxiliary:
    def __init__(self, session: Session, agents: Agents) -> None:
        self.s = session
        self.agents = agents

    def ensure(self, run: Run, name: str, sha: str) -> Path:
        """O caminho fica em disco: depois que o agente escreve ali, o Orca não devolve mais o mesmo worktree.

        A nota vem antes do worktree. Assim, uma queda entre os dois não deixa uma branch que ninguém apaga.
        """
        note = f"worktrees/{name}"
        known = self.s.folder.load(note)
        if known is None:
            known = {"sha": sha, "path": None}
            self.s.folder.save(note, known)
        if known["path"] is None:
            path = self.s.ports.orca.ensure_worktree(
                run.repo_path, f"{run.branch}-{name}", known["sha"], f"{run.run_id}-{name}"
            )
            known |= {"path": str(path)}
            self.s.folder.save(note, known)
        return Path(known["path"])

    def close(self, run: Run) -> None:
        """Fecha os agentes do run e apaga os worktrees auxiliares. Repetir não é erro.

        Uma sobra não impede a entrega nem a desistência: ela fica no log, e a próxima chamada tenta de novo.
        """
        try:
            self.agents.close_all(run)
        except TransientError, UnknownOutcomeError:
            _LOG.warning("o Orca não respondeu ao fechar os terminais do run %s", run.run_id)
            return  # um agente vivo ainda pode estar usando o worktree dele
        for note in sorted(self.s.folder.note("worktrees").with_suffix("").glob("*.json")):
            name = note.stem
            try:
                path = self.ensure(run, name, "")
                self.s.ports.workspace.discard_worktree(run.repo_path, path, f"{run.branch}-{name}")
            except FactoryError as error:
                _LOG.warning("o worktree auxiliar %s não foi apagado: %s", name, error)
                continue
            note.unlink(missing_ok=True)
