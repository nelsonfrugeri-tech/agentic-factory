---
description: Read-only consistency check across the factory spec.md, plan.md and tasks.md, using the factory section names.
scripts:
  sh: scripts/bash/check-prerequisites.sh --json --require-spec --require-tasks --include-tasks
  ps: scripts/powershell/check-prerequisites.ps1 -Json -RequireSpec -RequireTasks -IncludeTasks
  py: scripts/python/check_prerequisites.py --json --require-spec --require-tasks --include-tasks
---

## User Input

```text
$ARGUMENTS
```

## Constraints

**Strictly read-only.** Do not modify any file. Output a report only.

## Outline

1. Run `{SCRIPT}` once from the repository root. Parse `FEATURE_DIR`. Abort with a clear message if `spec.md`, `plan.md` or `tasks.md` is missing.
2. Load and check these sections only (they are the factory sections):
   - `spec.md`: `### Goal`, `### Acceptance criteria` (ids `AC-##`), `### Invariants`, `### In scope`, `### Out of scope`, `### Definition of done`, `### Open questions`.
   - `plan.md`: `## Como li a spec`, `## Desenho e decisões`, `## Fluxo e pontos críticos` (table and the line `Gates escolhidos no form`), `## Tarefas, modelos e estimativas`, `## Limites`, `## Ambiente e verificação`, `## Riscos`.
   - `tasks.md`: task lines `T###`, `(AC-##)` references, `## Cobertura dos critérios`.
3. Checks:
   - **Structure**: each file has all its sections, once, in order; no `[bracketed placeholder]`, `TODO` or empty section.
   - **Coverage**: every `AC-##` has at least one task and a verification; every `(AC-##)` in tasks exists in the spec.
   - **Scope**: no task or plan decision implements something under `### Out of scope`; none violates `### Invariants`.
   - **Plan consistency**: the estimate math in `## Tarefas, modelos e estimativas` (Esperado = (otim + 4 × prov + pess) ÷ 6) is right; `Tempo de agente antes de parar` equals the sum of the pessimistic column; the gates line has only `manual` or `auto`.
   - **Verification**: commands in `## Ambiente e verificação` agree with `README.md` and `pyproject.toml`.
4. Report a table: `ID | Category | Severity (CRITICAL, HIGH, MEDIUM, LOW) | Location | Summary | Recommendation`, then: criteria count, task count, coverage %, and the count of issues per severity. If there are 0 issues, say so.
5. End with one next action. Do not offer to edit files.
