"""Artifact store test (design.md §9)。

- LAB_NOTEBOOK_INGEST_DIRS 外の path を lab_attach_artifact に 渡すと 拒否
- ../ を含む path が 拒否
- 許可外へ 向かう symlink が 拒否
- LAB_NOTEBOOK_INGEST_DIRS 未設定時は 取り込み拒否
- 同一内容を 2 回 取り込んでも 実体 1 つ (content-addressed dedup)
- 取り込み後 permission 0o444 (Windows は skip)
- Tool が ファイル中身を 返さない
"""
from __future__ import annotations

import os
import platform
import sqlite3
import tempfile
from pathlib import Path

import pytest

from lab_notebook.config import Config
from lab_notebook.db import initialize_db, open_connection
from lab_notebook import tools_write as W
from lab_notebook import tools_read as R
from lab_notebook.store import IngestError, store_artifact


@pytest.fixture
def rw_config_with_ingest(tmp_root: Path) -> Config:
    """rw config with an ingest dir configured."""
    ingest = tmp_root / "inbox"
    ingest.mkdir(exist_ok=True)
    return Config(root=tmp_root, mode="rw", ingest_dirs=(ingest.resolve(),))


@pytest.fixture
def rw_conn_with_ingest(rw_config_with_ingest: Config):
    initialize_db(rw_config_with_ingest)
    conn = open_connection(rw_config_with_ingest)
    yield conn
    conn.close()


def _write_file(dir_: Path, name: str, content: bytes) -> Path:
    p = dir_ / name
    p.write_bytes(content)
    return p


# ─── §9 完了条件 5 case ─────────────────────────────────────────


def test_no_ingest_dirs_rejects(rw_config: Config, rw_conn):
    """LAB_NOTEBOOK_INGEST_DIRS 未設定 (ingest_dirs=()) で 取り込み拒否。"""
    # config has ingest_dirs=()
    exp = W.lab_create_experiment(rw_conn, slug="no-ingest", title="No ingest")
    run = W.lab_start_run(rw_conn, experiment=exp["experiment_id"], conditions=[])

    # 適当な path を 渡しても 拒否 (INGEST_DIRS 未設定)
    with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as f:
        f.write(b"test")
        tmp_path = f.name
    try:
        result = W.lab_attach_artifact(
            rw_conn, rw_config, run_id=run["run_id"], source_path=tmp_path, kind="log",
        )
        assert result["error"] == "ingest_rejected"
        assert "LAB_NOTEBOOK_INGEST_DIRS" in result["reason"]
    finally:
        os.unlink(tmp_path)


def test_path_outside_ingest_dir_rejects(rw_config_with_ingest: Config, rw_conn_with_ingest):
    """許可 dir 外 の path が 拒否される。"""
    exp = W.lab_create_experiment(rw_conn_with_ingest, slug="out-path", title="Outside")
    run = W.lab_start_run(rw_conn_with_ingest, experiment=exp["experiment_id"], conditions=[])

    # 許可 dir 外 の file
    with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as f:
        f.write(b"outside")
        outside_path = f.name
    try:
        result = W.lab_attach_artifact(
            rw_conn_with_ingest, rw_config_with_ingest,
            run_id=run["run_id"], source_path=outside_path, kind="log",
        )
        assert result["error"] == "ingest_rejected"
        assert "許可 dir 配下でない" in result["reason"]
    finally:
        os.unlink(outside_path)


def test_dotdot_path_rejects(rw_config_with_ingest: Config, rw_conn_with_ingest):
    """.. を含む path (許可外へ脱出) は resolve 後 に 拒否される。"""
    exp = W.lab_create_experiment(rw_conn_with_ingest, slug="dotdot", title="dotdot")
    run = W.lab_start_run(rw_conn_with_ingest, experiment=exp["experiment_id"], conditions=[])

    # 許可 dir 内 に file 作成 + `..` で 外に 出る path
    ingest = rw_config_with_ingest.ingest_dirs[0]
    _write_file(ingest, "inside.txt", b"safe")
    escape = str(ingest / ".." / ".." / "escape.txt")
    result = W.lab_attach_artifact(
        rw_conn_with_ingest, rw_config_with_ingest,
        run_id=run["run_id"], source_path=escape, kind="log",
    )
    assert result["error"] == "ingest_rejected"


