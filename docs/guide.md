# Guia da agentic-factory

Você conversa, e a factory entrega a feature revisada, testada e instalada no seu Mac.

## Instalar, uma vez

Você precisa de um Mac com [Claude Code](https://code.claude.com/docs/en/setup), [Orca](https://orca.dev) e
[gh](https://cli.github.com/). Abra o terminal e rode:

```sh
curl -fsSL https://raw.githubusercontent.com/nelsonfrugeri-tech/agentic-factory/v0.1.0/installer/install.sh | sh
```

O instalador:

- diz o que falta no seu Mac e como resolver;
- mostra cada mudança antes de fazer, e guarda uma cópia do que mudar;
- põe um plugin no Claude Code. Nenhum arquivo entra nos seus projetos.

Se o GitHub precisar de mais uma permissão, ele mostra o comando. Depois, abra uma conversa nova.

Para atualizar, termine ou cancele o trabalho em andamento e rode o comando da versão nova.

## Conversar

Abra o Claude Code na pasta do projeto e peça com as suas palavras. Se quiser uma conversa só de planejamento, abra com
`claude --agent factory:discoverer`.

| Você quer | Diga, por exemplo |
|---|---|
| Saber se está tudo certo | "A factory está pronta para usar? O que falta?" |
| Preparar um projeto | "Prepare este projeto para a factory." |
| Começar uma feature | "Quero que o app liste os pedidos atrasados. Vamos planejar." |
| Mudar o plano | "O limite está alto. Use no máximo 3 rodadas." |
| Aprovar o plano | "O plano está bom. Quero aprovar." |
| Acompanhar | "Como está o trabalho? Quem está ativo agora?" |
| Falar com um agente | "Pergunte ao reviewer por que ele reprovou." |
| Parar ou voltar | "Pause o trabalho." · "Pode continuar." |
| Responder a uma parada | "O que está esperando por mim?" |
| Ver a segurança | "Abra o relatório de segurança." |
| Entender uma falha | "Procure no histórico por que o teste caiu." |

## O que esperar

1. **Preparação.** Você recebe um PR com os arquivos da factory e o CI. Ele não muda o código do produto. Revise e
   faça o merge.
2. **Plano.** A conversa gera a spec, o plano, as tarefas e o time. Nada é construído antes da sua aprovação.
3. **Aprovação.** Aparece um formulário. Só ele aprova: escrever "aprovado" na conversa ou no terminal não vale.
4. **Construção.** Os agentes aparecem no Orca, cada um no próprio terminal. Você pode ler tudo. Com o developer e o
   tester, pode escrever durante o trabalho. Com o reviewer e o security, depois do veredito.
5. **Entrega.** Depois do merge, a feature é instalada e testada no Mac. Se falhar, a versão anterior volta.

Se algo sair do previsto, a factory para, explica e pergunta. Se a conversa estiver fechada, ela espera você voltar.

## Fora desta entrega

- Codex. A conversa e os agentes usam o Claude Code.
- Agentes abrindo portas locais. Projeto que precisa subir um servidor para ser testado ainda não funciona.
- Projetos que não sejam Python com `uv.lock` e `pytest` e remoto no GitHub.
- Linux e Windows.

## Tirar

Rode `factory uninstall` e siga o que ele mostra no fim. Sai só o que a factory pôs, e o que você mudou depois fica. Os
seus trabalhos anteriores só são apagados se você confirmar. Se algo parecer errado, `factory doctor` diz o que falta e
como resolver.
