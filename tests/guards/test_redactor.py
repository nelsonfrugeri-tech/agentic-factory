"""Os valores abaixo são falsos e montados em partes, para nenhum scanner os confundir com segredo real."""

from __future__ import annotations

import time

import pytest

from factory.guards import TextRedactor

GITHUB = "gh" + "p_" + "a1B2" * 9
AWS = "AK" + "IA" + "ABCD1234EFGH5678"
LANGFUSE = "sk-" + "lf-" + "0a1b2c3d-1111-2222-3333-444455556666"
JWT = "ey" + "J" + "hbGciOiJI" + "." + "eyJzdWIiOiIx" + "." + "c2lnbmF0dXJl"
PASSWORD = "correto-" + "cavalo-42"


@pytest.mark.parametrize("value", [GITHUB, AWS, LANGFUSE, JWT])
def test_known_formats_are_hidden(value: str) -> None:
    out = TextRedactor().redact(f"antes {value} depois")
    assert value not in out
    assert out.startswith("antes ") and out.endswith(" depois")


def test_private_key_block_is_hidden_entirely() -> None:
    begin, end = "-----BEGIN RSA " + "PRIVATE KEY-----", "-----END RSA " + "PRIVATE KEY-----"
    out = TextRedactor().redact(f"x\n{begin}\nMIIabc\ndef\n{end}\ny")
    assert "MIIabc" not in out and "def" not in out
    assert out.endswith("\ny")


def test_truncated_private_key_is_hidden_to_the_end() -> None:
    out = TextRedactor().redact("-----BEGIN " + "PRIVATE KEY-----\nMIIabc\ndef")
    assert "MIIabc" not in out and "def" not in out


@pytest.mark.parametrize(
    "text",
    [
        f"DB_PASSWORD={PASSWORD}",
        f'"api_key": "{PASSWORD}"',
        f"password: '{PASSWORD}'",
        f"https://maria:{PASSWORD}@example.org/x",
        f"Authorization: Bearer {PASSWORD}",
    ],
)
def test_assigned_secret_is_hidden_and_remembered(text: str) -> None:
    redactor = TextRedactor()
    assert PASSWORD not in redactor.redact(text)
    assert PASSWORD not in redactor.redact(f"depois ela digitou {PASSWORD} no terminal")


def test_copy_before_the_assignment_is_hidden_in_the_same_text() -> None:
    assert PASSWORD not in TextRedactor().redact(f"usei {PASSWORD}\nexport TOKEN={PASSWORD}")


def test_learn_accepts_a_bare_value() -> None:
    redactor = TextRedactor()
    redactor.learn(PASSWORD)
    assert redactor.redact(f"[{PASSWORD}]") == "[" + redactor.redact(PASSWORD) + "]"


def test_learn_accepts_a_text_with_secrets_without_hiding_all_of_it() -> None:
    redactor = TextRedactor()
    redactor.learn(f"LANGFUSE_HOST=http://localhost:3000\nLANGFUSE_SECRET_KEY={PASSWORD}\n")
    assert redactor.redact(f"LANGFUSE_HOST e {PASSWORD}").startswith("LANGFUSE_HOST e ")
    assert PASSWORD not in redactor.redact(PASSWORD)


def test_learned_value_is_hidden_when_escaped_in_json_or_url() -> None:
    redactor = TextRedactor()
    redactor.learn('ab"c/d e&f-12345')
    assert "c/d" not in redactor.redact('{"x": "ab\\"c/d e&f-12345"}')
    assert "12345" not in redactor.redact("https://example.org/?q=ab%22c%2Fd%20e%26f-12345")


def test_common_words_are_not_learned() -> None:
    redactor = TextRedactor()
    for word in ("", "  ", "true", "senha", "segredo oculto"):
        redactor.learn(word)
    text = "true, a senha é um segredo oculto"
    assert redactor.redact(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "nada a esconder",
        f"TOKEN={PASSWORD} e {GITHUB}{AWS}",
        f"x{GITHUB} password=[segredo oculto]",
        f"https://a:{PASSWORD}@h/ secret: {JWT}, token = '{LANGFUSE}'",
        "token=" + "token=" + PASSWORD,
    ],
)
def test_is_idempotent(text: str) -> None:
    redactor = TextRedactor()
    once = redactor.redact(text)
    assert redactor.redact(once) == once
    assert TextRedactor().redact(once) == once


def test_ordinary_code_survives() -> None:
    text = "def tokens(input_tokens: int) -> int:\n    return input_tokens + 1  # risk_assessment_of_the_whole_module"
    assert TextRedactor().redact(text) == text


def test_function_name_next_to_a_secret_name_is_not_remembered() -> None:
    redactor = TextRedactor()
    redactor.redact("token = read_token()")
    assert redactor.redact("def read_token() -> str: ...") == "def read_token() -> str: ..."


def test_huge_text_is_fast() -> None:
    started = time.monotonic()
    TextRedactor().redact("a-" * 200_000)
    assert time.monotonic() - started < 15  # cresce em linha reta; se crescesse ao quadrado, levaria minutos