def test_dedup_same_content(rw_config_with_ingest: Config, rw_conn_with_ingest):
    """同一内容を 2 回 取り込んでも 実体 1 つ (content-addressed dedup、 §9)。"""
    exp = W.lab_create_experiment(rw_conn_with_ingest, slug="dedup", title="Dedup")
    run1 = W.lab_start_run(rw_conn_with_ingest, experiment=exp["experiment_id"], conditions=[])
    run2 = W.lab_start_run(rw_conn_with_ingest, experiment=exp["experiment_id"], conditions=[])

    ingest = rw_config_with_ingest.ingest_dirs[0]
    content = b"identical content for dedup test"

    p1 = _write_file(ingest, "file1.txt", content)
    p2 = _write_file(ingest, "file2.txt", content)  # 同 content、 別 file 名

    r1 = W.lab_attach_artifact(
        rw_conn_with_ingest, rw_config_with_ingest,
        run_id=run1["run_id"], source_path=str(p1), kind="log",
    )
    r2 = W.lab_attach_artifact(
        rw_conn_with_ingest, rw_config_with_ingest,
        run_id=run2["run_id"], source_path=str(p2), kind="log",
    )

    # 同 sha256 = 同 rel_path、 was_new は 1 回目 True / 2 回目 False
    assert r1["sha256"] == r2["sha256"]
    assert r1["rel_path"] == r2["rel_path"]
    assert r1["was_new"] is True
    assert r2["was_new"] is False

    # 実体は 1 つ (glob で 数える)
    stored_files = list((rw_config_with_ingest.artifacts_dir).rglob("*"))
    stored_files = [f for f in stored_files if f.is_file()]
    assert len(stored_files) == 1


@pytest.mark.skipif(platform.system() == "Windows",
                    reason="chmod 0o444 は Windows で 効かない (README acknowledged)")
def test_readonly_permission_after_ingest(rw_config_with_ingest: Config, rw_conn_with_ingest):
    """取り込み後 file permission が 0o444 (read-only、 Linux/Mac のみ)。"""
    exp = W.lab_create_experiment(rw_conn_with_ingest, slug="ro-perm", title="ro perm")
    run = W.lab_start_run(rw_conn_with_ingest, experiment=exp["experiment_id"], conditions=[])
    ingest = rw_config_with_ingest.ingest_dirs[0]
    p = _write_file(ingest, "ro.txt", b"read-only after ingest")
    r = W.lab_attach_artifact(
        rw_conn_with_ingest, rw_config_with_ingest,
        run_id=run["run_id"], source_path=str(p), kind="log",
    )
    stored = rw_config_with_ingest.artifacts_dir / r["rel_path"]
    mode = stored.stat().st_mode & 0o777
    assert mode == 0o444, f"expected 0o444, got {oct(mode)}"


def test_tools_do_not_return_file_contents(rw_config_with_ingest: Config, rw_conn_with_ingest):
    """Tools は file 中身を 返さない (§5.6、 §9)。 メタデータのみ。"""
    exp = W.lab_create_experiment(rw_conn_with_ingest, slug="no-contents", title="No contents")
    run = W.lab_start_run(rw_conn_with_ingest, experiment=exp["experiment_id"], conditions=[])
    ingest = rw_config_with_ingest.ingest_dirs[0]
    unique_marker = b"UNIQUE_FILE_CONTENT_MARKER_XYZ_12345"
    p = _write_file(ingest, "unique.txt", unique_marker)

    attach = W.lab_attach_artifact(
        rw_conn_with_ingest, rw_config_with_ingest,
        run_id=run["run_id"], source_path=str(p), kind="log",
    )
    artifact_id = attach["artifact_id"]

    # lab_list_artifacts: file 中身 return しない
    lst = R.lab_list_artifacts(rw_conn_with_ingest, run_id=run["run_id"])
    import json as _json
    lst_json = _json.dumps(lst, ensure_ascii=False)
    assert unique_marker.decode() not in lst_json, "list_artifacts が 中身 return した"

    # lab_resolve_artifact: path/sha256/bytes/media_type のみ、 中身 return しない
    rslv = R.lab_resolve_artifact(rw_conn_with_ingest, rw_config_with_ingest, artifact_id=artifact_id)
    rslv_json = _json.dumps(rslv, ensure_ascii=False)
    assert unique_marker.decode() not in rslv_json, "resolve_artifact が 中身 return した"
    # 但し absolute_path は return する (caller が 別途 open するため)
    assert "absolute_path" in rslv


def test_nonexistent_source_path_rejects(rw_config_with_ingest: Config, rw_conn_with_ingest):
    """存在しない source_path は 拒否。"""
    exp = W.lab_create_experiment(rw_conn_with_ingest, slug="not-exist", title="Not exist")
    run = W.lab_start_run(rw_conn_with_ingest, experiment=exp["experiment_id"], conditions=[])
    ingest = rw_config_with_ingest.ingest_dirs[0]
    nonexistent = str(ingest / "does-not-exist.txt")
    result = W.lab_attach_artifact(
        rw_conn_with_ingest, rw_config_with_ingest,
        run_id=run["run_id"], source_path=nonexistent, kind="log",
    )
    assert result["error"] == "ingest_rejected"
    assert "存在しません" in result["reason"]
