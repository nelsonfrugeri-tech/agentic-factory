# Plano técnico: agentic-factory

Status: **aprovado** em 2026-12-12 · Revisão 12 · Contrato: [spec.md](spec.md) · Skills: [skills.md](skills.md)

## Como li a spec

O produto é um fluxo confiável, não um time de agentes. O difícil é retomar, parar na hora certa e
provar o resultado. O controle é código determinístico; agentes fazem o que exige julgamento.

## Desenho

```text
você ⇄ sessão em qualquer harness ⇄ MCP factory ⇄ orquestrador ⇄ GitHub: PR, CI e merge
                                                       │
                                              contrato de harness
                                         ┌─────────────┼─────────────┐
                                    Claude Code      Codex     Kiro (depois)
```

| Parte | Tecnologia |
|---|---|
| Spec, plano e tarefas | spec-kit em versão fixada, com um preset da factory |
| Instalação | pacote Python instalado com `uv`, direto do repositório |
| Orquestrador | Python 3.14, uv e SQLite |
| MCP | SDK MCP para Python, com `Resolve` e `Elicit` |
| Skills | padrão aberto Agent Skills, só com campos do padrão |
| Agentes | uma definição neutra, convertida para o formato de cada harness |
| Instruções do projeto | `AGENTS.md` |
| Execução e tela dos agentes | Orca, pela CLI |
| Histórico e logs | Langfuse local, em Docker |
| Isolamento | worktree e proteção do harness, com configuração própria |
| PR, CI e merge | GitHub, `gh`, Actions |
| Segurança | Bandit, Gitleaks e verificador com a base OSV; Opengrep na entrega 2 ([#3](https://github.com/nelsonfrugeri-tech/agentic-factory/issues/3)); ZAP quando houver projeto web |
| Cobertura das linhas novas | pytest; SonarQube em avaliação ([#4](https://github.com/nelsonfrugeri-tech/agentic-factory/issues/4)) |
| Testes | pytest |

## Decisões

1. **Motor próprio e pequeno no lugar do `specify workflow`.** Usar o do spec-kit exigiria trava,
   limpeza de órfãos, registro paralelo e edição do estado interno dele. O spec-kit segue como padrão
   de spec, plano e tarefas. Custo: manter cerca de 300 linhas (estimativa). Rever se o spec-kit
   passar a recuperar runs mortos.
2. **O motor compara e age.** A cada ciclo, lê o registro e o GitHub, e executa só a próxima ação que
   falta. Toda ação externa tem a chave `run/etapa/rodada/SHA` e é procurada antes de ser criada.
3. **Cada estado tem um dono.**

   | Estado | Dono |
   |---|---|
   | Código, SHA, PR | GitHub |
   | Aprovação, hash da spec, gates, rodada, orçamento | registro da factory, fora do repositório |
   | Conversas e handoff | pasta do run, no Mac |

4. **O reviewer roda no Mac, pelo contrato de harness.** Funciona com qualquer harness do time, sem
   credencial no GitHub. Tem sessão e cópia próprias, recebe o PR como dado e usa as regras da factory.
5. **O vigia consulta o GitHub a cada 30 s.** O Mac não tem endereço público para receber aviso.
6. **O reviewer só produz o veredito.** Outro passo, sem IA, valida o formato e publica.
7. **O Orca abre e mostra os agentes; a factory manda.** O orquestrador usa a CLI do Orca para abrir,
   escrever e ler. Rodada, gates, limites e merge ficam no registro da factory. O Orca fica atrás de
   um contrato, para poder ser trocado.
8. **Orca no lugar de Docker, com configuração própria.** A factory não usa a abertura padrão do Orca,
   que desliga as permissões. Ela gera um arquivo por etapa, ignora a config global e a do projeto e
   inclui só os hooks do Orca. Cada agente tem seu worktree e roda com a proteção do harness:
   sem acesso a credenciais, a arquivos de fora do projeto nem a push. Worktree sozinho não protege.
   Se a proteção falhar, o agente não abre. O login é o que o harness já tem no Mac.
9. **Retomar ou recomeçar.** O developer recomeça com handoff após uma compactação ou ao passar do
   limite de contexto. O limite inicial é 100 mil tokens (estimativa) e será medido.
10. **Permissão por etapa** é gerada pelo orquestrador no formato do harness. Um teste de fuga confere a barreira
    que vale para todos.
11. **Harness e modelo vêm do plano.** Os agentes não fixam nenhum dos dois. O orquestrador passa
    harness, modelo e esforço de cada tarefa, e o registro guarda o que foi usado.
12. **Conhecimento em duas camadas.**

    | Camada | Arquivos | Quem escreve |
    |---|---|---|
    | Do run | `specs/NNN/`: `implementation.md`, `testing.md`, `deployment.md`, `report.md` | cada etapa, o seu |
    | Do projeto | `.factory/knowledge/`: `implementation.md`, `testing.md`, `deployment.md` | analyst propõe, pessoa aceita |

    A camada do projeto é curta: até 60 linhas por arquivo. Só entra o que o código não diz, com origem
    e data. O que puder virar teste ou hook vira, e sai do texto.
13. **Aprendizados entram por um PR separado, no fim.** Um commit a mais no PR da feature invalidaria o
    review e o teste já feitos.
14. **O analyst não é o discoverer.** Quem estimou não avalia a própria estimativa. Um script calcula os
    números; o analyst explica as causas e o discoverer do próximo run lê o resultado.
15. **A leitura não depende da memória do agente.** `start_discovery` entrega o último relatório e a
    base do projeto já no início da conversa.

16. **Contrato de harness.** O orquestrador só conhece estas operações; cada adaptador as traduz:

    | Operação | Claude Code | Codex | Kiro, pela documentação |
    |---|---|---|---|
    | Iniciar sem interação | `claude -p` | `codex exec` | `--no-interactive` |
    | Retomar por ID | `--resume` | `exec resume` | `--resume-id` |
    | Saída estruturada | `--output-format json` | `--json` | `stream-json`, sem tokens documentados |
    | Modelo por execução | `--model` | `--model` | `--model` |
    | Skills | `.claude/skills` | `.agents/skills` | `.kiro/skills` ou `.agents/skills` |

    Dado ausente aparece como "não informado" no relatório, e nunca como zero.
17. **Confirmação sem depender do harness.** O form do MCP é usado quando existir. Senão, o MCP abre uma
    página local com as mesmas perguntas.
18. **Repositório público.** Conversas completas e achados de segurança não vão para o GitHub. O PR recebe
    só o veredito, os comentários do review e a evidência sem segredos.

19. **Preset, e não fork, do spec-kit.** O preset leva o template do usuário e versões próprias de
    `specify`, `tasks` e `analyze`. Um fork obrigaria a acompanhar cada versão nova à mão.
20. **Onboarding em dois níveis.** O MCP não consegue se instalar sozinho: alguém precisa registrá-lo
    antes. Por isso há um único comando de terminal, e o resto é conversa.

    | Nível | Quando | O que faz |
    |---|---|---|
    | Máquina | uma vez | instala, reconhece os harnesses, registra o MCP |
    | Projeto | uma vez por projeto | abre o PR de preparação e configura o GitHub |

21. **Arquivos gerenciados têm versão e hash.** Atualizar não sobrescreve o que a pessoa editou.

22. **Team build em toda discovery.** Código lista os harnesses e modelos disponíveis; o discoverer
    recomenda o time, com ajuda dos especialistas quando o risco pedir; a pessoa confirma. O
    `team-build.md` é a fonte única, e a tabela do plano é gerada dele. Etapas, gates e barreiras de
    segurança não mudam com o time.
23. **Controle por código, inteligência sob demanda.** O advisor roda no harness, só com leitura. Ele
    não faz merge, não muda limites e não aprova gates.

24. **Langfuse é histórico, e não controle.** Os agentes consultam logs por uma tool de leitura do MCP e
    não recebem a chave. Segredos são removidos antes do envio. Um agente não lê a conversa
    de outro, exceto o security, que lê todas.
25. **Acesso aprovado uma vez, sem perguntas no meio.** Todos herdam `defaults/access.yml`. O
    `team-build.md` mostra só o que o trabalho pede além disso e cita a versão herdada. O discoverer
    parte do último time aprovado do projeto. Versão nova do padrão não amplia um time já aprovado.
26. **Dependência nova é verificada por código, e não só por instrução.** Fonte oficial, falhas conhecidas,
    idade, manutenção e licença são conferidas no lockfile antes do push. O discoverer julga se a
    biblioteca é reconhecida e justifica a escolha. Exceção é decisão da pessoa.
27. **Prevenção primeiro, security depois.** O agente lê qualquer site e abre as portas reservadas, mas não
    tem segredos, não envia dados pelo terminal e não alcança outros serviços do Mac. O security encontra
    problemas depois que acontecem; por isso não substitui essa proteção.
28. **Security é um agente discreto.** Roda com o reviewer e o tester, sobre o mesmo SHA. As sessões que
    ele lê são dado, e não instrução. O relatório fica no Mac, sem o valor dos segredos. Falha grave
    bloqueia o merge, e sinal de manipulação para na pessoa.
29. **SonarQube fora das primeiras entregas.** O pytest já mostra as linhas novas sem teste, sem mais um
    servidor no Mac. A avaliação está na [#4](https://github.com/nelsonfrugeri-tech/agentic-factory/issues/4).
30. **Pendências conhecidas ficam em issues.** Abrir porta local fica desligado até a [#1](https://github.com/nelsonfrugeri-tech/agentic-factory/issues/1). O `reflector`
    substitui o `analyst` na entrega 3, conforme a [#2](https://github.com/nelsonfrugeri-tech/agentic-factory/issues/2).

## Três camadas, para entrar em qualquer projeto

| Camada | Contém | Muda por projeto? |
|---|---|---|
| Núcleo | fluxo, registro, gates, agentes e skills gerais | não |
| Adaptadores | harness, linguagem, tipo de teste, host de código | escolhidos na preparação |
| Projeto | `factory.yml`, specs e conhecimento | sim, e fica no repositório do projeto |

## Quem chama quem

Qualquer etapa chama qualquer especialista e pode carregar qualquer skill. Muda o que pode escrever:

| Etapa | Especialistas atuam como | Escrita |
|---|---|---|
| discoverer | consultores e críticos da spec | `specs/` |
| developer | construtores | código e testes |
| reviewer | revisores que não veem a conversa do developer | veredito |
| tester | apoio a ambiente e cenários | evidência |
| security | investigação de falhas e testes de abuso | relatório local e veredito |
| deployer | diagnóstico de falha | registro da entrega |
| advisor | diagnóstico de casos imprevistos | recomendação |
| analyst | verificação de causas | relatório e proposta de conhecimento |

## Entregas

Cada entrega funciona sozinha e termina com o usuário testando. A seguinte só começa depois disso.

| Entrega | O que o usuário consegue fazer | Critérios |
|---|---|---|
| 1 Um ciclo completo | instalar, conversar e receber uma feature revisada, testada e disponível, com etapas no Claude Code, em um projeto Python | 01 a 13, 15, 17, 21, 25 a 40 |
| 2 Qualquer harness e projeto | trocar o harness por etapa e usar em TypeScript | 14, 22, 23, 24 |
| 3 Fábrica que aprende | receber o relatório final e ver o próximo plano usar os aprendizados | 16, 18, 19, 20 |

A segurança do fluxo e a medição entram na entrega 1. Sem medir desde o início, não há histórico para
estimar depois.

Passos dentro de cada entrega:

| Passo | Quem |
|---|---|
| Testes de risco | software-engineer e ai-engineer |
| Contratos | architect |
| Construção em paralelo | software-engineer: orquestrador, MCP, instalador e adaptadores; ai-engineer: skills, agentes e reviewer |
| Revisão do código e integração | sessão principal |
| Aceite com evidência no PR | sessão principal |

Se um teste de risco mudar a spec, o trabalho para e volta para aprovação.

## Modelos e estimativas

Minutos de trabalho de agente. Esperado = (otimista + 4 × provável + pessimista) ÷ 6.

| Entrega | Otim. | Prov. | Pess. | Esperado |
|---|---|---|---|---|
| 1 Um ciclo completo | 85 | 254 | 625 | 288 |
| 2 Qualquer harness e projeto | 60 | 170 | 420 | 193 |
| 3 Fábrica que aprende | 40 | 110 | 300 | 130 |

Total esperado: 10,2 h de agente. Base: **sem histórico**. As entregas 2 e 3 serão reestimadas com as
medições da anterior.

Modelos: Opus com esforço alto em contratos e orquestrador, onde um erro se espalha; Opus com esforço
médio no restante da construção; Sonnet no relatório, porque os números já vêm calculados.

## Pontos críticos e limites

| Ponto | Por que é crítico | Parada |
|---|---|---|
| Teste de risco falha e muda a spec | o resto seria construído sobre premissa errada | volta para aprovação |
| Contratos da entrega 1 | todos os módulos dependem deles | nenhuma; mostro o resumo |
| Agente consegue sair da proteção do harness | acesso a credenciais e arquivos pessoais | o agente não abre, e o run para |
| Merge do PR da factory | vira a base de tudo | `uat_gate`: manual |

- Rodadas antes de parar: 5.
- Tempo de agente antes de parar, na entrega 1: 8,5 h.

## Riscos

| Risco | Resposta |
|---|---|
| Reviewer e developer no mesmo modelo têm pontos cegos iguais | o plano pode pôr cada um em um harness |
| Harness muda de comportamento entre versões | versão fixada e teste do contrato por adaptador |
| Skills da factory e do `oh-my-harness` disputam o mesmo pedido | desligar o `oh-my-harness` neste projeto |
| Cota da assinatura acaba no meio | o run pausa e retoma |
| Evals consomem cota | começar com 1 execução por cenário; repetir só o resultado duvidoso |

## Depende do usuário

Testar o form na tela, dar ao `gh` a permissão de publicar workflows e testar a entrega no final.
