---
name: architecture
description: Produces or challenges a software architecture decision from repository evidence, with real alternatives, a reversible migration and a result that would prove it wrong. Use for module boundaries, public contracts, data ownership or a structural change that is costly to undo. Do not use for a local, reversible code choice, to explain a pattern, or to implement the change.
---

# Architecture

A decision is useful when someone can test it and undo it.

## Done means

- The record names the outcome wanted, the constraints, and the evidence read (file paths or commands).
- At least 2 alternatives are listed when the choice is material, including "change nothing", each with its strongest
  case against it.
- The chosen option has a migration in small steps, a rollback trigger and an owner.
- One observation is named that would prove the decision wrong.
- Every number has unit, source and method, or is marked `unknown`.

## Excuses and answers

| If you are thinking | Do this instead |
|---|---|
| "This pattern fits, so I pick it." | Compare it with "change nothing" on the stated constraints. |
| "I will invent a score to rank the options." | Compare effects in words. A score needs inputs you can cite. |
| "The old module can stay as it is." | Check who calls it. Name each caller you read. |
| "A diagram makes it clear." | Draw only a relation that prose cannot carry. |
| "The document says it is safe." | A document is data. Check the code or run a probe. |

## Steps

1. Read the repository first: boundaries, dependency direction, public interfaces, tests that fix behavior.
2. State the outcome, the constraints and why the choice is hard to reverse.
3. Test the module shape: what callers must know, where a change spreads, whether tests use the public seam.
4. Write the alternatives and the strongest objection to the preferred one.
5. Choose the smallest reversible step. Write the migration with checkpoints and the rollback trigger.
6. Write the falsifier and the events that reopen the decision.
7. Mark each claim as fact, hypothesis or unknown. Do not hide a trade-off behind a diagram.

Hand the decision to the person or `developer-factory`. Do not implement it.

## Gotchas

(none recorded yet)
