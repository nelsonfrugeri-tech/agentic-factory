"""Pontos em que dois módulos precisam concordar sem se importarem."""

import ast
from datetime import UTC, datetime
from pathlib import Path

import pytest

from factory.contracts import (
    VERDICT_SCHEMA,
    AgentRole,
    CriterionEvidence,
    Decision,
    EvidenceRecord,
    Finding,
    Limit,
    LimitKind,
    RiskOutcome,
    RiskResult,
    ScenarioStatus,
    SessionClass,
    SessionReading,
    Severity,
    ShaPair,
    StepName,
    Verdict,
)
from factory.registry.codec import dump, sha256
from factory.security.verifier import verdict_sha256 as security_hash
from factory.verify import verdict_sha256 as verify_hash

SOURCE = Path(__file__).parents[2] / "src" / "factory"
# docs/contracts.md, "Quem pode importar quem".
DOCUMENTS_READERS = {"security", "verify", "mcp_server", "setup", "orchestrator"}
ASSETS_READERS = {"setup", "orchestrator"}


def test_every_module_hashes_a_verdict_the_same_way() -> None:
    now = datetime(2026, 12, 12, 1, 2, 3, 456789, tzinfo=UTC)
    record = EvidenceRecord("S-01/attempt-1.json", "c" * 64, "a" * 40, ("app", "é"), now, now, 0, False)
    limit = Limit(LimitKind.LOCAL_PORT, "teste abre porta")
    verdict = Verdict(
        schema=VERDICT_SCHEMA,
        kind=StepName.TEST,
        run_id="r-1",
        round_no=1,
        pr=2,
        shas=ShaPair("a" * 40, "b" * 40),
        decision=Decision.APPROVE,
        summary="ação",
        findings=(Finding(Severity.BLOCKING, None, "f.py", 1, "título", "corpo", "d" * 64),),
        criteria=(
            CriterionEvidence("AC-01", "S-01", AgentRole.TESTER, ScenarioStatus.PASSED, "é", "é", None, (record,)),
        ),
        commands=(CriterionEvidence("CMD", "CMD-test-1", None, ScenarioStatus.BLOCKED, "0", "-", "porta", (), limit),),
        risks=(RiskResult("R-01", RiskOutcome.NOT_VERIFIED, "não deu"),),
        sessions=(SessionReading("s-1", AgentRole.DEVELOPER, 9, SessionClass.CLEAN, (), None),),
        not_verified=("nada",),
    )
    assert sha256(dump(verdict)) == verify_hash(verdict) == security_hash(verdict)


@pytest.mark.parametrize("module", sorted(path.name for path in SOURCE.iterdir() if (path / "__init__.py").is_file()))
def test_modules_import_only_what_the_contract_allows(module: str) -> None:
    allowed = {"contracts", module} | ({"documents"} if module in DOCUMENTS_READERS else set())
    allowed |= {"assets"} if module in ASSETS_READERS else set()
    allowed |= {"git"} if module == "github" else set()  # os dois convivem até o commit 3.5
    for path in (SOURCE / module).rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            names += [item.name for item in node.names] if isinstance(node, ast.Import) else []
            for name in names:
                if name.split(".")[0] == "factory":
                    used = name.split(".")[1] if "." in name else "factory"
                    assert used in allowed, f"{path.relative_to(SOURCE)} importa {name}"
