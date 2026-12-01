"""统计业务 LOC（py/js/html/css，排除 vendor）。"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "node_modules", "data"}
EXTS = {".py", ".js", ".html", ".css"}
SKIP_FILES = {"vue.global.prod.js"}


def iter_files():
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if path.name in SKIP_FILES:
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() in EXTS:
            yield path


def main() -> None:
    total = 0
    by_ext: dict[str, int] = {}
    for f in iter_files():
        n = len(f.read_text(encoding="utf-8", errors="ignore").splitlines())
        total += n
        by_ext[f.suffix] = by_ext.get(f.suffix, 0) + n
    print(f"ROOT={ROOT}")
    print(f"TOTAL={total}")
    for ext, n in sorted(by_ext.items()):
        print(f"  {ext}: {n}")


if __name__ == "__main__":
    main()