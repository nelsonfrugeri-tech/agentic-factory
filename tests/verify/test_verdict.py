"""Forma JSON, hash e fingerprint do veredito."""

from __future__ import annotations

from datetime import UTC, datetime

from verify_support import BASE, HEAD

from factory.contracts import (
    VERDICT_SCHEMA,
    AgentRole,
    CriterionEvidence,
    Decision,
    EvidenceRecord,
    Finding,
    ScenarioStatus,
    Severity,
    ShaPair,
    StepName,
    Verdict,
)
from factory.verify import verdict_to_dict
from factory.verify.verdict import fingerprint, iso


def verdict(kind: StepName = StepName.REVIEW, **changes: object) -> Verdict:
    finding = Finding(
        Severity.BLOCKING, "AC-01", "src/app/runs.py", 42, "Último item", "Com 3 runs, mostra 2.", "f" * 64
    )
    base = Verdict(
        VERDICT_SCHEMA, kind, "r-20261212-7k3m9q", 1, 12, ShaPair(HEAD, BASE), Decision.REJECT,
        "A lista omite o run mais antigo.", (finding,), (), (), ("execução dos testes",),
    )  # fmt: skip
    return Verdict(**{**{f: getattr(base, f) for f in base.__slots__}, **changes})  # type: ignore[arg-type]


def test_json_shape_matches_the_contract_example() -> None:
    now = datetime(2026, 12, 12, 14, 5, 0, 0, tzinfo=UTC)
    record = EvidenceRecord("S-01/attempt-1.json", "9" * 64, HEAD, ("uv", "run", "app"), now, now, 0, False)
    crit = CriterionEvidence("AC-01", "S-01", AgentRole.TESTER, ScenarioStatus.PASSED, "e", "o", None, (record,))
    data = verdict_to_dict(verdict(criteria=(crit,)))
    assert list(data) == [
        "schema", "kind", "run_id", "round_no", "pr", "shas", "decision", "summary", "findings", "criteria", "sessions",
        "not_verified", "commands", "risks",
    ]  # fmt: skip
    assert data["shas"] == {"head": HEAD, "base": BASE} and data["kind"] == "review" and data["decision"] == "reject"
    assert set(data["findings"][0]) == {  # type: ignore[index]
        "severity", "criterion", "location", "line", "title", "body", "fingerprint",
    }  # fmt: skip
    evidence = data["criteria"][0]  # type: ignore[index]
    assert set(evidence) == {
        "criterion", "scenario_id", "producer", "status", "expected", "observed", "reason", "records", "limit",
    }  # fmt: skip
    assert evidence["records"][0] == {
        "path": "S-01/attempt-1.json", "sha256": "9" * 64, "sha": HEAD, "command": ["uv", "run", "app"],
        "started_at": "2026-12-12T14:05:00.000+00:00", "ended_at": "2026-12-12T14:05:00.000+00:00",
        "exit_code": 0, "timed_out": False, "spawn_error": None,
    }  # fmt: skip


def test_iso_has_milliseconds_and_utc() -> None:
    assert iso(datetime(2026, 12, 12, 11, 5, 0, 1000, tzinfo=UTC)) == "2026-12-12T11:05:00.001+00:00"


def test_fingerprint_follows_the_contract() -> None:
    import hashlib

    assert fingerprint("AC-01", "src/a.py") == hashlib.sha256(b"AC-01\nsrc/a.py").hexdigest()
    assert fingerprint(None, "src/a.py") == hashlib.sha256(b"none\nsrc/a.py").hexdigest()
