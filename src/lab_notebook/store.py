"""Store: content-addressed artifact storage (design.md §5.2 パス封じ込め準拠)。

- artifact 保管先: `$LAB_NOTEBOOK_ROOT/artifacts/<ab>/<sha256>` (sha256 first 2 hex = subdir)
- 同一内容の 二重取り込みは 実体 1 つ (content-addressed dedup)
- 取り込み後 permission 0o444 (read-only)
- 入力 path は `Path.resolve()` + 許可 dir 配下確認 で 脱出防止
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import NamedTuple

from .config import Config
from .hashing import file_sha256


class StoredArtifact(NamedTuple):
    sha256: str
    """Full sha256 hex."""
    rel_path: str
    """artifacts/ 配下の 相対 path (e.g., 'ab/abcdef...')。"""
    bytes: int
    """ファイル bytes。"""
    was_new: bool
    """True = 新規保管、 False = 既存 dedup ヒット (実体は 1 つ)。"""


class IngestError(ValueError):
    """Artifact 取り込み拒否 error (path 脱出、 許可外、 未設定 等)。"""


def _validate_ingest_path(config: Config, source_path: str) -> Path:
    """Validate source_path is within allowed ingest dirs (§5.2)。

    Raises IngestError if:
    - LAB_NOTEBOOK_INGEST_DIRS 未設定 (config.ingest_dirs = ())
    - source_path が 許可 dir 配下でない (symlink 脱出も 拒否)
    - source_path が 存在しない or file でない
    """
    if not config.ingest_dirs:
        raise IngestError(
            "artifact 取り込み拒否: LAB_NOTEBOOK_INGEST_DIRS 環境変数を 設定してください "
            "(コロン区切りで 許可 dir を 指定)"
        )
    src = Path(source_path).expanduser().resolve()
    if not src.exists():
        raise IngestError(f"source_path 存在しません: {source_path}")
    if not src.is_file():
        raise IngestError(f"source_path が file ではない (dir / symlink 等): {source_path}")
    # 許可 dir 配下か 確認 (resolved path 対 resolved allowed dirs)
    for allowed in config.ingest_dirs:
        try:
            src.relative_to(allowed)
            return src
        except ValueError:
            continue
    raise IngestError(
        f"source_path が 許可 dir 配下でない: {src} "
        f"(許可 dirs: {[str(d) for d in config.ingest_dirs]})"
    )


def store_artifact(config: Config, source_path: str) -> StoredArtifact:
    """Ingest an artifact into content-addressed storage.

    Steps (§5.2):
    1. Validate source_path (§5.2 path 封じ込め)
    2. Compute full sha256
    3. Copy to artifacts/<sha256[:2]>/<sha256> (idempotent、 既存なら skip)
    4. Set permission 0o444 (read-only)

    Returns StoredArtifact with dedup flag.
    """
    src = _validate_ingest_path(config, source_path)
    sha = file_sha256(str(src))
    rel = f"{sha[:2]}/{sha}"
    dest = config.artifacts_dir / rel
    was_new = not dest.exists()
    if was_new:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(src), str(dest))
        try:
            os.chmod(str(dest), 0o444)
        except Exception:
            # Windows 等で chmod 効かない環境も許容 (Read-only attribute は Windows 側 別 API)
            pass
    bytes_ = dest.stat().st_size
    return StoredArtifact(sha256=sha, rel_path=rel, bytes=bytes_, was_new=was_new)


def resolve_artifact_path(config: Config, rel_path: str) -> Path:
    """rel_path から 絶対 path を 復元 (artifacts/ 配下 検証付き)。"""
    p = (config.artifacts_dir / rel_path).resolve()
    # 配下確認 (path 逃避防止)
    try:
        p.relative_to(config.artifacts_dir.resolve())
    except ValueError:
        raise IngestError(f"rel_path が artifacts/ 配下でない: {rel_path}")
    return p
