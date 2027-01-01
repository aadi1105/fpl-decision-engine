"""Shared test helpers for verifying active React frontend contracts after Milestone 5 cutover."""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_ROOT = REPO_ROOT / "web"
WEB_SRC = WEB_ROOT / "src"
WEB_DIST = WEB_ROOT / "dist"
CANONICAL_KITS_DIR = WEB_ROOT / "public" / "static" / "assets" / "kits"


def read_react_file(relative_to_web: str) -> str:
    """Read a specific file under web/ as UTF-8 text."""
    return (WEB_ROOT / relative_to_web).read_text(encoding="utf-8")


def read_all_react_sources() -> str:
    """Return concatenated text of web/index.html and all TypeScript/CSS sources under web/src/."""
    parts: list[str] = []
    index_html = WEB_ROOT / "index.html"
    if index_html.is_file():
        parts.append(index_html.read_text(encoding="utf-8"))
    for path in sorted(WEB_SRC.rglob("*")):
        if path.is_file() and path.suffix in {".ts", ".tsx", ".css"}:
            parts.append(f"\n/* FILE: {path.relative_to(WEB_ROOT).as_posix()} */\n")
            parts.append(path.read_text(encoding="utf-8"))
    return "\n".join(parts)
