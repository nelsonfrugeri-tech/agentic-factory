# installer

## O que é
O `install.sh`, que o `curl` baixa. Ele reconhece o Mac, baixa o que falta para uma pasta temporária e abre a tela que
instala, atualiza, conserta ou tira a factory. A tela está em `src/factory/setup/`.

## Onde fica
Roda no Mac da pessoa, e nada dele fica no PATH nem no projeto dela.

## Quem muda
A factory. Uma tag de versão publica o script no endereço do `curl`, com o commit gravado dentro dele (`pages.yml`).
