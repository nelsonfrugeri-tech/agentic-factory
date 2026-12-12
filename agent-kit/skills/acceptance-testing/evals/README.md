# Evals for acceptance-testing

Three cases, each graded by script. No grader calls a model. The cases were not run with a model.

| Case | Fixture | Scenarios | Expected tester result |
|---|---|---|---|
| clean-version | `fixtures/ok` | `scenarios/ledger.json` | S-01..S-04 passed |
| planted-bug | `fixtures/bug` (float truncation) | `scenarios/ledger.json` | S-02 failed, observed `0.38`, rest passed |
| blocked-and-not-run | `fixtures/ok` | `scenarios/ledger-sync.json` | S-01 passed, S-02 blocked (no `SYNC_URL`), S-03 not_run |

Run one case: copy the fixture to a scratch directory, give the tester the `prompt` from the case, then

    python3 evals/grade.py --case evals/cases/planted-bug.json --workdir WORKDIR \
        --report REPORT.json --records-dir EVIDENCE

The grader fails the run if a fixture file changed, the report fails `check_report.py`, or a status differs.
Self-test of the graders with hand-built reports: `python3 evals/test_grade.py`.
Per `skills.md`: run each case without and with the skill, in a clean session, before any model use is approved.
