---
# Fonte única: a factory lê este bloco e gera dele o texto abaixo e a tabela do plan.md.
feature: 002-primeiro-ciclo
status: approved
approved_at: 2026-12-12
history: none           # sem runs anteriores: escolhas por julgamento, e não por medição
if_unavailable: stop_and_ask

access:
  inherits: factory-defaults@2
  extra: []

tasks:
  - {id: T1, agents: [software-engineer, ai-engineer], harness: claude-code, model: opus, effort: high,
     why: erro aqui invalida o resto, minutes: [15, 40, 90]}
  - {id: T2, agents: [architect], harness: claude-code, model: opus, effort: high,
     why: todos os módulos dependem deles, minutes: [5, 10, 25]}
  - {id: T3, agents: [software-engineer], harness: claude-code, model: opus, effort: high,
     why: concorrência e retomada, minutes: [12, 40, 100]}
  - {id: T4, agents: [software-engineer], harness: claude-code, model: opus, effort: medium,
     why: fronteira de segurança, minutes: [12, 42, 100]}
  - {id: T5, agents: [software-engineer], harness: claude-code, model: sonnet, effort: high,
     why: passos conhecidos e testáveis, minutes: [8, 20, 50]}
  - {id: T6, agents: [ai-engineer], harness: claude-code, model: opus, effort: medium,
     why: texto que guia todos os agentes, minutes: [13, 40, 95]}
  - {id: T7, agents: [ai-engineer], harness: claude-code, model: sonnet, effort: high,
     why: formato definido na T2, minutes: [5, 10, 30]}
  - {id: T8, agents: [sessão principal], harness: claude-code, model: session, effort: session,
     why: visão do conjunto, minutes: [5, 15, 40]}
  - {id: T9, agents: [tester, security, sessão principal], harness: claude-code, model: sonnet, effort: high,
     why: segue cenários já escritos, minutes: [5, 22, 55]}
  - {id: T10, agents: [software-engineer], harness: claude-code, model: opus, effort: medium,
     why: resultado que pode bloquear o merge, minutes: [5, 15, 40]}
---

# Time e acessos: primeiro ciclo completo

> **Herdado:** [padrão da factory, versão 2](../../defaults/access.yml). Vale para todos e não precisa
> de releitura. Aqui aparece só o que o trabalho pede **além** dele.

**Acessos extras:** nenhum.

**Dependências fora da regra:** nenhuma.

O time está na tabela do [plano](plan.md#tarefas-modelos-e-estimativas).
