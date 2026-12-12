"""Texto publicável do veredito, como função pura.

O comentário é só uma cópia: o registro local é a fonte e o comentário nunca é lido para decidir. Todo texto que
veio do agente passa por `clean`, que tira menção, HTML e link. Isto reaproveita o `clean` e o marcador do
`publish.py` do protótipo, e vai além dele: o protótipo deixava `http://...` virar link.
"""

from __future__ import annotations

import re
from typing import Final

from factory.contracts import Decision, Finding, StepName, Verdict

MAX_COMMENT_CHARS: Final = 60_000
_ZERO_WIDTH: Final = "​"
_SHA: Final = re.compile(r"[0-9a-f]{40}")
_CONTROL: Final = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_TITLES: Final = {StepName.REVIEW: "Revisão da factory", StepName.TEST: "Teste de aceite da factory"}
_LABELS: Final = {Decision.APPROVE: "APROVADO", Decision.REJECT: "REPROVADO", Decision.INCONCLUSIVE: "INCONCLUSIVO"}
_SEVERITY: Final = {"blocking": "bloqueante", "non_blocking": "não bloqueante"}


def marker(verdict: Verdict) -> str:
    return f"<!-- factory-verdict kind={verdict.kind.value} pr={verdict.pr} sha={verdict.shas.head} -->"


def clean(text: str, limit: int = 1500) -> str:
    """Uma linha, sem menção, sem HTML e sem link. Colchete e barra invertida ficam escapados."""
    text = " ".join(_CONTROL.sub("", text).split())[:limit]
    text = text.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("`", "'")
    text = text.replace("@", "@" + _ZERO_WIDTH).replace("|", "\\|")
    text = re.sub(r"(?i)\b([a-z][a-z0-9+.-]*)://", lambda m: m[1] + ":" + _ZERO_WIDTH + "//", text)
    text = re.sub(r"(?i)\bwww\.", "www" + _ZERO_WIDTH + ".", text)
    return re.sub(r"#(?=[0-9])", "#" + _ZERO_WIDTH, text)


def _code(text: str) -> str:
    return "`" + _CONTROL.sub("", text).replace("`", "'").replace("\n", " ").replace("\r", " ") + "`"


def _finding_line(f: Finding) -> str:
    place = f.location if f.line is None else f"{f.location}:{f.line}"
    criterion = f" ({clean(f.criterion, 20)})" if f.criterion else ""
    return f"- **{_SEVERITY[f.severity.value]}** {_code(place)}{criterion}: {clean(f.title, 120)}. {clean(f.body)}"


def _criteria_table(verdict: Verdict) -> list[str]:
    if not verdict.criteria:
        return []
    rows = [
        f"| {_code(c.criterion)} | {_code(c.scenario_id or '-')} | {_code(c.status.value)} |" for c in verdict.criteria
    ]
    return ["", "| Critério | Cenário | Resultado |", "|---|---|---|", *rows]


def render_comment(verdict: Verdict) -> str:
    if verdict.kind not in _TITLES:
        raise ValueError("só veredito de review ou de test vira comentário")
    if not _SHA.fullmatch(verdict.shas.head) or verdict.pr < 1:
        raise ValueError("veredito sem SHA ou PR válido")
    label = _LABELS.get(verdict.decision, verdict.decision.value.upper())
    lines = [
        marker(verdict),
        f"## {_TITLES[verdict.kind]}: {label}",
        "",
        f"Commit: `{verdict.shas.head}`",
        "",
        f"**Resumo:** {clean(verdict.summary)}",
        *_criteria_table(verdict),
    ]
    if verdict.findings:
        lines += ["", "**Achados:**", *(_finding_line(f) for f in verdict.findings)]
    if verdict.not_verified:
        lines += ["", "**Não verificado:**", *(f"- {clean(item, 300)}" for item in verdict.not_verified)]
    lines += ["", "_Cópia do registro local da factory. O comentário não decide nada._"]
    text = "\n".join(lines)
    return text if len(text) <= MAX_COMMENT_CHARS else text[:MAX_COMMENT_CHARS] + "\n\n_(texto cortado)_"
