"""Shared test fixtures."""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Iterator

import pytest

from lab_notebook.config import Config, load_config
from lab_notebook.db import initialize_db, open_connection


@pytest.fixture
def tmp_root() -> Iterator[Path]:
    """Temporary LAB_NOTEBOOK_ROOT dir, cleaned up after test."""
    d = tempfile.mkdtemp(prefix="lab-notebook-test-")
    yield Path(d)
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def rw_config(tmp_root: Path) -> Config:
    """Config with rw mode + tmp_root + no ingest dirs."""
    return Config(root=tmp_root, mode="rw", ingest_dirs=())


@pytest.fixture
def ro_config(tmp_root: Path) -> Config:
    """Config with ro mode + tmp_root (DB must be pre-initialized by rw first)."""
    return Config(root=tmp_root, mode="ro", ingest_dirs=())


@pytest.fixture
def rw_conn(rw_config: Config):
    """Open DB in rw mode, initialized, cleanup after test."""
    initialize_db(rw_config)
    conn = open_connection(rw_config)
    yield conn
    conn.close()


@pytest.fixture
def initialized_root(tmp_root: Path) -> Path:
    """Root with DB already initialized (rw), for ro mode tests."""
    cfg = Config(root=tmp_root, mode="rw", ingest_dirs=())
    initialize_db(cfg)
    return tmp_root
