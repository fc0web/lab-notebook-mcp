"""Config: 環境変数の読み取りと検証 (design.md §5.1, §5.2, §11 準拠)。

環境変数 (全 optional 除いて既定値):
  LAB_NOTEBOOK_ROOT         DB + artifacts 保存先 (default: ~/lab-notebook)
  LAB_NOTEBOOK_MODE         'ro' or 'rw' (default: 'ro' = 安全側)
  LAB_NOTEBOOK_INGEST_DIRS  artifact 取り込み許可 dir list、 コロン区切り
                            (default: unset = artifact 取り込み拒否)
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    """Runtime config (frozen、 startup で 1 回 build)。"""

    root: Path
    """DB + artifacts 配置 dir。"""

    mode: str
    """'ro' or 'rw'。 既定 'ro' (安全側、 §5.1)。"""

    ingest_dirs: tuple[Path, ...]
    """artifact 取り込み許可 dir tuple。 空 tuple = 取り込み全拒否 (§5.2)。"""

    @property
    def db_path(self) -> Path:
        return self.root / "notebook.db"

    @property
    def artifacts_dir(self) -> Path:
        return self.root / "artifacts"

    @property
    def is_readonly(self) -> bool:
        return self.mode == "ro"

    @property
    def is_readwrite(self) -> bool:
        return self.mode == "rw"


def load_config() -> Config:
    """Load config from env vars with defaults + validation."""
    root_str = os.environ.get("LAB_NOTEBOOK_ROOT", "").strip()
    if root_str:
        root = Path(root_str).expanduser().resolve()
    else:
        root = (Path.home() / "lab-notebook").resolve()

    mode = os.environ.get("LAB_NOTEBOOK_MODE", "ro").strip().lower()
    if mode not in ("ro", "rw"):
        raise ValueError(
            f"LAB_NOTEBOOK_MODE must be 'ro' or 'rw', got: {mode!r}"
        )

    ingest_str = os.environ.get("LAB_NOTEBOOK_INGEST_DIRS", "").strip()
    if ingest_str:
        parts = [p.strip() for p in ingest_str.split(":") if p.strip()]
        ingest_dirs = tuple(Path(p).expanduser().resolve() for p in parts)
    else:
        ingest_dirs = ()

    return Config(root=root, mode=mode, ingest_dirs=ingest_dirs)
