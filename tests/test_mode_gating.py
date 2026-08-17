"""★ 最重要 test (design.md §9): モードゲーティング。

- ro モードで 書き込みツールが **一切登録されない**
- ro モードで DB 接続が読み取り専用、 直接 INSERT が SQLite level で失敗
- 環境変数未設定時のモードが ro
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

from lab_notebook.config import Config, load_config
from lab_notebook.db import initialize_db, open_connection
from lab_notebook.server import get_registered_tool_names


WRITE_TOOL_NAMES = [
    "lab_create_experiment", "lab_update_experiment_status", "lab_upsert_dut",
    "lab_start_run", "lab_record_measurements", "lab_finish_run",
    "lab_supersede_run", "lab_add_note", "lab_add_link",
    "lab_set_baseline", "lab_set_safety_limit", "lab_attach_artifact",
]


def test_ro_mode_registers_zero_write_tools(initialized_root: Path):
    """★ 最重要: ro モード で 書き込み tool が 1 つも 登録されない。"""
    cfg = Config(root=initialized_root, mode="ro", ingest_dirs=())
    registered = get_registered_tool_names(cfg)
    for wt in WRITE_TOOL_NAMES:
        assert wt not in registered, f"ro mode に 書き込み tool {wt} が 存在してはならない"


def test_rw_mode_registers_all_tools(rw_config: Config):
    """rw モード で 全 read + write tool が 登録される。"""
    registered = get_registered_tool_names(rw_config)
    for wt in WRITE_TOOL_NAMES:
        assert wt in registered, f"rw mode に 書き込み tool {wt} が 必要"
    # read tools も 存在確認
    for rt in ["lab_stats", "lab_search_experiments", "lab_list_runs"]:
        assert rt in registered


def test_ro_connection_rejects_insert(initialized_root: Path):
    """ro モード で DB 接続が read-only、 直接 INSERT が SQLite level で失敗。"""
    cfg = Config(root=initialized_root, mode="ro", ingest_dirs=())
    conn = open_connection(cfg)
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute(
                "INSERT INTO experiment (slug, title, created_at, updated_at) "
                "VALUES ('test', 'test', '2026-08-17', '2026-08-17')"
            )
    finally:
        conn.close()


def test_default_mode_is_ro(monkeypatch, tmp_root: Path):
    """環境変数未設定時 の モード が ro (安全側 default)。"""
    monkeypatch.delenv("LAB_NOTEBOOK_MODE", raising=False)
    monkeypatch.setenv("LAB_NOTEBOOK_ROOT", str(tmp_root))
    cfg = load_config()
    assert cfg.mode == "ro"
    assert cfg.is_readonly is True
    assert cfg.is_readwrite is False


def test_invalid_mode_raises(monkeypatch, tmp_root: Path):
    """LAB_NOTEBOOK_MODE=invalid で ValueError。"""
    monkeypatch.setenv("LAB_NOTEBOOK_MODE", "sudo")
    monkeypatch.setenv("LAB_NOTEBOOK_ROOT", str(tmp_root))
    with pytest.raises(ValueError):
        load_config()


def test_no_arbitrary_sql_tool_registered():
    """任意 SQL 実行 tool (execute_sql / query / exec 等) は 存在しない (§5.4)。"""
    from lab_notebook.server import get_registered_tool_names
    cfg = Config(root=Path("/tmp/nonexistent"), mode="rw", ingest_dirs=())
    registered = get_registered_tool_names(cfg)
    forbidden = ["execute_sql", "lab_execute_sql", "lab_query", "lab_exec", "lab_sql", "sql"]
    for f in forbidden:
        assert f not in registered, f"任意 SQL tool {f} は §5.4 で 禁止"
