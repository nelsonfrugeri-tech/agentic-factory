# Guia da agentic-factory

Você traz a ideia. A gente monta o time.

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

No fim, abra o Claude Code em qualquer pasta e diga: "A factory está pronta?"

## Atualizar, consertar ou tirar

Rode o mesmo comando. Como a factory já está aí, a tela oferece as três opções:

- **Atualizar** traz a versão mais nova. Antes, termine ou cancele o trabalho em andamento.
- **Consertar** confere tudo, diz o que encontrou e resolve o que der.
- **Tirar** devolve o seu Mac ao que era. Seus trabalhos só são apagados se você confirmar. Para trocar a pasta da
  factory, tire e instale de novo.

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

1. **Preparação.** Você recebe um PR com os arquivos da factory e o CI. Ele não muda o código do produto. Revise e
   faça o merge.
2. **Plano.** A conversa gera a spec, o plano, as tarefas e o time. Nada é construído antes da sua aprovação.
3. **Aprovação.** Aparece um formulário. Só ele aprova: escrever "aprovado" na conversa ou no terminal não vale.
4. **Construção.** Os agentes aparecem no Orca, cada um no próprio terminal. Você pode ler tudo. Com o
   developer-factory e o tester-factory, pode escrever durante o trabalho. Com o reviewer-factory e o security-factory,
   depois do veredito.
5. **Entrega.** Depois do merge, a feature é instalada e testada no Mac. Se falhar, a versão anterior volta.

Se algo sair do previsto, a factory para, explica e pergunta. Se a conversa estiver fechada, ela espera você voltar.

## Fora desta entrega

- Codex. A conversa e os agentes usam o Claude Code.
- Agentes abrindo portas locais. Projeto que precisa subir um servidor para ser testado ainda não funciona.
- Projetos que não sejam Python com `uv.lock` e `pytest` e remoto no GitHub.
- Linux e Windows.
