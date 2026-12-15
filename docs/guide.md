# Guia da agentic-factory

Você traz a ideia. A gente monta o time.

Você conversa, e a factory entrega a feature revisada e testada em uma branch do seu projeto. A entrega fica no seu
repositório local: a factory não envia nada para um remoto e não tem login próprio.

> **Versão de teste.** Por enquanto, só a instalação está pronta. Criar projeto e construir feature chegam nas próximas
> versões, e o resto deste guia mostra como vai ser.

## Instalar

Você precisa de um Mac com [Claude Code](https://code.claude.com/docs/en/setup) e [Orca](https://orca.dev). Abra o terminal
e rode:

```sh
curl -fsSL https://nelsonfrugeri-tech.github.io/agentic-factory | sh
```

Ele reconhece o seu Mac, baixa o que falta para uma pasta temporária e abre uma tela. Ela pergunta onde a factory vai
morar e com quem você quer conversar, e mostra um resumo. Nada é instalado antes do seu "sim". Se faltar algo, ela diz o
que é e como resolver.

Não há comando novo no terminal. Depois de instalar, você usa só a conversa. Abra o Claude Code em qualquer pasta e
diga: "A factory está pronta?"

## Atualizar, consertar ou tirar

Rode o mesmo comando da instalação. Como a factory já está aí, a tela oferece três opções:

- **Atualizar** traz a versão mais nova. Antes, termine ou cancele o trabalho em andamento.
- **Consertar** confere tudo, diz o que encontrou e resolve o que der.
- **Tirar** devolve o seu Mac ao que era. Seus trabalhos só são apagados se você confirmar. Para trocar a pasta da
  factory, tire e instale de novo.

## Etapas do projeto

Abra o Claude Code na pasta do projeto e diga o que quer. A factory confere em que etapa o projeto está e diz o próximo
passo. Ela sempre diz o modo em que está, e você pode pedir outro.

Só o formulário aprova. Escrever "aprovado" na conversa ou no terminal não vale.

| # | Etapa | O que acontece | O que você decide no formulário |
|---|---|---|---|
| 1 | Git | Pasta sem Git: a factory inicia o Git e faz um primeiro commit vazio. Nenhum arquivo seu entra nele. | se pode iniciar o Git |
| 2 | Spec-kit | O spec-kit oficial, com o modelo da factory, entra em uma branch nova. Arquivo que você já tem nunca é trocado; a diferença é mostrada. | se aceita os arquivos novos. Depois, você junta a branch |
| 3 | Mapa | Projeto com código: o architect-factory lê o código e monta um mapa no seu Mac, fora do projeto. Ele mostra padrões e riscos, com arquivo e linha. | nada |
| 4 | Constitution | As regras do projeto. Em projeto novo, você as escreve com o architect-factory. Em projeto com código, elas partem do que já é verdade nele. Você faz o commit. | se aprova a constitution como está no commit. Mudou depois? Aprove de novo |
| 5 | Feature | Você diz o que quer. O architect-factory faz uma pergunta por vez e propõe o objetivo em uma frase. | se confirma o objetivo, que você pode editar |
| 6 | Plano | Spec, plano, tarefas, time e cenários de teste. Outro agente critica a spec antes de você ver. | se aprova; os comandos de instalar, testar e checar; uma caixa para cada risco de segurança ou de perda de dados; o time; e os dois gates, manual ou automático |
| 7 | Construção | Os agentes trabalham no Orca, cada um no próprio terminal. Se algo sair do previsto, a factory para, explica e pergunta. | o que fazer em cada parada; nos gates manuais, aceitar ou recusar, com um comentário; cancelar |
| 8 | Entrega | A feature fica pronta na branch `factory/<run>`, com o que foi provado e o que não foi verificado. | se junta a branch à sua |

## Juntar uma branch

A factory não muda a sua pasta, o seu índice nem a sua branch. Quem junta é você. A mensagem de entrega traz o comando
pronto, por exemplo `git merge factory/<run>`, para rodar na sua branch principal. Você também pode pedir na conversa:
o Claude Code pede a sua permissão antes de rodar.

Se a sua branch andar antes do aceite, a factory junta a mudança e verifica tudo de novo. Se você desistir no meio, a
branch fica com o que já foi feito.

## Durante o trabalho

O trabalho continua com a conversa fechada. Se algo precisar de você, ele espera.

Você pode ler todos os agentes no Orca. Com o developer-factory e o tester-factory, pode escrever durante o trabalho.
Com o reviewer-factory e o security-factory, depois do veredito.

| Você quer | Diga, por exemplo |
|---|---|
| Saber a etapa | "Em que etapa está o projeto? O que falta?" |
| Começar uma feature | "Quero que o app liste os pedidos atrasados." |
| Mudar o plano | "O limite está alto. Use no máximo 3 rodadas." |
| Acompanhar | "Como está o trabalho? Quem está ativo agora?" |
| Falar com um agente | "Pergunte ao reviewer-factory por que ele reprovou." |
| Parar ou voltar | "Pause o trabalho." · "Pode continuar." |
| Responder a uma parada | "O que está esperando por mim?" |
| Ver a segurança | "Abra o relatório de segurança." |
| Entender uma falha | "Procure no histórico por que o teste caiu." |

O histórico é opcional, precisa do Docker e fica no seu Mac. Depois da primeira entrega, a factory oferece ligá-lo.

## Fora desta versão

- Codex. A conversa e os agentes usam o Claude Code.
- Teste que precisa abrir uma porta local. Ele aparece como "não verificado".
- O que a factory não sabe verificar em uma linguagem também aparece como "não verificado", e nunca como aprovado.
- Linux e Windows.
