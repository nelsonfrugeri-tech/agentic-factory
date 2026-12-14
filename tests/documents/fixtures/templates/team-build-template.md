---
schema: 1
feature: NNN-nome-curto
status: draft
history: none
if_unavailable: stop_and_ask
access:
  inherits: factory-defaults@3
  extra: []
limits: {max_rounds: 5, max_agent_minutes: 510}
stages:
  developer-factory: {harness: claude-code, model: sonnet, effort: high}
  reviewer-factory: {harness: claude-code, model: sonnet, effort: high}
  tester-factory: {harness: claude-code, model: sonnet, effort: high}
  security-factory: {harness: claude-code, model: sonnet, effort: medium}
  deployer: {harness: claude-code, model: sonnet, effort: medium}
  advisor-factory: {harness: claude-code, model: sonnet, effort: high}
tasks:
  - {id: T1, agents: [software-engineer], harness: claude-code, model: sonnet, effort: high,
     why: "motivo da escolha, em uma frase", minutes: [5, 15, 40]}
---

# Time e acessos: NNN-nome-curto

Acessos herdados: padrão da factory, versão 3. Aqui aparece só o que vai além dele.

Acessos extras: nenhum.
