# Tarefas: 003-listar-itens

Contrato: [spec.md](spec.md) · Plano: [plan.md](plan.md) · Total: 4 tarefas

Formato: `- [ ] T### [P] (AC-##) Ação com caminho do arquivo`. `[P]` marca tarefa paralelizável.

## Fase 1: preparação

- [ ] T001 Confirmar que `uv sync` instala o projeto, em `pyproject.toml`

## Fase 2: critérios de aceitação

- [ ] T002 (AC-01) Criar o comando `ver` em `src/lista/cli.py`
- [ ] T003 (AC-02) Recusar nome com `..` em `src/lista/cli.py` e testar em `tests/test_ver.py`

## Fase 3: acabamento e gates

- [ ] T004 Rodar os gates do projeto e anotar o que não foi verificado, em `README.md`

## Cobertura dos critérios

| Critério | Tarefas | Como se verifica |
|---|---|---|
| AC-01 | T002 | cenário S-01 |
| AC-02 | T003 | cenário S-02 |

## Ordem e dependências

T002 vem antes de T003, porque os dois mexem em `src/lista/cli.py`.
