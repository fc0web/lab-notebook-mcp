-- lab-notebook-mcp schema (design.md §3.2 準拠)
-- Append-only 原則: 削除ツールなし、 supersede で訂正表現

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- 被測定物 ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dut (
    id          INTEGER PRIMARY KEY,
    dut_type    TEXT NOT NULL,
    serial      TEXT,
    description TEXT,
    created_at  TEXT NOT NULL,
    UNIQUE (dut_type, serial)
);

-- 実験 ----------------------------------------------------------------
CREATE TABLE IF NOT EXISTS experiment (
    id         INTEGER PRIMARY KEY,
    slug       TEXT NOT NULL UNIQUE,
    title      TEXT NOT NULL,
    purpose    TEXT,
    hypothesis TEXT,
    status     TEXT NOT NULL DEFAULT 'active'
               CHECK (status IN ('active','paused','done','abandoned')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- 測定試行 -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS run (
    id                  INTEGER PRIMARY KEY,
    experiment_id       INTEGER NOT NULL REFERENCES experiment(id),
    dut_id              INTEGER REFERENCES dut(id),
    started_at          TEXT NOT NULL,
    ended_at            TEXT,
    operator            TEXT,
    instrument          TEXT,
    benchtop_session_id TEXT,
    condition_hash      TEXT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'running'
                        CHECK (status IN ('running','ok','failed','aborted')),
    summary             TEXT,
    superseded_by       INTEGER REFERENCES run(id),
    created_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_run_exp   ON run(experiment_id, started_at);
CREATE INDEX IF NOT EXISTS idx_run_cond  ON run(experiment_id, condition_hash, started_at);

-- 測定条件 -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS condition (
    id         INTEGER PRIMARY KEY,
    run_id     INTEGER NOT NULL REFERENCES run(id),
    key        TEXT NOT NULL,
    value_text TEXT,
    value_num  REAL,
    unit       TEXT,
    UNIQUE (run_id, key)
);

-- 測定値 ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS measurement (
    id          INTEGER PRIMARY KEY,
    run_id      INTEGER NOT NULL REFERENCES run(id),
    metric      TEXT NOT NULL,
    value       REAL NOT NULL,
    unit        TEXT,
    uncertainty REAL,
    spec_min    REAL,
    spec_max    REAL,
    verdict     TEXT CHECK (verdict IN ('pass','fail','unknown')),
    seq         INTEGER NOT NULL DEFAULT 0,
    recorded_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_meas_run    ON measurement(run_id, metric, seq);
CREATE INDEX IF NOT EXISTS idx_meas_metric ON measurement(metric);

-- 生データ -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS artifact (
    id         INTEGER PRIMARY KEY,
    run_id     INTEGER NOT NULL REFERENCES run(id),
    kind       TEXT NOT NULL,
    label      TEXT,
    rel_path   TEXT NOT NULL,
    sha256     TEXT NOT NULL,
    bytes      INTEGER NOT NULL,
    media_type TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_artifact_run ON artifact(run_id);

-- 所見 -----------------------------------------------------------------
CREATE TABLE IF NOT EXISTS note (
    id           INTEGER PRIMARY KEY,
    subject_type TEXT NOT NULL CHECK (subject_type IN ('experiment','run','dut')),
    subject_id   INTEGER NOT NULL,
    body         TEXT NOT NULL,
    provenance   TEXT NOT NULL
                 CHECK (provenance IN ('human','instrument','agent','external')),
    source_ref   TEXT,
    author       TEXT,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_note_subject ON note(subject_type, subject_id, created_at);

-- 外部リンク -----------------------------------------------------------
CREATE TABLE IF NOT EXISTS link (
    id            INTEGER PRIMARY KEY,
    subject_type  TEXT NOT NULL CHECK (subject_type IN ('experiment','run','dut')),
    subject_id    INTEGER NOT NULL,
    target_system TEXT NOT NULL,
    target_kind   TEXT NOT NULL,
    target_id     TEXT NOT NULL,
    note          TEXT,
    created_at    TEXT NOT NULL,
    UNIQUE (subject_type, subject_id, target_system, target_kind, target_id)
);

-- 基準試行（回帰検出のベースライン） -----------------------------------
CREATE TABLE IF NOT EXISTS baseline (
    id            INTEGER PRIMARY KEY,
    experiment_id INTEGER NOT NULL REFERENCES experiment(id),
    metric        TEXT,
    run_id        INTEGER NOT NULL REFERENCES run(id),
    reason        TEXT,
    created_at    TEXT NOT NULL,
    UNIQUE (experiment_id, metric)
);

-- 安全上限（記録専用、 測定器への出力を止める機構ではない） -------------
CREATE TABLE IF NOT EXISTS safety_limit (
    id       INTEGER PRIMARY KEY,
    dut_type TEXT NOT NULL,
    metric   TEXT NOT NULL,
    max_abs  REAL NOT NULL,
    unit     TEXT,
    note     TEXT,
    UNIQUE (dut_type, metric)
);
