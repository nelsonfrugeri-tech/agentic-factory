Status: Partially superseded by 004
Owner: @nelsonfrugeri-tech
Last updated: 2026-12-13
Parent: [001-agentic-factory](../001-agentic-factory/spec.md)

### Goal

Permitir que uma pessoa instale a factory inteira com um comando `curl` e saiba onde cada parte fica. Serve para
separar o que é do produto dela do que é da factory. O resultado é observado quando, em um Mac com Claude Code, Orca e
`gh`, um comando deixa a factory pronta para receber "prepare este projeto".

### Módulos

| Módulo | O que tem | Onde fica | Quem muda |
|---|---|---|---|
| `installer` | o `curl` e o `factory install` | roda no Mac | a factory |
| `agent-kit` | agentes, skills e hooks, em formato de plugin | no Mac, fora do projeto | a factory |
| `spec-kit` | spec-kit do GitHub com os templates e comandos da factory | no projeto | a factory entrega; a pessoa escreve as specs |
| `project-kit` | `factory.yml`, CI e bloco no `AGENTS.md` | no projeto | a pessoa |
| `engine` | MCP, executor, registro, adaptadores e verificações | no Mac, fora do projeto | a factory |
| `hub` | login, versões e skills por MCP remoto | nuvem | entrega futura |

### Acceptance criteria

- [ ] M-01: um comando `curl` em um Mac instala a versão fixada e abre o instalador. Em outro sistema, explica e não
  muda nada. Download cortado no meio não executa nada pela metade.
- [ ] M-02: o instalador pergunta o harness em uma lista de marcar. Nesta entrega só o Claude Code pode ser escolhido;
  o Codex aparece na lista como futuro, sem poder ser marcado.
- [ ] M-03: falta de Claude Code, Orca ou `gh` é explicada com o passo para resolver. O instalador não instala esses
  programas. O `uv`, se faltar, ele instala depois de avisar.
- [ ] M-04: o Claude Code recebe um plugin `agentic-factory`, no escopo da pessoa, com o MCP, o discoverer e as skills da
  conversa. Os outros agentes não aparecem na conversa.
- [ ] M-05: o PR de preparação não leva agente nem skill de agente para o projeto.
- [ ] M-06: arquivo do `agent-kit` diferente da versão oficial impede a abertura de qualquer agente, e a pessoa recebe
  o comando que restaura.
- [ ] M-07: "prepare este projeto" coloca `spec-kit` e `project-kit` no projeto, por PR.
- [ ] M-08: dá para repetir, atualizar, diagnosticar e desfazer. O que a pessoa tinha antes volta como estava.
- [ ] M-09: cada módulo tem a própria pasta, com uma página curta que diz o que é, onde fica e quem muda.
- [ ] M-10: o comando é `curl -fsSL https://nelsonfrugeri-tech.github.io/agentic-factory | sh`, sem opções. O endereço
  é sempre de uma conta nossa: quem controla o endereço controla o que roda no Mac.
- [ ] M-11: o instalador pergunta a pasta raiz. O padrão é `~/agentic-factory`, e Enter confirma. O programa, os agentes
  e os dados ficam todos nela. Pasta recusada explica o motivo e pergunta de novo.
- [ ] M-12: ele também pergunta se a pessoa quer o histórico local (padrão: não) e, só se faltar login, se quer entrar
  no GitHub agora. Nada mais é perguntado: modelos, limites e projeto ficam para a conversa.
- [ ] M-13: antes de mudar algo, mostra um resumo e pede confirmação. Cancelar em qualquer pergunta não muda nada. A
  exceção é o `uv`, que tem o próprio aviso.

### Invariants

- Nenhum segredo passa pelo `curl` nem pela conversa.
- O conteúdo do projeto da pessoa não sai do Mac por causa da instalação.
- O hash protege de acidente e dos próprios agentes. Ele não impede o dono da máquina de burlar.

### Out of scope

- `hub`, login e skills por MCP remoto.
- Codex, Linux e Windows.
- Versão própria e repositório próprio por módulo.

### Notes and prior art

- Fato: skills por MCP existem em beta no Claude Code e não funcionam em `claude -p`, usado pelo reviewer e pelo
  security. Agentes e hooks só chegam por plugin ou arquivo. Fonte:
  [MCP](https://code.claude.com/docs/en/mcp#use-skills-from-mcp-servers) e
  [plugins](https://code.claude.com/docs/en/plugins/components.md), lidas em 2026-12-12.
- Muda a spec 002: o registro do MCP no Claude Code passa a ser pelo plugin, e a escolha do Codex sai desta entrega
  (AC-25 e AC-27).
