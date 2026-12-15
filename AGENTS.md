# agentic-factory

Fábrica de software com agentes de IA. Leia antes de mudar: `docs/contracts.md`, `docs/decisions.md`,
`src/factory/contracts.py` e `specs/004-builder-e-architect/`, que substitui em parte as specs 001 a 003.

## Comandos

| Ação | Comando |
|---|---|
| Instalar | `uv sync` |
| Testar | `uv run pytest` |
| Tipos | `uv run mypy` |
| Lint | `uv run ruff check` e `uv run ruff format --check` |

## Regras

- `contracts.py` e `docs/contracts.md` mudam só por decisão registrada em `docs/decisions.md`.
- Cada módulo importa só o que a tabela de `docs/contracts.md` permite.
- Falha, demora ou saída inválida nunca contam como aprovação.
- "Não informado" é `None`, e nunca zero.
- O repositório é público: sem segredo, e-mail, caminho pessoal ou conversa de agente.
- Teste usa pasta temporária e programas falsos. Nunca toca `~/.claude`, `~/.codex`, Orca, GitHub ou Langfuse reais.
- Dependência nova segue `defaults/access.yml` e precisa de justificativa.
