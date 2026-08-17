"""Write tools (design.md §6.2)。 rw モード の 時のみ 登録される。

Append-only 原則 (§3.4): 削除ツールなし、 訂正は supersede。
更新許可列: experiment.{status,updated_at} / run.{ended_at,status,summary,superseded_by}。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any

from .config import Config
from .db import transaction
from .hashing import condition_hash
from .store import store_artifact, IngestError


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _experiment_id(conn: sqlite3.Connection, slug_or_id: str | int) -> int | None:
    if isinstance(slug_or_id, int) or (isinstance(slug_or_id, str) and slug_or_id.isdigit()):
        row = conn.execute("SELECT id FROM experiment WHERE id = ?", (int(slug_or_id),)).fetchone()
    else:
        row = conn.execute("SELECT id FROM experiment WHERE slug = ?", (slug_or_id,)).fetchone()
    return row["id"] if row else None


# ─── Experiment ────────────────────────────────────────────────


def lab_create_experiment(
    conn: sqlite3.Connection,
    slug: str,
    title: str,
    purpose: str | None = None,
    hypothesis: str | None = None,
) -> dict[str, Any]:
    """新 experiment 作成。 slug 重複は エラー。"""
    now = _now()
    try:
        with transaction(conn):
            cur = conn.execute(
                "INSERT INTO experiment (slug, title, purpose, hypothesis, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (slug, title, purpose, hypothesis, now, now),
            )
            exp_id = cur.lastrowid
    except sqlite3.IntegrityError:
        return {"error": "slug_already_exists", "slug": slug}
    return {"experiment_id": exp_id, "slug": slug, "title": title, "created_at": now}


def lab_update_experiment_status(
    conn: sqlite3.Connection,
    slug_or_id: str | int,
    status: str,
) -> dict[str, Any]:
    """experiment.status 更新 (append-only 例外的許可列)。"""
    if status not in ("active", "paused", "done", "abandoned"):
        return {"error": "invalid_status", "status": status,
                "allowed": ["active", "paused", "done", "abandoned"]}
    exp_id = _experiment_id(conn, slug_or_id)
    if exp_id is None:
        return {"error": "experiment_not_found", "slug_or_id": str(slug_or_id)}
    now = _now()
    with transaction(conn):
        conn.execute(
            "UPDATE experiment SET status = ?, updated_at = ? WHERE id = ?",
            (status, now, exp_id),
        )
    return {"experiment_id": exp_id, "status": status, "updated_at": now}


# ─── DUT ────────────────────────────────────────────────


def lab_upsert_dut(
    conn: sqlite3.Connection,
    dut_type: str,
    serial: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    """既存 DUT なら 再利用 (id 返却)、 新規なら INSERT。"""
    now = _now()
    existing = conn.execute(
        "SELECT id FROM dut WHERE dut_type = ? AND IFNULL(serial, '') = IFNULL(?, '')",
        (dut_type, serial),
    ).fetchone()
    if existing:
        return {"dut_id": existing["id"], "dut_type": dut_type, "serial": serial,
                "reused": True}
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO dut (dut_type, serial, description, created_at) "
            "VALUES (?, ?, ?, ?)",
            (dut_type, serial, description, now),
        )
        dut_id = cur.lastrowid
    return {"dut_id": dut_id, "dut_type": dut_type, "serial": serial,
            "created_at": now, "reused": False}


# ─── Run ────────────────────────────────────────────────


def lab_start_run(
    conn: sqlite3.Connection,
    experiment: str | int,
    conditions: list[dict[str, Any]] | None = None,
    dut: int | None = None,
    instrument: str | None = None,
    benchtop_session_id: str | None = None,
    operator: str | None = None,
) -> dict[str, Any]:
    """新 run 作成。 conditions から condition_hash を 算出、 単位不整合を 警告。"""
    exp_id = _experiment_id(conn, experiment)
    if exp_id is None:
        return {"error": "experiment_not_found", "experiment": str(experiment)}
    conditions = conditions or []

    # 単位不整合 warning (同 experiment 内で 同 key に 異なる unit)
    warnings: list[str] = []
    if conditions:
        existing_units = conn.execute(
            "SELECT DISTINCT c.key, c.unit FROM condition c "
            "JOIN run r ON r.id = c.run_id "
            "WHERE r.experiment_id = ? AND r.superseded_by IS NULL",
            (exp_id,),
        ).fetchall()
        existing_map: dict[str, set[str | None]] = {}
        for row in existing_units:
            existing_map.setdefault(row["key"], set()).add(row["unit"])
        for c in conditions:
            k = c.get("key")
            u = c.get("unit")
            if k in existing_map and u not in existing_map[k]:
                warnings.append(
                    f"unit mismatch: key='{k}' new_unit={u!r} previous_units={sorted(str(x) for x in existing_map[k])}"
                )

    ch = condition_hash(conditions)
    now = _now()
    with transaction(conn):
        # operator length warning (§5.5)
        op_warn = None
        if operator and len(operator) > 16:
            op_warn = f"operator length > 16 ({len(operator)}): consider initials or handle"
            warnings.append(op_warn)
        cur = conn.execute(
            "INSERT INTO run (experiment_id, dut_id, started_at, operator, instrument, "
            "benchtop_session_id, condition_hash, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (exp_id, dut, now, operator, instrument, benchtop_session_id, ch, now),
        )
        run_id = cur.lastrowid
        for c in conditions:
            conn.execute(
                "INSERT INTO condition (run_id, key, value_text, value_num, unit) "
                "VALUES (?, ?, ?, ?, ?)",
                (run_id, c.get("key"), c.get("value_text"),
                 c.get("value_num"), c.get("unit")),
            )
    return {"run_id": run_id, "experiment_id": exp_id, "condition_hash": ch,
            "started_at": now, "warnings": warnings}


def lab_record_measurements(
    conn: sqlite3.Connection,
    run_id: int,
    measurements: list[dict[str, Any]],
) -> dict[str, Any]:
    """一括 insert。 spec_min/max があれば verdict を pass/fail 自動判定。"""
    row = conn.execute("SELECT id FROM run WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        return {"error": "run_not_found", "run_id": run_id}
    now = _now()
    inserted = 0
    with transaction(conn):
        for m in measurements:
            value = m["value"]
            spec_min = m.get("spec_min")
            spec_max = m.get("spec_max")
            verdict = m.get("verdict")
            if verdict is None:
                if spec_min is not None or spec_max is not None:
                    lo_ok = spec_min is None or value >= spec_min
                    hi_ok = spec_max is None or value <= spec_max
                    verdict = "pass" if (lo_ok and hi_ok) else "fail"
                else:
                    verdict = "unknown"
            conn.execute(
                "INSERT INTO measurement (run_id, metric, value, unit, uncertainty, "
                "spec_min, spec_max, verdict, seq, recorded_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, m["metric"], value, m.get("unit"), m.get("uncertainty"),
                 spec_min, spec_max, verdict, m.get("seq", 0), now),
            )
            inserted += 1
    return {"run_id": run_id, "n_inserted": inserted}


def lab_finish_run(
    conn: sqlite3.Connection,
    run_id: int,
    status: str,
    summary: str | None = None,
) -> dict[str, Any]:
    """run.ended_at + status + summary 設定 (append-only 許可列)。"""
    if status not in ("ok", "failed", "aborted"):
        return {"error": "invalid_status", "status": status,
                "allowed": ["ok", "failed", "aborted"]}
    row = conn.execute("SELECT id FROM run WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        return {"error": "run_not_found", "run_id": run_id}
    now = _now()
    with transaction(conn):
        conn.execute(
            "UPDATE run SET ended_at = ?, status = ?, summary = ? WHERE id = ?",
            (now, status, summary, run_id),
        )
    return {"run_id": run_id, "status": status, "ended_at": now}


def lab_supersede_run(
    conn: sqlite3.Connection,
    old_run_id: int,
    new_run_id: int,
    reason: str,
) -> dict[str, Any]:
    """訂正: old_run を new_run で 上書き (append-only、 supersede pattern)。 note も 自動追記。"""
    old_row = conn.execute("SELECT id FROM run WHERE id = ?", (old_run_id,)).fetchone()
    new_row = conn.execute("SELECT id FROM run WHERE id = ?", (new_run_id,)).fetchone()
    if old_row is None:
        return {"error": "old_run_not_found", "old_run_id": old_run_id}
    if new_row is None:
        return {"error": "new_run_not_found", "new_run_id": new_run_id}
    if old_run_id == new_run_id:
        return {"error": "cannot_supersede_self", "run_id": old_run_id}
    now = _now()
    with transaction(conn):
        conn.execute(
            "UPDATE run SET superseded_by = ? WHERE id = ?",
            (new_run_id, old_run_id),
        )
        conn.execute(
            "INSERT INTO note (subject_type, subject_id, body, provenance, source_ref, "
            "author, created_at) VALUES ('run', ?, ?, 'agent', ?, 'lab-notebook-mcp', ?)",
            (old_run_id, f"Superseded by run {new_run_id}. Reason: {reason}",
             f"run:{new_run_id}", now),
        )
    return {"old_run_id": old_run_id, "new_run_id": new_run_id,
            "superseded_at": now, "reason": reason}


# ─── Notes / Links / Baseline / Safety limit / Artifact ────────


def lab_add_note(
    conn: sqlite3.Connection,
    subject_type: str,
    subject_id: int,
    body: str,
    provenance: str,
    source_ref: str | None = None,
    author: str | None = None,
) -> dict[str, Any]:
    """Note 追加。 provenance='external' なら source_ref 必須 (§5.3)。"""
    if subject_type not in ("experiment", "run", "dut"):
        return {"error": "invalid_subject_type", "subject_type": subject_type}
    if provenance not in ("human", "instrument", "agent", "external"):
        return {"error": "invalid_provenance", "provenance": provenance}
    if provenance == "external" and not source_ref:
        return {"error": "external_requires_source_ref",
                "hint": "provenance='external' の 場合 source_ref (URL/DOI 等) を 必ず 指定"}
    # body 長さ 上限 (§5.6)
    if len(body) > 4000:
        return {"error": "body_too_long", "length": len(body), "max": 4000}
    now = _now()
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO note (subject_type, subject_id, body, provenance, "
            "source_ref, author, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (subject_type, subject_id, body, provenance, source_ref, author, now),
        )
        note_id = cur.lastrowid
    return {"note_id": note_id, "subject_type": subject_type, "subject_id": subject_id,
            "provenance": provenance, "created_at": now}


def lab_add_link(
    conn: sqlite3.Connection,
    subject_type: str,
    subject_id: int,
    target_system: str,
    target_kind: str,
    target_id: str,
    note: str | None = None,
) -> dict[str, Any]:
    """外部リンク追加。 重複 (subject_type, subject_id, target_system, target_kind, target_id) は 無視。"""
    if subject_type not in ("experiment", "run", "dut"):
        return {"error": "invalid_subject_type", "subject_type": subject_type}
    now = _now()
    try:
        with transaction(conn):
            cur = conn.execute(
                "INSERT INTO link (subject_type, subject_id, target_system, target_kind, "
                "target_id, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (subject_type, subject_id, target_system, target_kind, target_id, note, now),
            )
            link_id = cur.lastrowid
        return {"link_id": link_id, "created_at": now, "duplicate": False}
    except sqlite3.IntegrityError:
        return {"duplicate": True, "subject_type": subject_type, "subject_id": subject_id,
                "target_system": target_system, "target_kind": target_kind, "target_id": target_id}


def lab_set_baseline(
    conn: sqlite3.Connection,
    experiment: str | int,
    run_id: int,
    metric: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """回帰検出の baseline 設定 (metric=None なら 全 metric)。 UNIQUE 制約で 上書き。"""
    exp_id = _experiment_id(conn, experiment)
    if exp_id is None:
        return {"error": "experiment_not_found", "experiment": str(experiment)}
    row = conn.execute("SELECT id FROM run WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        return {"error": "run_not_found", "run_id": run_id}
    now = _now()
    with transaction(conn):
        # UNIQUE (experiment_id, metric) - existing なら delete + insert
        conn.execute(
            "DELETE FROM baseline WHERE experiment_id = ? AND IFNULL(metric,'') = IFNULL(?, '')",
            (exp_id, metric),
        )
        cur = conn.execute(
            "INSERT INTO baseline (experiment_id, metric, run_id, reason, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (exp_id, metric, run_id, reason, now),
        )
        baseline_id = cur.lastrowid
    return {"baseline_id": baseline_id, "experiment_id": exp_id, "run_id": run_id,
            "metric": metric, "created_at": now}


def lab_set_safety_limit(
    conn: sqlite3.Connection,
    dut_type: str,
    metric: str,
    max_abs: float,
    unit: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """安全上限 記録専用 (§5.7、 測定器への 出力を止める機構ではない)。 UNIQUE で 上書き。"""
    with transaction(conn):
        conn.execute(
            "DELETE FROM safety_limit WHERE dut_type = ? AND metric = ?",
            (dut_type, metric),
        )
        cur = conn.execute(
            "INSERT INTO safety_limit (dut_type, metric, max_abs, unit, note) "
            "VALUES (?, ?, ?, ?, ?)",
            (dut_type, metric, max_abs, unit, note),
        )
        limit_id = cur.lastrowid
    return {"safety_limit_id": limit_id, "dut_type": dut_type, "metric": metric,
            "max_abs": max_abs, "unit": unit,
            "_reminder": "safety_limit は 記録専用、 実際の 上限強制は benchtop 側の 責務"}


def lab_attach_artifact(
    conn: sqlite3.Connection,
    config: Config,
    run_id: int,
    source_path: str,
    kind: str,
    label: str | None = None,
    media_type: str | None = None,
) -> dict[str, Any]:
    """Artifact 取り込み: path 封じ込め検証 → sha256 → 保管 → DB 登録 (§5.2 準拠)。"""
    row = conn.execute("SELECT id FROM run WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        return {"error": "run_not_found", "run_id": run_id}
    if kind not in ("waveform", "log", "image", "other"):
        return {"error": "invalid_kind", "kind": kind,
                "allowed": ["waveform", "log", "image", "other"]}
    try:
        stored = store_artifact(config, source_path)
    except IngestError as e:
        return {"error": "ingest_rejected", "reason": str(e), "source_path": source_path}
    now = _now()
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO artifact (run_id, kind, label, rel_path, sha256, bytes, "
            "media_type, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, kind, label, stored.rel_path, stored.sha256, stored.bytes,
             media_type, now),
        )
        artifact_id = cur.lastrowid
    return {"artifact_id": artifact_id, "run_id": run_id, "rel_path": stored.rel_path,
            "sha256": stored.sha256, "bytes": stored.bytes,
            "was_new": stored.was_new, "created_at": now}
