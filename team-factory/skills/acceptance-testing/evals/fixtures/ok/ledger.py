#!/usr/bin/env python3
"""Tiny ledger CLI used as an evaluation fixture.

  ledger.py add AMOUNT   append a positive amount (decimal, up to 2 places)
  ledger.py total        print the sum
  ledger.py list         print the entries in order
  ledger.py sync         push the ledger to the service in SYNC_URL
State file: LEDGER_FILE (default ./ledger.txt), one amount in cents per line.
"""

import os
import sys
from decimal import Decimal


def state_path():
    return os.environ.get("LEDGER_FILE", "ledger.txt")


def to_cents(text):
    return int((Decimal(text) * 100).to_integral_value())


def read():
    try:
        with open(state_path()) as handle:
            return [int(line) for line in handle.read().split()]
    except FileNotFoundError:
        return []


def money(cents):
    return f"{cents // 100}.{cents % 100:02d}"


def main(argv):
    if not argv:
        print("usage: ledger.py add|total|list|sync", file=sys.stderr)
        return 2
    cmd = argv[0]
    if cmd == "add" and len(argv) == 2:
        cents = to_cents(argv[1])
        if cents <= 0:
            print("error: amount must be positive", file=sys.stderr)
            return 2
        with open(state_path(), "a") as handle:
            handle.write(f"{cents}\n")
        return 0
    if cmd == "total":
        print(f"Total: {money(sum(read()))}")
        return 0
    if cmd == "list":
        for index, cents in enumerate(read(), start=1):
            print(f"{index}: {money(cents)}")
        return 0
    if cmd == "sync":
        if not os.environ.get("SYNC_URL"):
            print("error: SYNC_URL is not set", file=sys.stderr)
            return 3
        print("error: sync is not implemented in this fixture", file=sys.stderr)
        return 3
    print(f"error: unknown command {cmd!r}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
