# Surface: network API

Load when the system under test is called over HTTP, RPC, a queue or any other network contract.

## How to drive
- Call the running service as a client would, with the base address from the contract. Confirm
  the host is the local or test one before the first mutating call. Never use a production host.
- Use the test credentials from the contract or environment. Pass them by reference
  (variable name), never as literals in a command: the command goes into the record.
- Create the data a scenario needs inside the scenario. Mutate only what it created.

## What to observe, per scenario
- Status or error code, the fields the spec names, and their types.
- The side effect, read back through a second call. A `200` alone does not prove a write.
- Negative cases the spec lists: missing or wrong credentials, invalid input, unknown id,
  duplicate submit. Each has its own scenario row, not a footnote.
- Repeat a call the spec calls idempotent and compare both results.

## Evidence
- Record the request and the response in the command's output. The recorder removes
  tokens, emails and national ids; read the stored log once to confirm.

## Traps
- Contract tests in the repository prove the author's reading of the contract. The spec is the
  source of `expected`.
- A schema match does not prove the value is right. Compare values the spec fixes.
