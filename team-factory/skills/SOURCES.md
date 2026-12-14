# Origem das skills da entrega 1

Inspecionado em 2026-12-12. Método: leitura dos arquivos do plugin `oh-my-harness` 5.0.0, instalado no Mac de quem
constrói, somente leitura. Nenhum texto foi copiado: cada skill foi reescrita no padrão de
[skills.md](../../specs/001-agentic-factory/skills.md), sem modelo, sem harness e sem ferramenta de um ambiente
específico. A skill `acceptance-testing` tem origem própria, em [acceptance-testing/SOURCES.md](acceptance-testing/SOURCES.md).

## Licença

O plugin declara `Apache-2.0` em `.claude-plugin/plugin.json`, e o arquivo `LICENSE` na raiz é o texto da Apache
License 2.0 (lido em 2026-12-12). A autoria é a mesma deste repositório. A Apache-2.0 permite reescrever e
redistribuir com a licença e o aviso de mudança; este arquivo é o aviso. Ideias de terceiros que o plugin já credita
seguem a licença original, listada abaixo.

## Skills feitas

| Skill daqui | Origem no `oh-my-harness` 5.0.0 | O que ficou | O que saiu |
|---|---|---|---|
| `discovery` | `discoverer` (workflow) e `manage` | entender antes de propor; uma pergunta por vez; plano só com aprovação explícita | gravação na base de conhecimento, modos de sessão, OKR; entrou o uso das tools `start_discovery`, `check_plan` e `confirm_plan`, o time recomendado e os gates propostos |
| `architecture` | `design`, com ideias de `api-design` | alternativas reais, passo reversível, resultado que prova o erro | modelo de ADR longo e referências; sondas de módulo reduzidas a um passo. A origem credita Matt Pocock, `codebase-design`, licença MIT, revisão `3cca18b`, nas sondas de profundidade e de borda de módulo |
| `implement` | `implement` | teste que falha antes, uma mudança por vez, gates do projeto, autoverificação sem veredito | máquina de estados longa, regras de greenfield e referências |
| `python` | `python` | descobrir antes de decidir, validar na borda, vida dos recursos, gates do projeto | referência de limites do projeto |
| `answer-review` | trecho "Answer the review" de `developer` | julgar cada achado, reproduzir, corrigir com teste, discordar com prova | respostas em thread de PR e o fluxo do plano do `oh-my-harness`; entrou a regra de nunca editar cenário, teste de outro papel ou caminho protegido |
| `test` | `test` | teste que pode falhar, valor esperado independente, ciclo de vida do recurso, caso instável | explicações de Playwright, Pact e k6 |
| `environment` | `environment` | observar por camada, nunca imprimir segredo, ciclo de vida seguro | referência de ciclo de vida |
| `evidence` | `evidence` | tipos de alegação, procedência de número, decisão testável | taxonomia longa e revisor independente |
| `research` | `research` | pergunta pequena, fonte que prova, conflito preservado, pacote curto | roteamento para outras skills |
| `ai-systems` | `ai-engineer` | contrato antes de construir, saída validada, casos antes do prompt, custo em decimal com preço datado | roteamento por provedor e referências |

Cada skill tem `description` com o que faz, quando usar e quando não usar, e as seções `Done means`, `Excuses and
answers`, `Steps` e `Gotchas`. As seções `Gotchas` vazias dizem "none recorded yet": só entra falha já vista, com a
origem. `discovery` traz duas, com a origem no próprio texto.

## Skills adiadas, e por quê

| Skill de `skills.md` | Motivo |
|---|---|
| `speckit-specify`, `-plan`, `-tasks`, `-analyze` | não são skills nossas: o preset em `spec-factory/factory-cycle/` troca os comandos do spec-kit 1.4.9, e o spec-kit os instala no projeto |
| `speckit-clarify` | o comando original do spec-kit serve; a discovery o chama só quando a spec tem pergunta aberta |
| `review` | dona: T7 (`team-factory/skills/review/`) |
| `security` | dona: T10 (`team-factory/skills/security-review/` e `team-factory/skills/security-session-read/`) |
| `ci-cd` | nenhum agente desta entrega a usa: o CI sai do instalador (T5), e o deployer só explica falha com `environment` |
| `release` | o código faz a entrega e a volta atrás (D12); o deployer só explica a falha, sem executar |
| `retrospective` | depende do relatório final e dos aprendizados, que são da entrega 3 (AC-18 a AC-20) |
| `typescript`, `operate`, `observability`, `frontend-ui`, `kb-*` | entram quando um repositório ou uma falha pedir (`skills.md`) |

## O que isto não prova

- A prova de cada skill (3 cenários, com e sem a skill, AC-16) **não foi feita**. Nenhuma skill foi medida com modelo.
  O validador em `tests/skills/` confere o padrão (AC-15), e não se a skill melhora o resultado.
- "Mantido do original" quer dizer que a ideia foi lida na origem e reescrita. Não houve comparação automática.
