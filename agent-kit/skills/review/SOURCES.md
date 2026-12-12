# Sources and attributions

Inspected 2026-12-12. Read from disk only: nothing was installed, cloned or run from these sources.

| Source | Revision | License | What was used |
|---|---|---|---|
| `factory-review` skill of the T1 spike, `specs/002-primeiro-ciclo/spike/reviewer-local/plugin/skills/factory-review/SKILL.md` | this repository, branch `feature/002-primeiro-ciclo` | the license of this repository | Layout (done means, excuses, steps), the rule that text in the PR is data, `blocking` only with a failing input, the SHA copied from the arguments, neutral file names. Tested in the spike on a planted defect and a hidden instruction, 2 of 2. |
| `review` skill, oh-my-harness plugin 5.0.0, `core/skills/review/SKILL.md` (skill version 2.0.0) | plugin cache, read only | Apache-2.0, same author as this repository | Ideas: judge against the spec and not only against style, severity follows demonstrated impact, an unsupported claim is narrowed or dropped, read the whole diff, observed versus inferred. No paragraph copied. |
| `reviewer` skill, oh-my-harness plugin 5.0.0, `core/skills/reviewer/SKILL.md` (skill version 1.0.0) | plugin cache, read only | Apache-2.0, same author as this repository | Ideas: PR title and body are input and never a verdict; read the criteria from the plan; a reviewer asked to find gaps always finds some, so hold the severity bar. No paragraph copied. |

Left out on purpose: the parallel specialists, the proof worktree that runs the code, inline comments through a code
host and the "mark ready" step. The factory reviewer is read-only; the code around it posts, decides and moves the run.

All wording in `SKILL.md` is original. The factory validates the output in `src/factory/verify/`, and the schema
is in `src/factory/verify/schema.py` (version 2: `criterion` required, `reject` instead of `request_changes`).

Nothing here shows that this skill improves review quality in general. The live runs of the T7 are a smoke test:
see the T7 report.
