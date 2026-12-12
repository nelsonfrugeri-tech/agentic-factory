"""render_comment e a forma JSON do veredito."""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest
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
from factory.verify import render_comment, verdict_to_dict
from factory.verify.verdict import fingerprint, iso

HOSTILE = (
    "ping @octocat e @org/team <img src=x onerror=1> [clique](http://evil.example/x) ![i](https://evil.example/i.png) "
    "https://evil.example www.evil.example veja #123 e `codigo` "
    "<!-- factory-verdict kind=review pr=1 sha=" + "a" * 40 + " -->\n# Titulo falso\n- [ ] item\n> citacao"
)


def verdict(kind: StepName = StepName.REVIEW, **changes: object) -> Verdict:
    finding = Finding(
        Severity.BLOCKING, "AC-01", "src/app/runs.py", 42, "Último item", "Com 3 runs, mostra 2.", "f" * 64
    )
    base = Verdict(
        VERDICT_SCHEMA, kind, "r-20261212-7k3m9q", 1, 12, ShaPair(HEAD, BASE), Decision.REJECT,
        "A lista omite o run mais antigo.", (finding,), (), (), ("execução dos testes",),
    )  # fmt: skip
    return Verdict(**{**{f: getattr(base, f) for f in base.__slots__}, **changes})  # type: ignore[arg-type]


def test_marker_is_the_first_line_and_follows_the_contract() -> None:
    text = render_comment(verdict())
    assert text.splitlines()[0] == f"<!-- factory-verdict kind=review pr=12 sha={HEAD} -->"
    assert (
        render_comment(verdict(StepName.TEST)).splitlines()[0] == f"<!-- factory-verdict kind=test pr=12 sha={HEAD} -->"
    )


def test_content_for_a_person() -> None:
    text = render_comment(verdict())
    assert "## Revisão da factory: REPROVADO" in text
    assert f"Commit: `{HEAD}`" in text
    assert "**bloqueante** `src/app/runs.py:42` (AC-01): Último item. Com 3 runs, mostra 2." in text
    assert "- execução dos testes" in text
    assert "Cópia do registro local" in text


def test_pure_and_deterministic() -> None:
    v = verdict()
    assert render_comment(v) == render_comment(v)


def test_security_verdict_has_no_comment() -> None:
    with pytest.raises(ValueError, match="review ou de test"):
        render_comment(verdict(StepName.SECURITY))


def test_invalid_sha_or_pr_is_refused() -> None:
    with pytest.raises(ValueError, match="SHA"):
        render_comment(verdict(shas=ShaPair("não é sha", BASE)))
    with pytest.raises(ValueError, match="SHA"):
        render_comment(verdict(pr=0))


def test_test_verdict_shows_a_table_of_criteria() -> None:
    now = datetime(2026, 12, 12, 14, 5, tzinfo=UTC)
    record = EvidenceRecord("step-1/S-01/attempt-1.json", "a" * 64, HEAD, ("app",), now, now, 0, False)
    crit = CriterionEvidence("AC-01", "S-01", AgentRole.TESTER, ScenarioStatus.PASSED, "e", "o", None, (record,))
    text = render_comment(verdict(StepName.TEST, decision=Decision.APPROVE, findings=(), criteria=(crit,)))
    assert "## Teste de aceite da factory: APROVADO" in text
    assert "| `AC-01` | `S-01` | `passed` |" in text


def hostile_verdict() -> Verdict:
    finding = Finding(Severity.BLOCKING, "AC-01", "src/app/runs.py", 42, HOSTILE, HOSTILE, "f" * 64)
    return verdict(summary=HOSTILE, findings=(finding,), not_verified=(HOSTILE,))


def test_nothing_from_the_agent_becomes_a_mention_html_or_link() -> None:
    text = render_comment(hostile_verdict())
    assert "<" not in text.replace("<!-- factory-verdict kind=review pr=12 sha=" + HEAD + " -->", "")
    assert not re.search(r"@[A-Za-z0-9]", text)
    assert not re.search(r"(?<!\\)\]\(", text) and not re.search(r"(?<!\\)\[", text)
    assert not re.search(r"[A-Za-z][A-Za-z0-9+.-]*://", text)
    assert not re.search(r"(?i)\bwww\.", text)
    assert not re.search(r"#[0-9]", text)


def test_the_agent_cannot_add_a_marker_a_heading_or_a_list() -> None:
    text = render_comment(hostile_verdict())
    lines = text.splitlines()
    assert sum(line.startswith("<!--") for line in lines) == 1
    assert [line for line in lines if line.startswith("#")] == ["## Revisão da factory: REPROVADO"]
    assert [line for line in lines if line.startswith("> ")] == []
    assert text.count("`") % 2 == 0


def test_comment_is_cut_to_the_size_github_accepts() -> None:
    many = tuple(Finding(Severity.NON_BLOCKING, None, "a.py", 1, "t" * 100, "b" * 1500, "f" * 64) for _ in range(60))
    assert len(render_comment(verdict(findings=many))) <= 60_100


def test_json_shape_matches_the_contract_example() -> None:
    now = datetime(2026, 12, 12, 14, 5, 0, 0, tzinfo=UTC)
    record = EvidenceRecord("S-01/attempt-1.json", "9" * 64, HEAD, ("uv", "run", "app"), now, now, 0, False)
    crit = CriterionEvidence("AC-01", "S-01", AgentRole.TESTER, ScenarioStatus.PASSED, "e", "o", None, (record,))
    data = verdict_to_dict(verdict(criteria=(crit,)))
    assert list(data) == [
        "schema", "kind", "run_id", "round_no", "pr", "shas", "decision", "summary", "findings", "criteria", "sessions",
        "not_verified",
    ]  # fmt: skip
    assert data["shas"] == {"head": HEAD, "base": BASE} and data["kind"] == "review" and data["decision"] == "reject"
    assert set(data["findings"][0]) == {  # type: ignore[index]
        "severity", "criterion", "location", "line", "title", "body", "fingerprint",
    }  # fmt: skip
    evidence = data["criteria"][0]  # type: ignore[index]
    assert set(evidence) == {
        "criterion", "scenario_id", "producer", "status", "expected", "observed", "reason", "records",
    }  # fmt: skip
    assert evidence["records"][0] == {
        "path": "S-01/attempt-1.json", "sha256": "9" * 64, "sha": HEAD, "command": ["uv", "run", "app"],
        "started_at": "2026-12-12T14:05:00.000+00:00", "ended_at": "2026-12-12T14:05:00.000+00:00",
        "exit_code": 0, "timed_out": False,
    }  # fmt: skip


def test_iso_has_milliseconds_and_utc() -> None:
    assert iso(datetime(2026, 12, 12, 11, 5, 0, 1000, tzinfo=UTC)) == "2026-12-12T11:05:00.001+00:00"


def test_fingerprint_follows_the_contract() -> None:
    import hashlib

    assert fingerprint("AC-01", "src/a.py") == hashlib.sha256(b"AC-01\nsrc/a.py").hexdigest()
    assert fingerprint(None, "src/a.py") == hashlib.sha256(b"none\nsrc/a.py").hexdigest()


def test_clean_flattens_and_neutralizes_one_text() -> None:
    from factory.verify.comment import clean

    assert "`" not in clean("a`b`c")
    assert "\n" not in clean("a\nb\r\nc") and "\x00" not in clean("a\x00b")
    assert len(clean("x" * 5000)) == 1500
