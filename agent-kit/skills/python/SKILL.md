---
name: python
description: Inspects and changes a Python project where typed boundaries, imports, async behavior, resource lifetime or exception handling affect correctness. Use for concrete Python implementation or diagnosis in a project that has Python files. Do not use for generic programming advice, for choosing a framework, or when Python is only mentioned.
---

# Python

The project's own configuration beats this skill.

## Done means

- The report names the Python version, the layout and the tools found in the project files, each with its source.
- The format, lint, type and test commands defined by the project ran, with exit status.
- Each boundary the change crosses (input, file, network, async, error) has a check that exercises it.
- Anything not run is listed with the exact command that was missing.

## Excuses and answers

| If you are thinking | Do this instead |
|---|---|
| "The type hint already validates the input." | Hints validate nothing at run time. Validate JSON, env vars and rows where they enter. |
| "`Any` silences the checker." | Keep the precise type at public seams. Fix the cause. |
| "A broad `except` is safe." | Catch only what this layer can handle or translate. Keep the cause. |
| "It runs from my folder." | Run it through the installed entry point. |
| "I prefer another tool." | Use the project's tool. Report a missing one. |
| "A default list as argument is fine." | Give each call its own mutable state. |

## Steps

1. Read the nearest project files: the manifest, the lockfile, the lint and type settings, the test layout.
2. Read the code next to the change. Copy its conventions.
3. Validate untrusted values at the first place the project owns.
4. In async code, name each blocking call, each cancellation point and each task you start.
5. Open and close files, locks, clients and transactions in one visible block. Keep the first error if cleanup also
   fails.
6. For version-sensitive syntax or tool behavior, read the official documentation for the version in use. Cite it
   with the date.
7. Run the project gates. Stop at the requested change; do not modernize the rest.

## Gotchas

(none recorded yet)
