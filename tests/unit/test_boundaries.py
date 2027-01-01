"""AST-based architectural boundary tests for the modular monolith."""

from __future__ import annotations

import ast
from pathlib import Path

MODULES_ROOT = Path(__file__).resolve().parents[2] / "modules"
FORBIDDEN_CROSS_MODULE_SUBMODULES = frozenset({"models_pg", "models_mongo", "repositories"})


def _iter_module_imports(py_file: Path) -> list[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    return imported


def test_no_cross_module_persistence_imports() -> None:
    """Ensure modules never import another module's DB models or repositories."""
    violations: list[str] = []

    for module_dir in sorted(p for p in MODULES_ROOT.iterdir() if p.is_dir()):
        if module_dir.name.startswith("_"):
            continue
        owner = module_dir.name
        for py_file in sorted(module_dir.rglob("*.py")):
            for target in _iter_module_imports(py_file):
                parts = target.split(".")
                if len(parts) >= 3 and parts[0] == "modules":
                    target_module, submodule = parts[1], parts[2]
                    if target_module != owner and submodule in FORBIDDEN_CROSS_MODULE_SUBMODULES:
                        rel = py_file.relative_to(MODULES_ROOT.parent)
                        violations.append(f"{rel} imports forbidden target '{target}'")

    assert not violations, "Cross-module boundary violations found:\n" + "\n".join(violations)
