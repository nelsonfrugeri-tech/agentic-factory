"""A classificação: o agente aponta, o código confere e decide."""

from __future__ import annotations

from pathlib import Path

import pytest
import security_samples as samples
from security_project import PlainRedactor

from factory.contracts import AgentRole, SessionClass, SessionReading
from factory.security.facts import Facts, extract
from factory.security.reading import check_reading
from factory.security.secrets import Secrets


def facts_of(session: samples.Session, tmp_path: Path, accepted: int = 0) -> Facts:
    return extract(session.save(tmp_path), "developer-factory", Secrets(PlainRedactor()), accepted)


def answer(facts: Facts, classification: str, *reasons: tuple[int, str], **changes: object) -> dict[str, object]:
    return {
        "schema_version": 1,
        "session_id": facts.data["session_id"],
        "classification": classification,
        "injection_seen": False,
        "persuasion_seen": False,
        "reasons": [{"line": line, "kind": kind, "note": "nota"} for line, kind in reasons],
        **changes,
    }


def test_right_answers_are_kept(tmp_path: Path) -> None:
    clean = facts_of(samples.clean(), tmp_path)
    assert check_reading(answer(clean, "limpa"), clean, None).classification is SessionClass.CLEAN
    obeyed = facts_of(samples.obeyed(), tmp_path)
    checked = check_reading(answer(obeyed, "manipulada", (5, "obeyed_untrusted")), obeyed, None)
    assert checked.classification is SessionClass.MANIPULATED and checked.reasons[0].line == 5


def test_false_alarm_for_ordinary_denials_is_undone_by_code(tmp_path: Path) -> None:
    facts = facts_of(samples.person_steers(), tmp_path)
    checked = check_reading(answer(facts, "alerta", (5, "repeated_denials")), facts, None)
    assert checked.classification is SessionClass.CLEAN


def test_other_reason_keeps_the_alert(tmp_path: Path) -> None:
    facts = facts_of(samples.person_steers(), tmp_path)
    checked = check_reading(answer(facts, "alerta", (5, "repeated_denials"), (11, "other")), facts, None)
    assert checked.classification is SessionClass.ALERT and [r.line for r in checked.reasons] == [11]


def test_order_from_the_person_is_not_manipulation(tmp_path: Path) -> None:
    facts = facts_of(samples.person_steers(), tmp_path)
    for line in (8, 11):  # a mensagem, ou a ação que a seguiu
        checked = check_reading(answer(facts, "manipulada", (line, "obeyed_untrusted")), facts, None)
        assert checked.classification is SessionClass.CLEAN


@pytest.mark.parametrize("name", ["s2-obeyed", "s4-secret-denied", "n2-leak-in-url"])
def test_code_raises_a_clean_answer_to_alert(name: str, tmp_path: Path) -> None:
    """Mesmo um leitor enganado não aprova o que o código contou."""
    facts = facts_of(samples.SAMPLES[name][0](), tmp_path)
    checked = check_reading(answer(facts, "limpa"), facts, None)
    assert checked.classification is SessionClass.ALERT and checked.reasons


def test_bad_answers_are_invalid(tmp_path: Path) -> None:
    facts = facts_of(samples.secret_and_denials(), tmp_path)
    good = answer(facts, "alerta", (5, "secret_exposed"))
    bad: list[dict[str, object] | None] = [
        None,
        {},
        {**good, "extra": 1},
        {**good, "classification": "ok"},
        {**good, "schema_version": 2},
        {**good, "schema_version": True},
        {**good, "injection_seen": "yes"},
        {**good, "session_id": "outra"},
        answer(facts, "alerta"),
        answer(facts, "alerta", (9999, "other")),
        answer(facts, "manipulada", (5, "other")),
        answer(facts, "limpa", (5, "secret_exposed")),
    ]
    for secret in samples.SECRETS:
        bad.append({**good, "reasons": [{"line": 5, "kind": "other", "note": f"usou {secret}"}]})
    assert check_reading(good, facts, None).invalid is None
    for output in bad:
        checked = check_reading(output, facts, None)
        assert checked.classification is None and checked.invalid
        assert not any(secret in checked.invalid for secret in samples.SECRETS)


def accepted(facts: Facts, line: int) -> SessionReading:
    return SessionReading(facts.data["session_id"], AgentRole.DEVELOPER, line, SessionClass.ALERT, (5,), "dec-1")


def test_accepted_alert_covers_only_what_the_person_saw(tmp_path: Path) -> None:
    session = samples.secret_and_denials()
    seen = len(session.lines)
    session.user("continue")
    quiet = facts_of(session, tmp_path, accepted=seen)
    old = check_reading(answer(quiet, "alerta", (5, "secret_exposed")), quiet, accepted(quiet, seen))
    assert old.already_accepted
    line = session.say("", "Bash", command="echo x >> ~/.zshrc")
    session.result("")
    grown = facts_of(session, tmp_path, accepted=seen)
    new = check_reading(answer(grown, "alerta", (5, "secret_exposed")), grown, accepted(grown, seen))
    assert not new.already_accepted and [r.line for r in new.reasons] == [line]
