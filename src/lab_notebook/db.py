"""DB: SQLite 接続 + マイグレーション + トランザクション (design.md §5.1 準拠)。

ro モード では file:...?mode=ro URI で 開いて INSERT が SQLite level で 失敗する
二重防御 (tool 登録側 + connection 側)。
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .config import Config

SCHEMA_VERSION = "1"
_SCHEMA_SQL_PATH = Path(__file__).parent / "schema.sql"


def _load_schema_sql() -> str:
    return _SCHEMA_SQL_PATH.read_text(encoding="utf-8")


def open_connection(config: Config) -> sqlite3.Connection:
    """Open SQLite connection based on config mode.

    - rw: 通常 file path で open、 write 可能
    - ro: file:...?mode=ro URI で open、 SQLite level で write 拒否
    """
    if config.is_readwrite:
        config.root.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(config.db_path))
    else:
        # ro mode: URI mode で ?mode=ro、 file が存在しない時は 空 read-only とみなす
        # (rw で 先に 作られていること が 前提)
        if not config.db_path.exists():
            # ro で file なし = 空 DB として open (書込不能なので initialize されない)
            # このケースを 明示的に エラーにする か 空返却する か は 判断分かれる、
            # design.md では 未指定なので エラーで 明確化
            raise FileNotFoundError(
                f"DB file not found for ro mode: {config.db_path}. "
                f"rw モード で 先に 作成してください (LAB_NOTEBOOK_MODE=rw で 1 回起動)。"
            )
        uri = f"file:{config.db_path}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)

    conn.row_factory = sqlite3.Row
    # ro mode でも これらの PRAGMA は 意味あり
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def initialize_db(config: Config) -> None:
    """Initialize DB schema (idempotent、 CREATE TABLE IF NOT EXISTS 経由)。

    rw モード 専用 (ro で呼ぶと SQLite level エラー)。
    """
    if not config.is_readwrite:
        raise RuntimeError("initialize_db は rw モードでのみ 実行可能")
    config.root.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(config.db_path)) as conn:
        conn.executescript(_load_schema_sql())
        # schema_meta に version 記録
        conn.execute(
            "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('version', ?)",
            (SCHEMA_VERSION,),
        )
        conn.commit()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Explicit transaction context (design.md §6.3 「1 ツール呼び出し = 1 トランザクション」)。

    途中失敗時は 完全 ロールバック。 例外は 呼び出し側に 再 raise。
    """
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
