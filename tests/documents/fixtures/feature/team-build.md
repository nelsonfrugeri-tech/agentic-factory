---
schema: 1
feature: 003-listar-itens
status: draft
if_unavailable: stop_and_ask
access:
  inherits: factory-defaults@3
  extra: []
limits: {max_rounds: 5, max_agent_minutes: 510}
stages:
  developer-factory: {harness: claude-code, model: sonnet, effort: high}
  reviewer-factory: {harness: claude-code, model: sonnet, effort: high}
  tester-factory: {harness: claude-code, model: sonnet, effort: high}
  security-factory: {harness: claude-code, model: sonnet, effort: high}
  deployer: {harness: claude-code, model: sonnet, effort: high}
  advisor-factory: {harness: claude-code, model: sonnet, effort: high}
tasks:
- id: T1
  agents: [software-engineer]
  harness: claude-code
  model: sonnet
  effort: high
  why: mudança pequena e testável
  minutes: [5, 15, 40]
- id: T2
  agents: [software-engineer]
  harness: claude-code
  model: sonnet
  effort: high
  why: cenário de segurança
  minutes: [5, 10, 20]
---

# Time e acessos: 003-listar-itens

Acessos herdados: padrão da factory, versão 3. Aqui aparece só o que vai além dele.

Acessos extras: nenhum.

| Tarefa | Agentes | Harness, modelo e esforço | Por que | Otim. | Prov. | Pess. |
|---|---|---|---|---|---|---|
| T1 | software-engineer | claude-code, sonnet, high | mudança pequena e testável | 5 | 15 | 40 |
| T2 | software-engineer | claude-code, sonnet, high | cenário de segurança | 5 | 10 | 20 |
