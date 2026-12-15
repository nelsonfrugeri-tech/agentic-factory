"""A entrega, como a pessoa a lê: a branch, como juntar e o que ninguém verificou."""

import json
from pathlib import Path
from typing import Any, Final

from factory.contracts import Run, RunState
from factory.mcp_server.envelope import clean

MAX_GAPS: Final = 15


def delivery_of(home: Path, run: Run) -> dict[str, Any] | None:
    """Só existe no run entregue. Antes do aceite, quem diz a branch e a pasta é o próprio gate."""
    if run.state is not RunState.DELIVERED:
        return None
    try:
        data: dict[str, Any] = json.loads((home / "runs" / run.run_id / "delivery.json").read_text(encoding="utf-8"))
        worktree, gaps = str(data["worktree"]), [str(item) for item in data["not_verified"]]
    except OSError, ValueError, KeyError, TypeError:
        worktree, gaps = None, ["o relatório da entrega não pôde ser lido; não sei dizer o que ficou sem verificação"]
    return {
        "branch": run.branch,
        "commit": run.shas.head if run.shas else None,
        "worktree": worktree,
        "not_verified": gaps,
        "message": delivery_message(run, worktree, gaps),
    }


def delivery_message(run: Run, worktree: str | None, gaps: list[str]) -> str:
    commit = f", no commit {run.shas.head[:12]}" if run.shas else ""
    lines = [
        f"A feature {run.feature} está pronta na branch `{run.branch}` do seu repositório{commit}. A "
        f"factory não mexeu na `{run.base_branch}`: juntar é com você.",
        f"Para juntar, na `{run.base_branch}`, rode `git merge {run.branch}`.",
    ]
    if worktree and Path(worktree).is_dir():
        lines.append(
            f"Por enquanto, o Git recusa `git switch {run.branch}`: a branch está aberta no Orca, na pasta {worktree}, "
            "e o Git não abre a mesma branch em duas pastas. Para ver o código, use essa pasta. Se quiser o "
            "`git switch`, feche antes esse worktree no Orca."
        )
    elif worktree:
        lines.append(
            f"A pasta de trabalho {worktree} não existe mais. Se o Git recusar `git switch {run.branch}`, rode antes "
            "`git worktree prune`."
        )
    lines.append(
        f"Se o `git merge` avisar que arquivos de `specs/{run.feature}` seriam sobrescritos, eles são o rascunho que "
        "a conversa escreveu. Mova essa pasta para fora do projeto e repita: a versão aprovada está na branch."
    )
    if gaps:
        lines += ["Não foi verificado:", *(f"- {clean(text, 300)}" for text in gaps[:MAX_GAPS])]
        lines += [f"- e mais {len(gaps) - MAX_GAPS}"] if len(gaps) > MAX_GAPS else []
    return "\n".join(lines)
