Status: Draft
Owner: @pessoa-exemplo
Last updated: 2026-12-12
Parent: Nenhum (spec raiz)

### Goal

Quem usa a ferramenta de linha de comando `lista` quer ver os itens que guardou. Hoje só dá para adicionar. O
resultado se observa ao pedir a lista e ver cada item, um por linha.

### Acceptance criteria

- [ ] AC-01: com 3 itens guardados, `lista ver` mostra 3 linhas e sai com 0.
- [ ] AC-02: `lista ver` recusa um nome de arquivo com `..` e sai com 2, sem ler fora da pasta de dados.

### Invariants

- Nenhum comando lê ou grava fora da pasta de dados.

### In scope

- O comando `lista ver`.

### Out of scope

- Editar ou apagar itens.

Se o trabalho exigir algo desta lista, o agente para e registra o motivo.

### Definition of done

- [ ] Todos os critérios verificados, com evidência na entrega.
- [ ] `uv run pytest`, `uv run mypy src` e `uv run ruff check` passam no CI.
- [ ] A entrega diz o que não foi verificado.

### Notes and prior art

- Fato: o comando `lista add` já grava um item por linha em `dados/itens.txt`; ver `src/lista/cli.py`.

### Open questions

- Nenhuma.
