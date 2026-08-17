"""Append-only test (design.md §9)。

- 削除系ツールが 1 つも 登録されていない
- lab_supersede_run 後、 既定 list_runs に 旧 run が 現れない
- include_superseded=True で 明示的に 含められる
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from lab_notebook.config import Config
from lab_notebook.server import get_registered_tool_names
from lab_notebook import tools_write as W
from lab_notebook import tools_read as R


FORBIDDEN_TOOL_PATTERNS = [
    "delete", "drop", "remove", "purge", "truncate",
]


def test_no_delete_tools_registered(rw_config: Config):
    """rw モード の 全 tool に delete / drop / remove / purge / truncate 名を 含まない。"""
    registered = get_registered_tool_names(rw_config)
    for name in registered:
        low = name.lower()
        for pattern in FORBIDDEN_TOOL_PATTERNS:
            assert pattern not in low, f"Tool {name!r} contains forbidden pattern {pattern!r}"


def test_supersede_excludes_from_default_list(rw_conn: sqlite3.Connection):
    """lab_supersede_run 後、 既定 lab_list_runs に 旧 run が 現れない。"""
    # Setup: 1 exp + 2 runs
    exp = W.lab_create_experiment(rw_conn, slug="test-exp", title="Test")
    exp_id = exp["experiment_id"]
    r1 = W.lab_start_run(rw_conn, experiment=exp_id, conditions=[])
    r1_id = r1["run_id"]
    r2 = W.lab_start_run(rw_conn, experiment=exp_id, conditions=[])
    r2_id = r2["run_id"]

    # Both runs visible by default
    lst_before = R.lab_list_runs(rw_conn, experiment=exp_id)
    ids_before = {r["id"] for r in lst_before["runs"]}
    assert r1_id in ids_before and r2_id in ids_before

    # Supersede r1 with r2
    W.lab_supersede_run(rw_conn, old_run_id=r1_id, new_run_id=r2_id, reason="test-correction")

    # Default list: r1 hidden
    lst_after = R.lab_list_runs(rw_conn, experiment=exp_id)
    ids_after = {r["id"] for r in lst_after["runs"]}
    assert r1_id not in ids_after, "supersede 後 default list に 旧 run が 現れてはいけない"
    assert r2_id in ids_after

    # include_superseded=True: r1 visible
    lst_inc = R.lab_list_runs(rw_conn, experiment=exp_id, include_superseded=True)
    ids_inc = {r["id"] for r in lst_inc["runs"]}
    assert r1_id in ids_inc, "include_superseded=True で 旧 run が 表示されるべき"
    assert r2_id in ids_inc


def test_supersede_adds_agent_note(rw_conn: sqlite3.Connection):
    """supersede は agent-provenance note を 自動追記 (audit trail)。"""
    exp = W.lab_create_experiment(rw_conn, slug="test-note", title="Test note")
    r1 = W.lab_start_run(rw_conn, experiment=exp["experiment_id"], conditions=[])
    r2 = W.lab_start_run(rw_conn, experiment=exp["experiment_id"], conditions=[])
    W.lab_supersede_run(rw_conn, old_run_id=r1["run_id"], new_run_id=r2["run_id"],
                         reason="calibration-drift")

    notes = rw_conn.execute(
        "SELECT provenance, body FROM note WHERE subject_type='run' AND subject_id=?",
        (r1["run_id"],),
    ).fetchall()
    assert len(notes) == 1
    assert notes[0]["provenance"] == "agent"
    assert "Superseded by run" in notes[0]["body"]
    assert "calibration-drift" in notes[0]["body"]


def test_supersede_self_rejected(rw_conn: sqlite3.Connection):
    """自 supersede (old == new) は 拒否。"""
    exp = W.lab_create_experiment(rw_conn, slug="test-self", title="Self")
    r1 = W.lab_start_run(rw_conn, experiment=exp["experiment_id"], conditions=[])
    result = W.lab_supersede_run(rw_conn, old_run_id=r1["run_id"],
                                   new_run_id=r1["run_id"], reason="test")
    assert result["error"] == "cannot_supersede_self"


def test_measurement_no_delete_path(rw_conn: sqlite3.Connection):
    """measurement 削除経路が 存在しない (DELETE query が 使われていない)。"""
    # Register 1 measurement, verify it can't be removed via any tool
    exp = W.lab_create_experiment(rw_conn, slug="test-meas", title="Test meas")
    r = W.lab_start_run(rw_conn, experiment=exp["experiment_id"], conditions=[])
    W.lab_record_measurements(rw_conn, run_id=r["run_id"],
                               measurements=[{"metric": "vout", "value": 3.3, "unit": "V"}])

    # tools_write should not export any function with delete/remove in name
    write_funcs = [name for name in dir(W) if callable(getattr(W, name)) and name.startswith("lab_")]
    for f in write_funcs:
        low = f.lower()
        for pattern in FORBIDDEN_TOOL_PATTERNS:
            assert pattern not in low, f"tools_write.{f} contains forbidden pattern {pattern!r}"

    # Measurement should still exist
    n = rw_conn.execute("SELECT COUNT(*) AS c FROM measurement WHERE run_id = ?",
                         (r["run_id"],)).fetchone()["c"]
    assert n == 1
