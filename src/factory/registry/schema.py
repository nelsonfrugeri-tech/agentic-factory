"""Esquema do registro, igual ao da seção 6 de docs/contracts.md. Um teste compara os dois."""

from typing import Final

SCHEMA_SQL: Final = """\
PRAGMA user_version = 2;

CREATE TABLE projects (
  project_id TEXT PRIMARY KEY,
  path TEXT NOT NULL UNIQUE COLLATE NOCASE,   -- raiz da cópia principal
  root_commit TEXT NOT NULL,
  constitution_sha256 TEXT,
  constitution_client TEXT,
  constitution_approved_at TEXT,
  created_at TEXT NOT NULL,
  CHECK ((constitution_sha256 IS NULL) = (constitution_approved_at IS NULL))
) STRICT;

CREATE TABLE runs (
  run_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects,
  repo_path TEXT NOT NULL,
  feature TEXT NOT NULL,
  goal TEXT NOT NULL,
  base_branch TEXT NOT NULL,
  state TEXT NOT NULL,
  resume_state TEXT,
  state_reason TEXT,
  active_slot INTEGER UNIQUE CHECK (active_slot = 1),  -- 1 fora de draft e dos estados finais; senão NULL
  plan_revision INTEGER,
  branch TEXT NOT NULL,
  pr INTEGER,  -- sai com o fluxo do GitHub, no commit 3.5
  head_sha TEXT,
  base_sha TEXT,
  round_no INTEGER NOT NULL DEFAULT 0,
  extra_rounds INTEGER NOT NULL DEFAULT 0,
  extra_agent_minutes INTEGER NOT NULL DEFAULT 0,
  executor_epoch INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
) STRICT;

CREATE TABLE plans (
  run_id TEXT NOT NULL REFERENCES runs,
  revision INTEGER NOT NULL,
  snapshot_json TEXT NOT NULL,
  decision_id TEXT NOT NULL REFERENCES decisions,
  PRIMARY KEY (run_id, revision)
) STRICT;

CREATE TABLE steps (
  step_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs,
  name TEXT NOT NULL,
  role TEXT,
  round_no INTEGER NOT NULL,
  sha TEXT NOT NULL,
  attempt INTEGER NOT NULL,
  item TEXT NOT NULL,
  status TEXT NOT NULL,
  session_id TEXT,
  terminal_id TEXT,
  harness TEXT,
  model_requested TEXT,
  effort TEXT,
  person_intervened INTEGER NOT NULL DEFAULT 0,
  outcome_json TEXT,
  started_at TEXT,
  ended_at TEXT,
  UNIQUE (run_id, name, round_no, attempt, item)
) STRICT;

CREATE TABLE actions (
  run_id TEXT NOT NULL REFERENCES runs,
  step TEXT NOT NULL,
  round_no INTEGER NOT NULL,
  sha TEXT NOT NULL,
  kind TEXT NOT NULL,
  item TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL CHECK (status IN ('intended', 'done', 'failed')),
  request_sha256 TEXT NOT NULL,
  external_id TEXT,
  error TEXT,
  intended_at TEXT NOT NULL,
  finished_at TEXT,
  PRIMARY KEY (run_id, step, round_no, sha, kind, item)
) STRICT;

CREATE TABLE verdicts (
  step_id TEXT PRIMARY KEY REFERENCES steps,
  run_id TEXT NOT NULL REFERENCES runs,
  kind TEXT NOT NULL CHECK (kind IN ('review', 'test', 'security')),
  round_no INTEGER NOT NULL,
  head_sha TEXT NOT NULL,
  base_sha TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('valid', 'invalid')),
  decision TEXT,
  reason TEXT,
  verdict_json TEXT,
  verdict_sha256 TEXT,
  raw_path TEXT NOT NULL,
  created_at TEXT NOT NULL,
  CHECK ((status = 'valid') = (verdict_json IS NOT NULL AND verdict_sha256 IS NOT NULL AND decision IS NOT NULL))
) STRICT;
CREATE UNIQUE INDEX one_valid_verdict ON verdicts (run_id, kind, round_no) WHERE status = 'valid';

CREATE TABLE decisions (
  decision_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs,
  kind TEXT NOT NULL,
  subject_sha256 TEXT NOT NULL,
  title TEXT NOT NULL,
  context TEXT NOT NULL,
  options_json TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('open', 'answered', 'superseded')),
  source TEXT CHECK (source IN ('form', 'auto_gate')),
  answer_json TEXT,
  created_at TEXT NOT NULL,
  answered_at TEXT,
  consumed_at TEXT,
  CHECK ((status = 'answered') = (answer_json IS NOT NULL AND source IS NOT NULL))
) STRICT;

CREATE TABLE access_requests (
  request_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs,
  step_id TEXT NOT NULL REFERENCES steps,
  kind TEXT NOT NULL,
  target TEXT NOT NULL,
  reason TEXT NOT NULL,
  blocking INTEGER NOT NULL,
  status TEXT NOT NULL,
  decision_id TEXT REFERENCES decisions,
  created_at TEXT NOT NULL
) STRICT;

CREATE TABLE advice (
  advice_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs,
  step_id TEXT NOT NULL UNIQUE REFERENCES steps,
  trigger TEXT NOT NULL,
  recommendation_json TEXT NOT NULL,
  outcome TEXT NOT NULL,
  created_at TEXT NOT NULL
) STRICT;

CREATE TABLE measurements (
  step_id TEXT NOT NULL REFERENCES steps,
  specialist TEXT NOT NULL DEFAULT '',   -- '' é a própria etapa
  measurement_json TEXT NOT NULL,
  agent_ms INTEGER,                      -- NULL: não informado
  PRIMARY KEY (step_id, specialist)
) STRICT;

CREATE TABLE time_segments (
  run_id TEXT NOT NULL REFERENCES runs,
  started_at TEXT NOT NULL,
  ended_at TEXT NOT NULL,
  kind TEXT NOT NULL,
  PRIMARY KEY (run_id, started_at)
) STRICT;

CREATE TABLE inbox (
  item_id INTEGER PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs,
  origin TEXT NOT NULL CHECK (origin IN ('person', 'agent')),
  step_id TEXT REFERENCES steps,
  kind TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  consumed_at TEXT
) STRICT;

CREATE TABLE events (
  event_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs,
  step_id TEXT,
  name TEXT NOT NULL,
  data_json TEXT NOT NULL,
  at TEXT NOT NULL,
  exported_at TEXT
) STRICT;
"""
