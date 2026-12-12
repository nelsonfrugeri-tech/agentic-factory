# Surface: command line tool or library

Load when users run a program from a shell or import a package.

## Command line
- Run the built or installed artifact the contract names, from an empty working directory with
  a controlled environment (variables, locale, time zone) written in the record.
- Check exit code, stdout and stderr separately. Errors belong on stderr with a non-zero code.
- Run the documented help and one invalid call. An invalid call must fail clearly and write nothing.
- If the tool reads or writes files, list them before and after.

## Library
- Write a small consumer program outside the source tree. Use only the public entry points and
  the examples in the documentation or spec. If the scenario cannot be written without a private
  module, report the gap as `blocked` with that reason.
- Install the library the way a consumer does (the contract `install` command), not by adding
  the source directory to a path.
- Cover the documented error: call with bad input and assert the documented exception or result.

## Evidence
- The consumer program and the command that runs it are the evidence. Keep both with the record.

## Traps
- "The unit tests pass" says nothing about the installed artifact. Run the artifact.
- A tool that prints the right text and exits 0 on bad input is failing. Check the code.
