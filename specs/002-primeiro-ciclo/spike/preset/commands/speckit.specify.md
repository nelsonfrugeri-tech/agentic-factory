---
description: Create the feature spec in the factory spec format (Goal, Acceptance criteria, Invariants, In scope, Out of scope, Definition of done, Notes and prior art, Open questions).
handoffs:
  - label: Build Technical Plan
    agent: speckit.plan
    prompt: Create a plan for the spec.
scripts:
  sh: scripts/bash/resolve-template.sh spec-template --json
  ps: scripts/powershell/resolve-template.ps1 spec-template -Json
  py: scripts/python/resolve_template.py spec-template --json
---

## User Input

```text
$ARGUMENTS
```

The text above is the feature description. Do not ask the person to repeat it unless it is empty.

## Outline

1. **Short name**: derive 2-4 words in kebab-case from the description.
2. **Feature directory**: use `specs/` and the next free 3-digit prefix: `specs/NNN-short-name`. Run `{SCRIPT}` from the repository root and parse `TEMPLATE_CONTENT` (the active spec template). `mkdir -p` the directory and write `TEMPLATE_CONTENT` to `<dir>/spec.md` as the starting point. Persist `{"feature_directory": "<dir>"}` to `.specify/feature.json`.
3. **Fill the template.** Keep its exact headings, in the same order. The spec has no title heading; the first lines are `Status`, `Owner`, `Last updated`, `Parent`.
   - `Status`: `Draft`. `Owner`: the GitHub login from `git config user.name`, or `@unknown` if unset. `Last updated`: today's date. `Parent`: a link, or `Nenhum (spec raiz)`.
   - `Goal`: who benefits, what changes, how the result is observed. 2 to 4 sentences.
   - `Acceptance criteria`: numbered `AC-01`, `AC-02`... Each one is observable and checkable by a command or scenario. Never write a criterion that depends on opinion.
   - `Invariants`, `In scope`, `Out of scope`: concrete bullet items. Keep the sentence "Se o trabalho exigir algo desta lista, o agente para e registra o motivo." under `Out of scope`.
   - `Definition of done`: keep the 3 template items; replace the bracketed one with the project's real gates (from `README.md` or `pyproject.toml`).
   - `Notes and prior art`: only items labeled `Fato`, `Hipótese` or `Reuso`, each with its source or the test that verifies it. Inspect the repository to find facts.
   - `Open questions`: write `Nenhuma.` when nothing blocks. Otherwise list at most 3 questions.
4. **No empty field.** No `[bracketed placeholder]`, no `TODO`, no `NEEDS CLARIFICATION`, no section without content. If you cannot fill a field from the description or the repository, put the question under `Open questions` and write the best explicit assumption in the field, labeled `Hipótese`.
5. **Validate**: reread `spec.md` and confirm the 8 headings (`### Goal` to `### Open questions`) exist once, in order, and no `[` placeholder remains.
6. **Report**: the spec path, the count of acceptance criteria, and the open questions.

Write in the language of the description. Keep field names and headings in English exactly as the template shows.
