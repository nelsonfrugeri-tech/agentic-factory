# Plano: builder-factory e architect-factory

Status: aprovado · 2026-12-14 · Contrato: [spec.md](spec.md)

A versão com GitHub está em `backup/entrega-github`.

## 1. O que sai

| Sai | Onde está hoje |
|---|---|
| PR, CI, merge e login do GitHub | `src/factory/github/{api,cli,mirror}.py`, porta `GitHub` em `contracts.py`, `setup/checks.py`, `setup/installer.py` |
| Instalação automática no Mac | `orchestrator/{deliver,runner}.py`, `agent-kit/agents/deployer.md` |
| Arquivos da factory no projeto | `project-kit/` inteiro; geração de `factory.yml`, CI, `AGENTS.md` e `.factory/` em `setup/prepare.py` |
| Exigência de Python | detecção em `setup/project.py`; `language`, `lockfile` e `coverage_artifact` em `contracts.py` |
| `factory.yml` deste repositório | raiz. O CI e o Pages deste repositório ficam |

## 2. O que muda de nome

| Antes | Depois |
|---|---|
| servidor MCP `factory` | `builder-factory` |
| plugin `factory` | `agentic-factory` |
| `agent-kit/` | `team-factory/` |
| `spec-kit-preset/` | `spec-factory/` |
| agente `discoverer` | `architect-factory` |
| `developer`, `reviewer`, `tester`, `security`, `advisor` | os mesmos, com `-factory` |
| comando `factory` | sai do PATH; o executável fica dentro da pasta da factory, só para uso interno |

Especialistas e skills não mudam de nome. `open_security_report` vira `security_report`, pelo limite de 64 caracteres.

## 3. O que entra

| Entra | Como |
|---|---|
| Etapa do projeto | o MCP confere fatos e devolve `onboarding` ou `development`, e o próximo passo |
| Modos do builder | skills `setup`, `kickoff`, `build` e `delivery` |
| Modos do architect | skills `study`, `refinement`, `specification` e `guardian`; `research` já existe |
| Estrela do norte | objetivo confirmado, guardado no banco e posto na instrução de cada agente |
| Riscos assumidos | campos novos no `plan.md`, conferência pelo tester e resultado na entrega |
| Comandos do projeto | propostos pelo architect, confirmados no form e guardados no banco |
| Ferramentas do projeto | os programas confirmados entram no ambiente isolado dos agentes |
| Adoção do spec-kit | branch própria, mostrada antes do "sim" |
| Caminho curto | spec reduzida para mudança pequena, com os mesmos gates |
| Regra das specs antigas | texto na constitution, campo "O que substitui" no template da spec e instrução do architect |
| Crítica da spec | `advisor-factory` lê a spec antes do form |

## 4. Como o trabalho anda

`draft → building → checking → verifying → review_gate → uat_gate → delivered`

`checking` ocupa o lugar de `publishing`: junta a base local e confere segredos, caminhos protegidos e dependências.
Saem `merging` e `delivering`. `delivered` quer dizer: branch `factory/<run>` pronta, com o relatório.

## 5. Etapas

Cada etapa termina com os testes passando e um commit próprio.
O desenho das etapas 2 a 6, com a ordem dos commits, está em [contracts.md](contracts.md).

**Etapa 0, medida em 2026-12-14** com o sandbox da Anthropic e as regras da factory; falta confirmar no Claude Code:

| Prova | Resultado | Consequência |
|---|---|---|
| Go sem dependências | passa, com cache gravável fora da pasta pessoal | a factory cria o cache de cada etapa |
| Go com dependências | o download falha no sandbox; passa se o código baixar antes | o agente só lê o que o código baixou |
| Teste que abre porta local | falha | "não verificado", até a [issue #1](https://github.com/nelsonfrugeri-tech/agentic-factory/issues/1) |
| Graphify 0.9.127 | passa sem rede e sem arquivo no projeto | entra no modo Study, com versão fixa |

| # | O que | Quem | Pronto quando |
|---|---|---|---|
| 0 | Provar os riscos antes de construir | software-engineer | Go com e sem dependências no sandbox; teste que abre porta local; Graphify local com o mapa fora do projeto |
| 1 | Nomes e pastas | software-engineer | nenhum nome antigo, exceto na migração |
| 2 | Contratos, estados e banco novos | architect, depois software-engineer | banco antigo vazio é trocado com cópia; banco com run é recusado |
| 3 | Git local no lugar do GitHub | software-engineer | um ciclo simulado termina em branch, sem `gh` no PATH e com a pasta da pessoa intacta |
| 4 | Comandos confirmados e qualquer linguagem | software-engineer | registro com outro comando é inválido; sem suporte aparece "não verificado" |
| 5 | Spec-kit no projeto | software-engineer (código) e ai-engineer (preset) | só entram arquivos do padrão; nada existente é trocado; a constitution e a spec trazem a regra das specs antigas |
| 6 | Etapas, objetivo e riscos no MCP; histórico oferecido na conversa | software-engineer | o MCP recusa passo fora de ordem |
| 7 | Personas e modos | ai-engineer | avaliação com conversas de exemplo, uma por modo |
| 8 | Instalador, guia e limpeza | software-engineer | o `curl` abre a tela que instala, atualiza, conserta e tira, sem deixar comando no PATH; instalar por cima da `v0.1.0-rc.1` tira os nomes antigos; specs 001, 002 e 003 marcadas como `Partially superseded by 004` |
| 9 | Publicar versão de teste e rodar o ciclo real | a pessoa e a factory | uma pasta vazia e um projeto Go chegam a uma branch pronta |

As etapas 5 e 7 podem andar junto com a 4 e a 6, porque mexem em pastas diferentes.

## 6. Tamanho

Estimativa, contada por arquivo: saem cerca de 1.700 linhas de código e 1.600 de testes; entram cerca de 1.000 de código
e 1.200 de testes, fora os textos das skills.

## 7. Riscos

| Risco | Resposta |
|---|---|
| O sandbox do macOS bloqueia o download de pacotes em Go | a etapa 0 mede. Se bloquear, a dependência é baixada antes pelo código, ou o resultado é "não verificado" |
| Sem CI, a prova é mais fraca | o código confere o comando na conversa gravada pelo harness, que o agente não escreve |
| Muitas perguntas cansam | uma por vez; a quantidade é medida por feature |
| As personas passam nos testes e falham na conversa real | só a etapa 9 prova; antes dela, avaliação por modo |
| O preset completo gera documento demais | os opcionais só nascem quando a feature precisa |

## 8. O que não muda

Instalador de um comando, pasta `~/agentic-factory`, formulário como única aprovação, Orca, agentes isolados, revisão,
testes e segurança independentes, conferência de integridade dos agentes e Langfuse opcional.
