"""Leitura defensiva de dados já carregados de YAML ou JSON. Todo erro diz arquivo, campo e como corrigir."""

from __future__ import annotations

from collections.abc import Collection, Mapping

from factory.contracts import InvalidContractError


def problem(file: str, field: str, what: str, fix: str) -> str:
    return f"{file}, campo {field}: {what} Como corrigir: {fix}"


def fail(file: str, field: str, what: str, fix: str) -> InvalidContractError:
    return InvalidContractError(problem(file, field, what, fix))


class Reader:
    """Confere tipo e presença. `file` é só o nome mostrado na mensagem."""

    def __init__(self, file: str) -> None:
        self.file = file

    def mapping(self, value: object, field: str) -> Mapping[str, object]:
        if not isinstance(value, Mapping) or not all(isinstance(k, str) for k in value):
            raise fail(self.file, field, "esperava um bloco com chaves.", "escreva `chave: valor` neste campo.")
        return value

    def sequence(self, value: object, field: str) -> list[object]:
        if not isinstance(value, list):
            raise fail(self.file, field, "esperava uma lista.", "escreva uma lista, mesmo que vazia: `[]`.")
        return value

    def text(self, value: object, field: str, *, allow_empty: bool = False) -> str:
        if not isinstance(value, str):
            raise fail(self.file, field, "esperava texto.", "escreva o valor entre aspas.")
        if not allow_empty and not value.strip():
            raise fail(self.file, field, "o texto está vazio.", "preencha o campo.")
        return value

    def integer(self, value: object, field: str, *, minimum: int = 0) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise fail(self.file, field, "esperava um número inteiro.", "escreva só o número, sem aspas.")
        if value < minimum:
            raise fail(self.file, field, f"o valor {value} é menor que {minimum}.", f"use {minimum} ou mais.")
        return value

    def keys(
        self, data: Mapping[str, object], field: str, required: Collection[str], optional: Collection[str] = ()
    ) -> None:
        for key in required:
            if key not in data:
                raise fail(self.file, f"{field}.{key}" if field else key, "falta o campo.", "acrescente o campo.")
        allowed = {*required, *optional}
        for key in data:
            if key not in allowed:
                raise fail(
                    self.file,
                    f"{field}.{key}" if field else key,
                    "campo desconhecido.",
                    f"remova o campo. Os aceitos aqui são: {', '.join(sorted(allowed))}.",
                )
