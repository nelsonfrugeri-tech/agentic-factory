# Surface: data pipelines and jobs

Load when the system transforms, moves or stores data in batches or streams.

## How to drive
- Run the job from its documented entry point on a small input the scenario fixes. Never point it
  at production sources or sinks. Use a scratch target the contract names or one you create and own.
- Compute `expected` outputs independently, by hand or from the spec's worked example, before the run.

## What to observe, per scenario
- Row counts in and out, the schema, key columns, nulls and duplicates the spec forbids.
- Values at boundaries the spec names: empty input, first and last day, time-zone edges, rounding.
- A second run on the same input: the spec decides whether the result must be identical or
  whether nothing may be counted twice.
- Bad rows: where they go, and that good rows still arrive.

## Evidence
- Store counts, checksums and a few synthetic rows. Never store real personal records;
  aggregate or hash them. The recorder scans text, not your judgement.
- Record the input fixture hash so the run repeats.

## Traps
- A job that exits 0 has not produced correct data. Read the output.
- Counts that match do not prove the values match. Compare a column-level checksum.
