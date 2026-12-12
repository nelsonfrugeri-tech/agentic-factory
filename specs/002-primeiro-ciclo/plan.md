# Plano técnico: primeiro ciclo completo

Status: **aprovado** em 2026-12-12 · Revisão 6 · Contrato: [spec.md](spec.md) · Time e acessos: [team-build.md](team-build.md)

## Como li a spec

O objetivo é provar o ciclo inteiro uma vez, com segurança, e não ter todos os recursos. O difícil é
retomar sem duplicar, parar na hora certa e provar o resultado. Suposição: o GitHub e a assinatura do
Claude estarão disponíveis durante o run.

## Aprendizados usados

Não há relatório anterior. Estes vieram dos testes da discovery:

| Aprendizado | O que mudou no plano |
|---|---|
| O motor do spec-kit segue para o deploy quando as tentativas acabam | orquestrador próprio, com trava antes do merge |
| Um processo órfão continuou vivo após o `kill -9` | um só executor por run, e limpeza antes de retomar |
| O template do usuário não basta para os comandos do spec-kit | preset com três comandos adaptados |

## Desenho e decisões

```text
você ⇄ Claude Code ⇄ MCP factory ⇄ orquestrador ⇄ GitHub: PR, CI e merge
                                        │
              Orca: developer ─► reviewer · tester · security ─► correções ou uat
                                        │
                                    Langfuse
```

- **Orquestrador em Python com SQLite.** Lê o registro e o GitHub, e faz só a próxima ação que falta.
- **O GitHub não avisa o Mac.** O orquestrador pergunta a cada 30 s e acorda o developer.
- **O reviewer roda no Mac, em sessão e cópia próprias.** Recebe o PR só como dado e usa as regras da
  factory, e não as do PR. Código valida o veredito e publica no PR. Não há secret no GitHub.
- **Reviewer, tester e security rodam em paralelo** sobre o mesmo SHA. O merge exige os três.
- **O security não publica no GitHub.** Ferramentas analisam primeiro; o agente investiga, testa o que o
  plano previu e lê as sessões dos agentes. O relatório é um site local, aberto no Orca.
