---
name: test
description: Designs the smallest set of checks that can expose the real failures of a change, and records how they ran. Use when adding or reviewing tests, fixing a flaky check, or deciding which test level a risk needs. Do not use for acceptance runs against a running system (use acceptance-testing), for production data, or to certify that no defect exists.
---

# Test

A test is worth keeping only if it can fail for the defect you fear.

## Done means

- Each new check was seen failing for the intended reason before the change, and passing after it.
- Expected values come from the spec or from a hand calculation, not from the code under test.
- Every resource a check creates is removed by the same check, even when it fails.
- The report lists commands, exit status, counts, and the paths that were not tested.

## Excuses and answers

| If you are thinking | Do this instead |
|---|---|
| "It passed on the second try, so it is fine." | Keep both attempts. Find the cause: time, order, shared state or seed. |
| "I will sleep 2 seconds and then check." | Wait for a condition that can be observed, with a bounded limit. |
| "I will mock the database to go faster." | Use a real one in a temporary folder or container when the risk is in it. |
| "One end-to-end test covers it all." | Test each risk at the lowest level that can expose it. |
| "I will clean up with a wide delete." | Delete only what this test created. Check what remains. |
| "The test uses real credentials, it is only local." | Use fakes. Never use real accounts or production data. |

## Steps

1. Name the behavior, the failure consequence and the public seam that exposes it.
2. Pick the level: a unit for a pure rule; an integration or subprocess test where a file, process or network is
   crossed.
3. Write one check per behavior. Make its failure message say what was expected and what was seen.
4. Control the clock, the seed, the order, the locale and the environment variables.
5. Run it and see it fail. Then run it with the change.
6. Test the error path by causing the real condition, and assert on the result and on the lack of side effects.
7. Run the focused check, then the broad suite. A missing runner or service is reported as not run.

## Gotchas

(none recorded yet)
