# team-factory

## O que é
Os agentes e as skills da factory, em texto neutro de harness e de modelo. O `architect-factory` e as skills dele formam a
conversa com a pessoa. Os outros agentes trabalham dentro de um run.

## Onde fica
No Mac da pessoa, dentro do pacote instalado, fora do projeto dela. A parte da conversa vai ao plugin `agentic-factory`,
gerado em `claude-plugin/`. Os outros agentes só a factory abre, a cada etapa. Nenhum deles aparece na conversa.

## Quem muda
A factory. Mudar um arquivo aqui, depois de instalado, impede a abertura dos agentes: o comando que restaura aparece
na mensagem. Para alterar o pacote, mude o repositório e publique uma versão nova.