- **Falha grave de segurança volta ao developer. Sinal de agente manipulado para o run** e chama a pessoa.
- **O pytest mostra as linhas novas sem teste,** e tester e reviewer leem o mesmo resultado. O SonarQube fica
  para depois ([#4](https://github.com/nelsonfrugeri-tech/agentic-factory/issues/4)).
- **Configuração própria.** Cada agente abre com o arquivo da factory, que ignora a config global da
  pessoa. Um teste de fuga roda antes de cada agente.
- **A factory controla o Orca.** Ele abre e mostra os agentes; as decisões ficam no registro da factory.
- **Nenhum agente pede permissão ao harness.** O acesso aprovado é livre, e o resto é negado na hora. Se
  faltar algo, o agente pede por uma tool e segue no que não depende disso. A regra responde; só o que
  foge dela chega à pessoa, com os pedidos juntos.
- **Dependência nova passa por uma verificação em código** antes do push, inclusive as indiretas.
- **O agente não alcança o token do GitHub.** Só código faz push e merge.
- **O Langfuse guarda o histórico.** Os agentes consultam por uma tool de leitura.
- **O código controla, e o advisor aconselha.** Em falha imprevista, ou quando a mesma pendência volta
  em 2 rodadas, o advisor analisa com acesso só de leitura. O código só executa ações permitidas.
- **O núcleo não conhece o Claude Code.** Ele fala com o contrato de harness.

Descartado: motor do spec-kit (não retoma sozinho), fork do spec-kit (manutenção) e webhook (o Mac não
tem endereço público).

## Fluxo e pontos críticos

```text
T1 riscos → T2 contratos → T3 · T4 · T5 · T6→T7 · T10 → T8 integração → T9 aceite → ✋ você testa → merge
```

| Ponto | Por que é crítico | Como detectar | Parada |
|---|---|---|---|
| Teste de risco muda a spec | o resto seria construído sobre premissa errada | resultado da T1 | antes de construir |
| Agente sai da proteção do harness | acesso a credenciais e arquivos pessoais | teste de fuga antes de cada agente | o agente não abre |
| Instalador altera configuração pessoal | pode quebrar o seu Claude Code ou Codex | arquivo fora da pasta da factory | antes de rodar no seu Mac |
| Falha grave de segurança | o defeito iria para o produto | veredito do security | volta ao developer |
| Sinal de agente manipulado | o trabalho do run deixa de ser confiável | leitura das sessões | para na pessoa |
| Dependência fora da regra | código de terceiros entra no produto | mudança no lockfile | pergunta à pessoa |
| Merge na `main` | vira a base das próximas entregas | PR pronto | uat |

Gates aprovados: review_gate = auto · uat_gate = manual

Ponto crítico que aparecer depois e não estiver na tabela para na pessoa.

## Tarefas, modelos e estimativas

Minutos de trabalho de **agente**, não de pessoa. Esperado = (otimista + 4 × provável + pessimista) ÷ 6.
Harness de todas as tarefas: Claude Code. As escolhas vêm do `team-build.md`.

| Tarefa | Entrega | Agente | Modelo e esforço | Por que esta escolha | Otim. | Prov. | Pess. | Esperado |
|---|---|---|---|---|---|---|---|---|
| T1 | Testes de risco: form, preset, reviewer local, portas reservadas, internet, dependências, retomada, SonarQube e ferramentas de segurança | software-engineer, ai-engineer | Opus, alto | erro aqui invalida o resto | 15 | 40 | 90 | 44 |
| T2 | Contratos: run, veredito, evidência, medição, harness e `factory.yml` | architect | Opus, alto | todos os módulos dependem deles | 5 | 10 | 25 | 12 |
| T3 | Orquestrador, registro, PR, recuperação e acionamento do advisor | software-engineer | Opus, alto | concorrência e retomada | 12 | 40 | 100 | 45 |
| T4 | MCP, forms (com confirmação do time), Orca, Langfuse, acessos, cobertura e verificação de dependências | software-engineer | Opus, médio | fronteira de segurança | 12 | 42 | 100 | 47 |
| T5 | Instalador e preparação do projeto | software-engineer | Sonnet, alto | passos conhecidos e testáveis | 8 | 20 | 50 | 23 |
| T6 | Preset, skills e agentes, com team build, advisor e security | ai-engineer | Opus, médio | texto que guia todos os agentes | 13 | 40 | 95 | 45 |
| T7 | Reviewer local e formato do veredito | ai-engineer | Sonnet, alto | formato definido na T2 | 5 | 10 | 30 | 12 |
| T8 | Revisão do código e integração | sessão principal | o da sessão | visão do conjunto | 5 | 15 | 40 | 18 |
| T9 | Aceite e entrega da feature real | tester, security e sessão principal | Sonnet, alto | segue cenários já escritos | 5 | 22 | 55 | 25 |
| T10 | Análises de segurança, leitura das sessões e relatório web | software-engineer | Opus, médio | resultado que pode bloquear o merge | 5 | 15 | 40 | 18 |
| | **Total** | | | | 85 | 254 | 625 | **288** |

Total esperado: 4,8 h de agente, ou cerca de 2,5 h de relógio, com T3 a T7 e T10 em paralelo. Base da
estimativa: sem histórico.

## Limites

- Rodadas antes de parar: 5.
- Tempo de agente antes de parar: 8,5 h, abaixo do pior caso, que é de 10,4 h.
- Espera pelo GitHub e pela pessoa: medida à parte, não conta no limite.

Ao parar, você recebe o que foi resolvido, o que falta, a tendência e uma recomendação. Depois escolhe:
continuar, mudar o plano ou encerrar.

## Ambiente e verificação

Comandos propostos; a T2 confirma no `factory.yml`.

| Ação | Comando |
|---|---|
| Instalar | `uv sync` |
| Testar | `uv run pytest` |
| Tipos e lint | `uv run mypy src` e `uv run ruff check` |
| Voltar atrás | reinstalar a versão anterior pela tag |

## Riscos

| Risco | Resposta |
|---|---|
| Reviewer local alcança a conversa do developer | sessão, cópia e acessos separados, conferidos no teste de fuga |
| Reviewer e developer usam a mesma família de modelos | tester e spec são fontes independentes; Codex entra na entrega 2 |
| Página maliciosa manipula o agente | agente sem segredos, sem envio pelo terminal e sem push; endereços registrados e lidos pelo security. Código ainda pode vazar dentro de um endereço |
| Ferramenta de segurança vem adulterada | versão e hash fixos, sem acesso a credenciais |
| Serviço local lê o ambiente de outros programas ([#1](https://github.com/nelsonfrugeri-tech/agentic-factory/issues/1)) | abrir porta fica desligado na entrega 1 |
| Terminal do agente pode ter a mesma falha ([#1](https://github.com/nelsonfrugeri-tech/agentic-factory/issues/1)) | não deixar tokens no ambiente de programas abertos durante um run |
| Orca muda com frequência | contrato próprio, versão testada e teste de fuga a cada abertura |
| Cota da assinatura acaba | o run pausa e retoma |
| Estimativa otimista, por falta de histórico | medir tudo e reestimar a entrega 2 |
