# Guia da agentic-factory

Você conversa, e a factory entrega a feature revisada e testada em uma branch do seu projeto.

## Instalar, uma vez

Você precisa de um Mac com [Claude Code](https://code.claude.com/docs/en/setup), [Orca](https://orca.dev) e
[gh](https://cli.github.com/). Abra o terminal e rode:

```sh
curl -fsSL https://nelsonfrugeri-tech.github.io/agentic-factory | sh
```

Ele pergunta a pasta da factory, em quais harnesses instalar, se quer o histórico local e, se faltar, se quer entrar no
GitHub. Depois mostra um resumo. Nada é instalado antes da sua confirmação, a não ser o `uv`, um programa de apoio, que
tem aviso próprio. Nenhum arquivo entra nos seus projetos.

Se faltar algo no seu Mac, ele diz o que é e como resolver. No fim, abra uma conversa nova.

Para atualizar, termine ou cancele o trabalho em andamento e rode o mesmo comando.

## Conversar

Abra o Claude Code na pasta do projeto e peça com as suas palavras. Se quiser uma conversa só de planejamento, abra com
`claude --agent agentic-factory:architect-factory`.

| Você quer | Diga, por exemplo |
|---|---|
| Saber se está tudo certo | "A factory está pronta para usar? O que falta?" |
| Preparar um projeto | "Prepare este projeto para a factory." |
| Começar uma feature | "Quero que o app liste os pedidos atrasados. Vamos planejar." |
| Mudar o plano | "O limite está alto. Use no máximo 3 rodadas." |
| Aprovar o plano | "O plano está bom. Quero aprovar." |
| Acompanhar | "Como está o trabalho? Quem está ativo agora?" |
| Falar com um agente | "Pergunte ao reviewer-factory por que ele reprovou." |
| Parar ou voltar | "Pause o trabalho." · "Pode continuar." |
| Responder a uma parada | "O que está esperando por mim?" |
| Ver a segurança | "Abra o relatório de segurança." |
| Entender uma falha | "Procure no histórico por que o teste caiu." |

## O que esperar

1. **Preparação.** Você recebe uma branch local com os arquivos da factory. Ela não muda o código do produto. Revise e
   junte à sua.
2. **Plano.** A conversa gera a spec, o plano, as tarefas e o time. Nada é construído antes da sua aprovação.
3. **Aprovação.** Aparece um formulário. Só ele aprova: escrever "aprovado" na conversa ou no terminal não vale.
4. **Construção.** Os agentes aparecem no Orca, cada um no próprio terminal. Você pode ler tudo. Com o
   developer-factory e o tester-factory, pode escrever durante o trabalho. Com o reviewer-factory e o security-factory,
   depois do veredito.
5. **Entrega.** A feature fica pronta em uma branch `factory/<número>`, no seu repositório. A factory não envia nada e
   não mexe na sua pasta nem na branch principal. A mensagem final diz como juntar, com `git merge`, e o que não foi
   verificado. Se você desistir no meio, a branch fica com o que já foi feito.

Se algo sair do previsto, a factory para, explica e pergunta. O trabalho continua com a conversa fechada. Se algo
precisar de você, ele espera.

## Fora desta entrega

- Codex. A conversa e os agentes usam o Claude Code.
- Agentes abrindo portas locais. Projeto que precisa subir um servidor para ser testado ainda não funciona.
- Projetos que não sejam Python com `uv.lock` e `pytest`.
- Linux e Windows.

## Tirar

Rode `factory uninstall`. Sai o que a factory pôs, inclusive o programa. Seus trabalhos só são apagados se você confirmar.
Para trocar a pasta da factory, tire e instale de novo.

Se algo parecer errado, `factory doctor` diz o que falta e como resolver.
