"""Formato comum das respostas: {"ok": true, "data"} ou {"ok": false, "error"}. As mensagens são lidas pela pessoa."""

from __future__ import annotations

import dataclasses
import json
import logging
import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Final

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.shared.exceptions import MCPError
from mcp_types import CallToolResult, InputRequiredResult, TextContent
from pydantic import ValidationError

from factory.contracts import (
    ErrorCode,
    FactoryError,
    InvalidContractError,
    NextStep,
    StaleShaError,
    TransientError,
    UnknownOutcomeError,
)

Data = dict[str, Any]  # alias simples: com "type", o SDK embrulharia a resposta em "result"

# Caracteres de controle e de direção de texto poderiam mudar o que a pessoa vê no form.
_UNSAFE: Final = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f​-‏ -‮⁦-⁩]")
_LOG: Final = logging.getLogger(__name__)


class ToolFailure(ToolError):
    """Recusa prevista. A mensagem diz o que houve e o que a pessoa pode fazer.

    `next_step` vai junto quando o projeto está em outra etapa: a skill lê o código e vai para lá.
    """

    def __init__(
        self, code: ErrorCode, message: str, *, retryable: bool = False, next_step: NextStep | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.next_step = next_step


class FactoryServer(MCPServer[Any]):
    """Transforma toda falha em resposta no formato da factory. Nenhuma falha vira sucesso."""

    async def call_tool(
        self, name: str, arguments: dict[str, Any], context: Context[Any, Any] | None = None
    ) -> CallToolResult | InputRequiredResult:
        try:
            return await super().call_tool(name, arguments, context)
        except MCPError:
            _LOG.warning("o form de %s falhou no programa de conversa", name)
            return failed(ToolFailure(ErrorCode.NOT_CONFIRMED, "O formulário não foi respondido. Nada mudou."))
        except ToolError as error:
            return failed(_explain(error))


@contextmanager
def wrong_state() -> Iterator[None]:
    """O registro recusou a escrita porque o run ou a etapa está em outra situação."""
    try:
        yield
    except InvalidContractError as error:
        raise ToolFailure(ErrorCode.WRONG_STATE, f"Não dá para fazer isto agora: {error}.") from error


def ok(**data: Any) -> Data:
    return {"ok": True, "data": plain(data)}


def plain(value: Any) -> Any:
    """Só tipos de JSON. None continua None: quer dizer "não informado"."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {item.name: plain(getattr(value, item.name)) for item in dataclasses.fields(value)}
    if isinstance(value, Mapping):
        return {str(plain(key)): plain(item) for key, item in value.items()}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat(timespec="milliseconds")
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Sequence) and not isinstance(value, str):
        return [plain(item) for item in value]
    return value


def clean(text: str, limit: int = 2000) -> str:
    """Texto escrito por agente ou projeto, pronto para aparecer em um form."""
    text = _UNSAFE.sub("", text)
    return text if len(text) <= limit else f"{text[:limit]}… (texto cortado; peça o status do run para ver tudo)"


def _explain(error: ToolError) -> ToolFailure:
    cause = error.__cause__
    if isinstance(cause, ToolFailure):
        return cause
    if isinstance(cause, ValidationError):
        fields = sorted({".".join(map(str, item["loc"])) for item in cause.errors()})
        return ToolFailure(ErrorCode.INVALID_INPUT, f"Parâmetro ausente ou inválido: {', '.join(fields)}.")
    if isinstance(cause, StaleShaError):
        text = "O assunto mudou enquanto o formulário estava aberto. Nada foi gravado; peça para ver de novo."
        return ToolFailure(ErrorCode.STALE_SUBJECT, text, retryable=True)
    if isinstance(cause, UnknownOutcomeError):
        return ToolFailure(ErrorCode.TIMEOUT, f"Não sei se a ação terminou: {cause}. Peça o status antes de repetir.")
    if isinstance(cause, TransientError):
        return ToolFailure(ErrorCode.UNAVAILABLE, f"Indisponível agora: {cause}. Tente de novo.", retryable=True)
    if isinstance(cause, FactoryError):
        return ToolFailure(ErrorCode.INVALID_INPUT, str(cause))
    if type(cause) is ToolError:  # o SDK recusou o conteúdo do form
        text = "A resposta do formulário veio incompleta ou inválida. Nada foi gravado."
        return ToolFailure(ErrorCode.NOT_CONFIRMED, text, retryable=True)
    if cause is None:
        return ToolFailure(ErrorCode.NOT_FOUND, "Essa ferramenta não existe neste servidor.")
    _LOG.error("falha inesperada", exc_info=cause)
    return ToolFailure(
        ErrorCode.UNAVAILABLE, f"Falha inesperada na factory ({type(cause).__name__}). Nada foi aprovado."
    )


def failed(failure: ToolFailure) -> CallToolResult:
    error: Data = {"code": failure.code.value, "message": str(failure), "retryable": failure.retryable}
    if failure.next_step is not None:
        error["next_step"] = failure.next_step.value
    body: Data = {"ok": False, "error": error}
    text = TextContent(type="text", text=json.dumps(body, ensure_ascii=False))
    return CallToolResult(content=[text], structured_content=body, is_error=True)
