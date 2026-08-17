"""Entry point: `python -m lab_notebook` で stdio サーバー起動。"""
from __future__ import annotations

import sys

from .config import load_config
from .server import build_server


def main() -> int:
    config = load_config()
    server = build_server(config)
    server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
