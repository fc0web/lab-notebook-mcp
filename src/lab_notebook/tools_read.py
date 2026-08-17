"""Read tools (design.md §6.1)。 ro / rw 両方で 登録される。

Provenance ラップ (§5.3) は 該当 tool (lab_get_experiment / lab_get_run) で 適用。
"""
from __future__ import annotations

import sqlite3
from typing import Any

from .config import Config
from .provenance import process_notes, prepend_warning_if_external


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def _rows_to_dicts(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [{k: r[k] for k in r.keys()} for r in rows]


def _fetch_notes_for(conn: sqlite3.Connection, subject_type: str, subject_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, subject_type, subject_id, body, provenance, source_ref, author, created_at "
        "FROM note WHERE subject_type = ? AND subject_id = ? "
        "ORDER BY created_at DESC LIMIT 100",
        (subject_type, subject_id),
    ).fetchall()
    return _rows_to_dicts(rows)


def _fetch_links_for(conn: sqlite3.Connection, subject_type: str, subject_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, subject_type, subject_id, target_system, target_kind, target_id, note, created_at "
        "FROM link WHERE subject_type = ? AND subject_id = ? "
        "ORDER BY created_at DESC LIMIT 100",
        (subject_type, subject_id),
    ).fetchall()
    return _rows_to_dicts(rows)


# ─── Tool implementations ────────────────────────────────────────────────


def lab_stats(conn: sqlite3.Connection, config: Config) -> dict[str, Any]:
    """DB stats: 実験数・run 数・測定点数・DB サイズ・保管 artifact 数。"""
    n_exp = conn.execute("SELECT COUNT(*) AS c FROM experiment").fetchone()["c"]
    n_run = conn.execute("SELECT COUNT(*) AS c FROM run").fetchone()["c"]
    n_meas = conn.execute("SELECT COUNT(*) AS c FROM measurement").fetchone()["c"]
    n_dut = conn.execute("SELECT COUNT(*) AS c FROM dut").fetchone()["c"]
    n_art = conn.execute("SELECT COUNT(*) AS c FROM artifact").fetchone()["c"]
    db_bytes = config.db_path.stat().st_size if config.db_path.exists() else 0
    return {
        "n_experiments": n_exp,
        "n_runs": n_run,
        "n_measurements": n_meas,
        "n_duts": n_dut,
        "n_artifacts": n_art,
        "db_bytes": db_bytes,
        "root": str(config.root),
        "mode": config.mode,
    }


def lab_search_experiments(
    conn: sqlite3.Connection,
    query: str | None = None,
    status: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Experiment 一覧 (query は title/slug/purpose の 部分一致、 大文字小文字無視)。"""
    limit = max(1, min(500, int(limit)))
    sql = ("SELECT e.id, e.slug, e.title, e.status, e.purpose, e.updated_at, "
           "(SELECT COUNT(*) FROM run r WHERE r.experiment_id = e.id AND r.superseded_by IS NULL) AS n_runs "
           "FROM experiment e WHERE 1=1")
    params: list[Any] = []
    if query:
        sql += " AND (LOWER(e.title) LIKE ? OR LOWER(e.slug) LIKE ? OR LOWER(IFNULL(e.purpose, '')) LIKE ?)"
        q = f"%{query.lower()}%"
        params.extend([q, q, q])
    if status:
        sql += " AND e.status = ?"
        params.append(status)
    sql += " ORDER BY e.updated_at DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    return {"experiments": _rows_to_dicts(rows), "count": len(rows)}


def _experiment_by_slug_or_id(conn: sqlite3.Connection, slug_or_id: str | int) -> sqlite3.Row | None:
    if isinstance(slug_or_id, int) or (isinstance(slug_or_id, str) and slug_or_id.isdigit()):
        return conn.execute("SELECT * FROM experiment WHERE id = ?", (int(slug_or_id),)).fetchone()
    return conn.execute("SELECT * FROM experiment WHERE slug = ?", (slug_or_id,)).fetchone()


def lab_get_experiment(conn: sqlite3.Connection, config: Config, slug_or_id: str | int) -> dict[str, Any]:
    """Experiment 詳細 + 直近 run summary + notes + links。 external note は wrap 済。"""
    exp = _experiment_by_slug_or_id(conn, slug_or_id)
    if exp is None:
        return {"error": "experiment_not_found", "slug_or_id": str(slug_or_id)}
    exp_dict = _row_to_dict(exp)
    exp_id = exp_dict["id"]
    recent_runs = _rows_to_dicts(
        conn.execute(
            "SELECT id, started_at, ended_at, status, condition_hash, summary "
            "FROM run WHERE experiment_id = ? AND superseded_by IS NULL "
            "ORDER BY started_at DESC LIMIT 10",
            (exp_id,),
        ).fetchall()
    )
    notes_raw = _fetch_notes_for(conn, "experiment", exp_id)
    notes_wrapped, _ = process_notes(notes_raw)
    links = _fetch_links_for(conn, "experiment", exp_id)
    result = {"experiment": exp_dict, "recent_runs": recent_runs,
              "notes": notes_wrapped, "links": links}
    return prepend_warning_if_external(result, notes_raw)


def lab_list_runs(
    conn: sqlite3.Connection,
    experiment: str | int | None = None,
    dut_type: str | None = None,
    condition_hash: str | None = None,
    since: str | None = None,
    status: str | None = None,
    include_superseded: bool = False,
    limit: int = 50,
) -> dict[str, Any]:
    """Run 一覧。 include_superseded=False で 訂正済 run を 除外 (append-only 準拠)。"""
    limit = max(1, min(500, int(limit)))
    sql = ("SELECT r.id, r.experiment_id, e.slug AS experiment_slug, r.dut_id, "
           "d.dut_type, d.serial, r.started_at, r.ended_at, r.status, r.condition_hash, "
           "r.superseded_by, r.summary, r.instrument, r.benchtop_session_id "
           "FROM run r "
           "LEFT JOIN experiment e ON e.id = r.experiment_id "
           "LEFT JOIN dut d ON d.id = r.dut_id "
           "WHERE 1=1")
    params: list[Any] = []
    if experiment is not None:
        exp = _experiment_by_slug_or_id(conn, experiment)
        if exp is None:
            return {"error": "experiment_not_found", "experiment": str(experiment), "runs": []}
        sql += " AND r.experiment_id = ?"
        params.append(exp["id"])
    if dut_type:
        sql += " AND d.dut_type = ?"
        params.append(dut_type)
    if condition_hash:
        sql += " AND r.condition_hash = ?"
        params.append(condition_hash)
    if since:
        sql += " AND r.started_at >= ?"
        params.append(since)
    if status:
        sql += " AND r.status = ?"
        params.append(status)
    if not include_superseded:
        sql += " AND r.superseded_by IS NULL"
    sql += " ORDER BY r.started_at DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    return {"runs": _rows_to_dicts(rows), "count": len(rows),
            "include_superseded": include_superseded}


def lab_get_run(conn: sqlite3.Connection, config: Config, run_id: int) -> dict[str, Any]:
    """Run 詳細: conditions + measurements 集計 + artifacts メタ + notes (external wrap 済)。"""
    run = conn.execute(
        "SELECT r.*, e.slug AS experiment_slug FROM run r "
        "LEFT JOIN experiment e ON e.id = r.experiment_id WHERE r.id = ?",
        (run_id,),
    ).fetchone()
    if run is None:
        return {"error": "run_not_found", "run_id": run_id}
    run_dict = _row_to_dict(run)
    conditions = _rows_to_dicts(
        conn.execute(
            "SELECT key, value_text, value_num, unit FROM condition WHERE run_id = ? ORDER BY key",
            (run_id,),
        ).fetchall()
    )
    # 集計 measurements (per metric): count/mean/min/max
    meas_summary = _rows_to_dicts(
        conn.execute(
            "SELECT metric, COUNT(*) AS n, AVG(value) AS mean, "
            "MIN(value) AS min_v, MAX(value) AS max_v, "
            "SUM(CASE WHEN verdict='pass' THEN 1 ELSE 0 END) AS n_pass, "
            "SUM(CASE WHEN verdict='fail' THEN 1 ELSE 0 END) AS n_fail "
            "FROM measurement WHERE run_id = ? GROUP BY metric ORDER BY metric",
            (run_id,),
        ).fetchall()
    )
    artifacts = _rows_to_dicts(
        conn.execute(
            "SELECT id, kind, label, rel_path, sha256, bytes, media_type, created_at "
            "FROM artifact WHERE run_id = ? ORDER BY created_at",
            (run_id,),
        ).fetchall()
    )
    notes_raw = _fetch_notes_for(conn, "run", run_id)
    notes_wrapped, _ = process_notes(notes_raw)
    result = {"run": run_dict, "conditions": conditions,
              "measurements_summary": meas_summary, "artifacts": artifacts,
              "notes": notes_wrapped}
    return prepend_warning_if_external(result, notes_raw)


def lab_list_artifacts(conn: sqlite3.Connection, run_id: int) -> dict[str, Any]:
    """Artifact メタデータのみ返す (§5.6 中身は返さない)。"""
    rows = conn.execute(
        "SELECT id, run_id, kind, label, rel_path, sha256, bytes, media_type, created_at "
        "FROM artifact WHERE run_id = ? ORDER BY created_at",
        (run_id,),
    ).fetchall()
    return {"artifacts": _rows_to_dicts(rows), "count": len(rows), "run_id": run_id}


def lab_resolve_artifact(conn: sqlite3.Connection, config: Config, artifact_id: int) -> dict[str, Any]:
    """artifact 絶対 path + sha256 + bytes + media_type (中身は 返さない、 caller が 別途 open)。"""
    from .store import resolve_artifact_path
    row = conn.execute(
        "SELECT id, rel_path, sha256, bytes, media_type FROM artifact WHERE id = ?",
        (artifact_id,),
    ).fetchone()
    if row is None:
        return {"error": "artifact_not_found", "artifact_id": artifact_id}
    d = _row_to_dict(row)
    try:
        abs_path = resolve_artifact_path(config, d["rel_path"])
        d["absolute_path"] = str(abs_path)
    except Exception as e:
        d["absolute_path"] = None
        d["path_error"] = str(e)
    return d


def lab_list_links(conn: sqlite3.Connection, subject_type: str, subject_id: int) -> dict[str, Any]:
    """外部 link 一覧。"""
    if subject_type not in ("experiment", "run", "dut"):
        return {"error": "invalid_subject_type", "subject_type": subject_type}
    return {"links": _fetch_links_for(conn, subject_type, subject_id), "count": None,
            "subject_type": subject_type, "subject_id": subject_id}


def lab_find_by_link(conn: sqlite3.Connection, target_system: str, target_id: str) -> dict[str, Any]:
    """target_system + target_id で 該当 experiment / run / dut を 逆引き。"""
    rows = conn.execute(
        "SELECT subject_type, subject_id, target_system, target_kind, target_id, note, created_at "
        "FROM link WHERE target_system = ? AND target_id = ? "
        "ORDER BY created_at DESC",
        (target_system, target_id),
    ).fetchall()
    return {"matches": _rows_to_dicts(rows), "count": len(rows),
            "target_system": target_system, "target_id": target_id}
