"""Hashing: condition_hash と sha256 (design.md §3.3 準拠)。

condition_hash: 過去試行との 比較を 成立させる 決定論的 hash。
  1. {key: {"v": value_num or value_text, "u": unit}} dict 化
  2. float は 有効数字 6 桁 に 丸めて 文字列化 (repr ブレ排除)
  3. json.dumps sort_keys + no whitespace + non-ASCII 保存
  4. UTF-8 SHA-256 の 先頭 16 桁 hex
"""
from __future__ import annotations

import hashlib
import json
from typing import Any


def _normalize_value(v: Any) -> Any:
    """有効数字 6 桁 に 丸めて 文字列化 (int / float 両方 対象)。 他 type は そのまま。

    int も float に coerce してから 正規化 することで、 `25` と `25.0` が 同 hash に
    畳まれる (isinstance(True, int) の Python quirk 回避のため bool は除外)。
    """
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return f"{float(v):.6g}"
    return v


def condition_hash(conditions: list[dict[str, Any]]) -> str:
    """Compute condition_hash from list of condition dicts.

    Args:
        conditions: [{"key": str, "value_num": float|None, "value_text": str|None,
                      "unit": str|None}, ...]

    Returns:
        sha256 hex 先頭 16 桁 (design.md §3.3 準拠)。
    """
    normalized: dict[str, dict[str, Any]] = {}
    for c in conditions:
        key = c["key"]
        v_num = c.get("value_num")
        v_text = c.get("value_text")
        unit = c.get("unit")
        # value: value_num 優先 (数値がある場合)、 なければ value_text
        if v_num is not None:
            v = _normalize_value(v_num)
        else:
            v = v_text
        normalized[key] = {"v": v, "u": unit}

    payload = json.dumps(
        normalized,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    h = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return h[:16]


def file_sha256(path: str) -> str:
    """Compute full sha256 of a file (for artifact content-addressed storage)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
