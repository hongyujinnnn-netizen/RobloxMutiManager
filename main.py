"""Thin entry-point shim delegating to rbx_manager.app.main."""

from __future__ import annotations

from pathlib import Path
import sys


def _ensure_src_on_path() -> None:
    src_dir = Path(__file__).resolve().parent / "src"
    if src_dir.is_dir():
        src_str = str(src_dir)
        if src_str not in sys.path:
            sys.path.insert(0, src_str)


def main() -> int:
    _ensure_src_on_path()
    from rbx_manager.app.main import main as app_main

    return int(app_main())


if __name__ == "__main__":
    sys.exit(main())
