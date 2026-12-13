# installer

## O que é
O `install.sh`, que o `curl` baixa. Ele confere o Mac e abre, em uma pasta temporária, o `factory install`, que faz as
perguntas, mostra o resumo e só então instala. A segunda parte está em `src/factory/setup/`.

## Onde fica
Roda no Mac da pessoa, uma vez, e nada dele fica no projeto dela.

## Quem muda
A factory. Uma tag de versão publica o script no endereço do `curl`, com o commit gravado dentro dele (`pages.yml`).
