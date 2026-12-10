"""Rewrites the matrix in docs/INTERFACES.md from src/zotero_cli/core/surface.py.

Run from the repository root after adding or changing a row:  python scripts/render_interfaces.py
(`tests/unit/core/test_surface.py` fails while the page and the table differ.)"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from tests.unit.core.test_surface import BEGIN, DOC, END, _table  # noqa: E402


def main() -> None:
    text = DOC.read_text(encoding="utf-8")
    head, rest = text.split(BEGIN, 1)
    tail = rest.split(END, 1)[1]
    DOC.write_text(f"{head}{BEGIN}\n{_table()}\n{END}{tail}", encoding="utf-8")
    print(f"updated {DOC.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
