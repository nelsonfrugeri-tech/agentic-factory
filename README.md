# agentic-factory

[![factory](https://github.com/nelsonfrugeri-tech/agentic-factory/actions/workflows/factory.yml/badge.svg?branch=main)](https://github.com/nelsonfrugeri-tech/agentic-factory/actions/workflows/factory.yml)

Uma fábrica de software com agentes de IA que roda no seu Mac, dentro do Claude Code. Você conversa. Um time de
agentes escreve a spec, o plano, o código e os testes, e faz a revisão e a análise de segurança. A entrega é uma
branch pronta no seu repositório local. O merge é sempre seu.

> **Estado:** versão de teste `v0.1.0-rc.3`. A `v0.1.0` ainda não foi publicada. Hoje, só no macOS com Claude Code.

## Comece

Você precisa de:

- um Mac, Apple Silicon ou Intel;
- o [Claude Code](https://code.claude.com/docs/en/setup), na versão 2.1.319 ou mais nova;
- o [Orca](https://orca.dev), onde cada agente trabalha no próprio terminal;
- o `git`, que vem nas ferramentas da Apple.

**1. Instale.** Abra o terminal e rode:

```sh
curl -fsSL https://nelsonfrugeri-tech.github.io/agentic-factory | sh
```

O comando reconhece o seu Mac e abre uma tela no terminal. Ela pergunta a pasta da factory e o harness, mostra um
resumo e pede um "sim". Até o "sim", tudo fica em uma pasta temporária. O mesmo comando, depois, atualiza, conserta ou
tira a factory.

**2. Converse.** Abra o Claude Code em qualquer pasta e diga:

> A factory está pronta?

Não há comando novo no terminal. Daqui em diante, tudo é conversa. Para começar, abra o Claude Code na pasta do
projeto e diga o que quer, por exemplo: "Quero que o app liste os pedidos atrasados."

Na primeira vez em uma pasta, o Claude Code pergunta se você confia nela. Aceite: sem isso, o agente que programa não
abre, e a factory avisa o que fazer.

## Como funciona

```mermaid
flowchart TD
    A["Você conversa no Claude Code"] --> B["architect-factory: objetivo, spec e plano"]
    B --> C["advisor-factory critica a spec"]
    C --> D{"Você aprova o plano no form?"}
    D -- "sim" --> E["developer-factory constrói, no próprio worktree"]
    E --> F["Conferência: base, segredos, dependências e caminhos protegidos"]
    F --> G["reviewer, tester e security verificam"]
    G -- "reprovado" --> E
    G -- "aprovado" --> H{"Gates de review e UAT"}
    H -- "recusado" --> E
    H -- "aceito" --> I["Branch factory/run pronta, com o relatório"]
    I --> J["Você faz o merge"]
```

1. **Conversa.** O `builder-factory` conduz. Ele confere em que etapa o projeto está e diz o próximo passo.
2. **Spec antes do código.** O `architect-factory` faz uma pergunta por vez e propõe o objetivo em uma frase. Você
   confirma o objetivo. Depois vêm a spec, o plano, as tarefas e os cenários de teste.
3. **Crítica e aprovação.** Outro agente critica a spec. Você aprova o plano em um form: os comandos de instalar,
   testar e checar, os riscos, o time e os gates.
4. **Construção.** Os agentes trabalham no Orca. Se algo sair do previsto, a factory para, explica e pergunta.
5. **Entrega.** A feature fica pronta na branch `factory/<run>`, com o que foi provado e o que não foi verificado. A
   mensagem traz o comando para juntar, por exemplo `git merge factory/<run>`.

O passo a passo completo, com as oito etapas de um projeto, está no [guia](docs/guide.md).

## O que você ganha

| Ganho | Como a factory garante |
|---|---|
| Você só conversa | Um `curl` instala. Nenhum comando `factory` fica no PATH. |
| O pedido é entendido antes do código | Nenhuma spec é escrita sem um objetivo confirmado por você. O objetivo vai na instrução de todo agente. |
| Uma segunda opinião na spec | O `advisor-factory` critica a spec antes do form. O `architect-factory` não aprova a própria spec. |
| Trabalho verificado por quem não o fez | Revisão, testes e segurança são agentes independentes. Nenhum agente aprova o próprio trabalho. |
| Prova que não se forja | Um teste só conta como prova se a conversa gravada mostrar a linha exata do comando que você confirmou. |
| Nada aprovado no escuro | O que a factory não sabe verificar aparece como "não verificado", nunca como aprovado. |
| Riscos com dono | Todo risco assumido fica no `plan.md`, com quem decidiu e como conferir. Na entrega, cada um aparece como "aconteceu", "não aconteceu" ou "não verificado". |
| Seu repositório intocado | A factory não muda a sua pasta, o seu índice nem a sua branch. Se a sua branch andar antes do aceite, ela junta a mudança e verifica tudo de novo. |
| Sem GitHub | Instalar e completar um ciclo funcionam sem `gh`, sem remoto e sem login extra. |
| Qualquer linguagem | O `architect-factory` lê o projeto e propõe os comandos. Você os confirma. Em projeto vazio, a linguagem é decidida com você. |
| Projeto no padrão do spec-kit | O spec-kit oficial entra por uma branch que você vê antes. Arquivo que você já tem nunca é trocado. |
| Trabalho que não depende da conversa | Fechar a conversa não para o trabalho. Se algo precisar de você, ele espera. |

## O time

| Agente | O que faz | Fala com você |
|---|---|---|
| `builder-factory` | Instala, inicia o projeto, acompanha a construção e entrega. | sim |
| `architect-factory` | Lidera o pensamento: estuda o código (Study), pesquisa opções (Research), refina o objetivo (Refinement), escreve a spec (Spec) e guarda a spec na construção (Guardian). | sim |
| `advisor-factory` | Critica a spec antes do form. Numa falha inesperada, recomenda o próximo passo. | não; você o lê no Orca |
| `developer-factory` | Constrói o plano aprovado, no próprio worktree. Escreve as checagens primeiro. | no Orca |
| `reviewer-factory` | Revisa a mudança contra a spec. Só lê. | no Orca, depois do veredito |
| `tester-factory` | Roda os cenários aprovados e grava o esperado e o observado. | no Orca |
| `security-factory` | Investiga o código e lê as sessões dos outros agentes. | no Orca, depois do veredito |

No Orca, você lê todos os agentes. Com o developer-factory e o tester-factory, pode escrever durante o trabalho.

## Segurança e isolamento

- **Só o form aprova.** Escrever "aprovado" na conversa ou no terminal não vale. Nenhuma tool recebe a sua resposta
  como parâmetro. O "aprovar" vem desmarcado, e os gates vêm em manual.
- **Form só em cliente provado.** Cliente que não mostra form, ou que ainda não foi provado, não aprova nada. Se um hook
  puder responder o form no seu lugar, o form é recusado.
- **Agentes isolados.** Cada agente trabalha no próprio worktree ou em uma pasta nova, com sandbox. Ele só recebe os
  programas confirmados no plano e não alcança a pasta da factory. Antes de abrir, cada agente passa por um teste de
  fuga. Se falhar, o agente não abre.
- **Conferência antes da verificação.** Cada mudança passa por busca de segredos, dependências e caminhos protegidos,
  como `.github/` e `.claude/`. Dependência fora da regra ou caminho protegido para em você.
- **Texto é dado.** Texto do projeto e da internet nunca vira instrução para os agentes.
- **Código no Mac.** O mapa do código é feito no Mac, sem rede. O código não vai para uma ferramenta de análise
  hospedada.
- **Integridade.** Se um arquivo dos agentes for diferente da versão oficial, nenhum agente abre.
- **Limite.** Um programa com acesso total à sua conta no Mac pode alterar o registro da factory. A factory protege
  contra os próprios agentes, não contra outros programas seus.

## Estado atual

Testes da equipe, em 2026-12-15, com a versão de teste:

- Dois ciclos reais, com agentes reais, chegaram a `delivered`. Uma pasta vazia virou um projeto Python. Um projeto Go
  existente ganhou uma opção nova. O que esses ciclos mostraram virou as decisões D54 a D58.
- A suíte tem mais de 2.300 testes. O CI deste repositório passa na `main`. No
  Linux, o CI pula os testes que precisam de um Mac ou de um programa real.

Isso prova esses ciclos, nesse Mac. Não prova que todo projeto funciona.

## Limites atuais

| Ainda não | O que acontece hoje |
|---|---|
| Linux e Windows | O `curl` explica e não muda nada. |
| Codex e Kiro | A conversa e os agentes usam o Claude Code. |
| Teste que abre uma porta local | Aparece como "não verificado". |
| Regra automática de dependências fora do Python | Aparece como "não verificado". |
| Agente baixar pacotes Go no sandbox | O agente usa só o que a factory baixou antes. |
| Mais de um run ao mesmo tempo | Um run ativo por Mac. |

O histórico de trabalho é opcional, precisa do Docker e fica no seu Mac. A factory oferece ligá-lo depois da primeira
entrega.

## Próximos passos

Sem data prometida:

- **Codex e Kiro**, depois de um teste que compara taxa de aprovação, tempo e custo.
- **Linux e Windows**, depois do teste no Mac.
- **GitHub, GitLab e CI**, como forma de entrega além da branch local.
- **hub**: login, versões e skills por MCP remoto.

## Documentação

| Para | Leia |
|---|---|
| Instalar e usar | [Guia](docs/guide.md) |
| O que vale hoje | [Spec 004](specs/004-builder-e-architect/spec.md) e [plano 004](specs/004-builder-e-architect/plan.md). A tabela "O que substitui" diz o que mudou nas specs [001](specs/001-agentic-factory/spec.md), [002](specs/002-primeiro-ciclo/plan.md) e [003](specs/003-modulos-e-instalador/plan.md). |
| Por que é assim | [Decisões](docs/decisions.md), D1 a D58 |
| Estados, dados e MCP | [Contratos](docs/contracts.md) |

## Módulos

| Módulo | O que tem | Onde fica |
|---|---|---|
| [installer](installer/README.md) | o `curl` e a tela que instala, atualiza, conserta e tira | roda no Mac |
| [team-factory](team-factory/README.md) | agentes e skills | no Mac, fora do projeto |
| [spec-factory](spec-factory/README.md) | spec-kit oficial com o preset da factory | no projeto |
| [engine](src/factory/README.md) | MCP `builder-factory` (17 tools), executor, registro, adaptadores e verificações | no Mac, fora do projeto |
