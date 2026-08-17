"""Server: mode に応じた ツール登録 (design.md §5.1 モード ゲーティング準拠)。

★ ro モード では 書き込みツールを **そもそも登録しない**。
   「呼ばれてから拒否」 では なく 「存在させない」。 加えて SQLite 接続 も
   file:...?mode=ro URI で 開いて 二重防御。
"""
from __future__ import annotations

import sys
from typing import Any

from mcp.server import MCPServer

from . import __version__
from .config import Config, load_config
from .db import initialize_db, open_connection
from . import tools_read as R
from . import tools_write as W


def build_server(config: Config) -> MCPServer:
    """Build MCP server with mode-appropriate tool registration.

    - ro: read tools のみ 登録 (書き込みツールは 一覧に 存在しない)
    - rw: read + write tools 両方 登録
    """
    if config.is_readwrite:
        initialize_db(config)

    conn = open_connection(config)

    server = MCPServer(
        name="lab-notebook",
        version=__version__,
        instructions=(
            "実験ノート MCP サーバー: 測定の一次資料を 永続化 (append-only + supersede)。"
            "benchtop = 測定器制御 / rei-aios = 理論構築 と 三者分業。 本 server は "
            "SQLite に experiment × run × dut × condition × measurement × artifact × "
            "note × link を 記録、 過去試行検索 + 回帰検出 + 外部リンク管理 を 型付き "
            f"tool で 提供。 現在 mode={config.mode} (書き込みツール "
            f"{'登録あり' if config.is_readwrite else '登録なし = ro'}、 §5.1 モードゲーティング)。"
        ),
    )

    # ─── Read tools (ro / rw 両方で 登録) ───────────────────────

    @server.tool()
    def lab_stats() -> dict[str, Any]:
        """DB stats: 実験数・run 数・測定点数・DB サイズ・保管 artifact 数。"""
        return R.lab_stats(conn, config)

    @server.tool()
    def lab_search_experiments(
        query: str | None = None, status: str | None = None, limit: int = 50,
    ) -> dict[str, Any]:
        """Experiment 一覧 (query は title/slug/purpose 部分一致 大文字小文字無視)。"""
        return R.lab_search_experiments(conn, query, status, limit)

    @server.tool()
    def lab_get_experiment(slug_or_id: str) -> dict[str, Any]:
        """Experiment 詳細 + 直近 run + notes (external wrap) + links。"""
        return R.lab_get_experiment(conn, config, slug_or_id)

    @server.tool()
    def lab_list_runs(
        experiment: str | None = None, dut_type: str | None = None,
        condition_hash: str | None = None, since: str | None = None,
        status: str | None = None, include_superseded: bool = False, limit: int = 50,
    ) -> dict[str, Any]:
        """Run 一覧。 include_superseded=False で 訂正済 除外 (append-only)。"""
        return R.lab_list_runs(conn, experiment, dut_type, condition_hash,
                                since, status, include_superseded, limit)

    @server.tool()
    def lab_get_run(run_id: int) -> dict[str, Any]:
        """Run 詳細: conditions + measurements 集計 + artifacts メタ + notes。"""
        return R.lab_get_run(conn, config, run_id)

    @server.tool()
    def lab_list_artifacts(run_id: int) -> dict[str, Any]:
        """Artifact メタデータのみ (中身は 返さない、 §5.6)。"""
        return R.lab_list_artifacts(conn, run_id)

    @server.tool()
    def lab_resolve_artifact(artifact_id: int) -> dict[str, Any]:
        """Artifact 絶対 path + sha256 + bytes (中身は caller が 別途 open)。"""
        return R.lab_resolve_artifact(conn, config, artifact_id)

    @server.tool()
    def lab_list_links(subject_type: str, subject_id: int) -> dict[str, Any]:
        """外部 link 一覧。"""
        return R.lab_list_links(conn, subject_type, subject_id)

    @server.tool()
    def lab_find_by_link(target_system: str, target_id: str) -> dict[str, Any]:
        """target_system + target_id で 逆引き (rei-aios/git/URL/benchtop link)。"""
        return R.lab_find_by_link(conn, target_system, target_id)

    # ─── Write tools (rw モードでのみ 登録、 §5.1 モードゲーティング核心) ─

    if config.is_readwrite:

        @server.tool()
        def lab_create_experiment(
            slug: str, title: str, purpose: str | None = None,
            hypothesis: str | None = None,
        ) -> dict[str, Any]:
            """新 experiment 作成 (slug 重複 エラー)。"""
            return W.lab_create_experiment(conn, slug, title, purpose, hypothesis)

        @server.tool()
        def lab_update_experiment_status(slug_or_id: str, status: str) -> dict[str, Any]:
            """experiment.status 更新 (append-only 例外的許可列)。"""
            return W.lab_update_experiment_status(conn, slug_or_id, status)

        @server.tool()
        def lab_upsert_dut(
            dut_type: str, serial: str | None = None, description: str | None = None,
        ) -> dict[str, Any]:
            """既存 DUT なら 再利用、 新規なら INSERT。"""
            return W.lab_upsert_dut(conn, dut_type, serial, description)

        @server.tool()
        def lab_start_run(
            experiment: str, conditions: list[dict[str, Any]] | None = None,
            dut: int | None = None, instrument: str | None = None,
            benchtop_session_id: str | None = None, operator: str | None = None,
        ) -> dict[str, Any]:
            """新 run 作成 (condition_hash 算出、 単位不整合 warning)。"""
            return W.lab_start_run(conn, experiment, conditions, dut,
                                    instrument, benchtop_session_id, operator)

        @server.tool()
        def lab_record_measurements(
            run_id: int, measurements: list[dict[str, Any]],
        ) -> dict[str, Any]:
            """一括 insert、 spec_min/max あれば verdict 自動判定。"""
            return W.lab_record_measurements(conn, run_id, measurements)

        @server.tool()
        def lab_finish_run(
            run_id: int, status: str, summary: str | None = None,
        ) -> dict[str, Any]:
            """run.ended_at + status + summary 設定 (append-only 許可列)。"""
            return W.lab_finish_run(conn, run_id, status, summary)

        @server.tool()
        def lab_supersede_run(
            old_run_id: int, new_run_id: int, reason: str,
        ) -> dict[str, Any]:
            """訂正: old_run を new_run で 上書き (append-only supersede pattern)。"""
            return W.lab_supersede_run(conn, old_run_id, new_run_id, reason)

        @server.tool()
        def lab_add_note(
            subject_type: str, subject_id: int, body: str, provenance: str,
            source_ref: str | None = None, author: str | None = None,
        ) -> dict[str, Any]:
            """Note 追加 (external なら source_ref 必須、 §5.3)。"""
            return W.lab_add_note(conn, subject_type, subject_id, body,
                                   provenance, source_ref, author)

        @server.tool()
        def lab_add_link(
            subject_type: str, subject_id: int, target_system: str,
            target_kind: str, target_id: str, note: str | None = None,
        ) -> dict[str, Any]:
            """外部リンク追加 (重複は 無視)。"""
            return W.lab_add_link(conn, subject_type, subject_id,
                                   target_system, target_kind, target_id, note)

        @server.tool()
        def lab_set_baseline(
            experiment: str, run_id: int, metric: str | None = None,
            reason: str | None = None,
        ) -> dict[str, Any]:
            """回帰検出 baseline 設定 (metric=None なら 全 metric)。"""
            return W.lab_set_baseline(conn, experiment, run_id, metric, reason)

        @server.tool()
        def lab_set_safety_limit(
            dut_type: str, metric: str, max_abs: float,
            unit: str | None = None, note: str | None = None,
        ) -> dict[str, Any]:
            """安全上限 記録専用 (§5.7、 実 強制は benchtop 側)。"""
            return W.lab_set_safety_limit(conn, dut_type, metric, max_abs, unit, note)

        @server.tool()
        def lab_attach_artifact(
            run_id: int, source_path: str, kind: str,
            label: str | None = None, media_type: str | None = None,
        ) -> dict[str, Any]:
            """Artifact 取り込み (path 封じ込め + content-addressed + read-only)。"""
            return W.lab_attach_artifact(conn, config, run_id, source_path,
                                          kind, label, media_type)

    return server


def get_registered_tool_names(config: Config) -> list[str]:
    """Test 用 helper: mode に基づく 登録 tool 一覧。 実 server 起動せず 判定可能。"""
    read_tools = [
        "lab_stats", "lab_search_experiments", "lab_get_experiment",
        "lab_list_runs", "lab_get_run", "lab_list_artifacts",
        "lab_resolve_artifact", "lab_list_links", "lab_find_by_link",
    ]
    write_tools = [
        "lab_create_experiment", "lab_update_experiment_status", "lab_upsert_dut",
        "lab_start_run", "lab_record_measurements", "lab_finish_run",
        "lab_supersede_run", "lab_add_note", "lab_add_link",
        "lab_set_baseline", "lab_set_safety_limit", "lab_attach_artifact",
    ]
    if config.is_readwrite:
        return read_tools + write_tools
    return read_tools
