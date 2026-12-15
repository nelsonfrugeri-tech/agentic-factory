from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from factory.contracts import GateMode, Gates, InvalidContractError
from factory.documents import plan_snapshot


def test_snapshot_hashes_the_five_files_and_reads_access_and_limits(feature: Path) -> None:
    gates = Gates(GateMode.AUTO, GateMode.MANUAL)
    snapshot = plan_snapshot(feature, 3, gates)
    assert snapshot.revision == 3
    assert snapshot.gates == gates
    assert snapshot.access_version == 3
    assert (snapshot.limits.max_rounds, snapshot.limits.max_agent_minutes) == (5, 510)
    assert set(snapshot.files_sha256) == {"spec.md", "plan.md", "tasks.md", "team-build.md", "scenarios.json"}
    expected = hashlib.sha256((feature / "plan.md").read_bytes()).hexdigest()
    assert snapshot.files_sha256["plan.md"] == expected


def test_one_changed_byte_changes_only_that_hash(feature: Path) -> None:
    before = plan_snapshot(feature, 1, Gates()).files_sha256
    with (feature / "spec.md").open("a", encoding="utf-8") as handle:
        handle.write("\n")
    after = plan_snapshot(feature, 1, Gates()).files_sha256
    assert [name for name in before if before[name] != after[name]] == ["spec.md"]


def test_missing_file_names_it(feature: Path) -> None:
    (feature / "tasks.md").unlink()
    with pytest.raises(InvalidContractError, match=r"tasks\.md"):
        plan_snapshot(feature, 1, Gates())
