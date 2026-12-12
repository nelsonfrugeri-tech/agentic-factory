---
description: Generate tasks.md from the factory plan and spec, with every task tied to an acceptance criterion.
handoffs:
  - label: Analyze For Consistency
    agent: speckit.analyze
    prompt: Run a project analysis for consistency
scripts:
  sh: scripts/bash/setup-tasks.sh --json
  ps: scripts/powershell/setup-tasks.ps1 -Json
  py: scripts/python/setup_tasks.py --json
---

## User Input

```text
$ARGUMENTS
```

## Outline

1. **Setup**: run `{SCRIPT}` from the repository root. Parse `FEATURE_DIR` and `TASKS_TEMPLATE_CONTENT` (the active tasks template).
2. **Read**: `FEATURE_DIR/spec.md` and `FEATURE_DIR/plan.md`. From the spec, take every `AC-##` under `### Acceptance criteria`. From the plan, take the sections `## Desenho e decisões`, `## Fluxo e pontos críticos`, `## Tarefas, modelos e estimativas`, `## Limites` and `## Ambiente e verificação`. These are the only plan sections this command relies on.
3. **Generate** `FEATURE_DIR/tasks.md` from `TASKS_TEMPLATE_CONTENT`. Keep its headings.
   - Every task line is `- [ ] T### [P] (AC-##) Action with file path`. `[P]` only when it touches different files from open tasks.
   - Every acceptance criterion has at least one task. Tasks with no criterion (setup, gates) go in phases 1 and 3 and carry no `(AC-##)`.
   - Every task names a real or to-be-created file path. Use the commands from `## Ambiente e verificação` for verification tasks.
   - Tasks must agree with the plan's `## Tarefas, modelos e estimativas` table: do not invent agents or models; if the plan has `T1..Tn` work packages, cite the package id in the description when it applies.
   - Fill `## Cobertura dos critérios` with one row per `AC-##`: the task ids and the command or scenario that verifies it. Fill `## Ordem e dependências` in prose.
4. **No empty field.** No `[bracketed placeholder]`, no `TODO`, no empty section. Update `Total` with the real task count.
5. **Validate**: every `AC-##` of the spec appears in `Cobertura dos critérios`; task ids are sequential with no gap.
6. **Report**: the path, task count, and the criteria with their tasks.
