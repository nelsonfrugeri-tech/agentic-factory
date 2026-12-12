# installer

## O que é
O `install.sh`, que o `curl` baixa. Ele confere o Mac, instala a versão fixada e abre o `factory install`, que faz as
perguntas e mostra cada mudança. A segunda parte está em `src/factory/setup/`.

## Onde fica
Roda no Mac da pessoa, uma vez, e nada dele fica no projeto dela.

## Quem muda
A factory. A versão no script é a mesma do `pyproject.toml`, e cada versão é uma tag protegida no GitHub.
