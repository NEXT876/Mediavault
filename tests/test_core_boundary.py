"""Core logic modules directly under mediavault/ must stay Qt-free."""

import ast
from pathlib import Path

import mediavault

CORE_DIR = Path(mediavault.__file__).parent
# Legacy exceptions: __main__.py runs the GUI entry point; media_preview.py has a
# tracked top-level QImage import until migrated into mediavault/gui/; volumes.py
# imports QStorageInfo lazily inside mounted_roots() with an ImportError fallback.
ALLOWED_TOP_LEVEL_QT = {"__main__.py", "media_preview.py"}
ALLOWED_ANY_QT = {"__main__.py", "media_preview.py", "volumes.py"}


def _imports(nodes) -> list[str]:
    return [
        node.module if isinstance(node, ast.ImportFrom) else alias.name
        for node in nodes
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    ]


def test_core_modules_do_not_import_qt():
    top_offenders = []
    any_offenders = []
    for path in sorted(CORE_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if path.name not in ALLOWED_TOP_LEVEL_QT:
            for name in _imports(tree.body):
                if name and (name == "PyQt6" or name.startswith("PyQt6.")):
                    top_offenders.append(f"{path.name}: {name}")
        if path.name not in ALLOWED_ANY_QT:
            for name in _imports(ast.walk(tree)):
                if name and (name == "PyQt6" or name.startswith("PyQt6.")):
                    any_offenders.append(f"{path.name}: {name}")
    assert top_offenders == []
    assert any_offenders == []
