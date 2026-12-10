"""Automated Python architectural boundary and cycle enforcement tests (PR 1-3).

Enforces strict unidirectional dependency rules across:
  shared -> (leaf)
  infra  -> shared
  domains -> infra, shared
  plugins -> domains, infra, shared
  api    -> domains, infra, shared (and plugins via api.plugins_router only)
  legacy_streamlit -> domains, infra, shared
"""

import ast
from collections import defaultdict
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]

LEGACY_STREAMLIT_SHIMS = frozenset({
    "app",
    "viewer",
    "patient_study_ui",
    "comparison_ui",
    "case_records_ui",
    "case_ui",
    "case_processing",
    "annotation_ui",
    "gaussian_ui",
    "roi_ui",
    "review_ui",
    "local_storage_ui",
})


def _is_root_shim(path: Path) -> bool:
    if path.parent != ROOT:
        return False
    head = path.read_text(encoding="utf-8", errors="ignore")[:120]
    return head.startswith('"""Root compatibility ')


def _module_name(path: Path) -> str:
    rel = path.relative_to(ROOT).with_suffix("")
    name = ".".join(rel.parts)
    if name.endswith(".__init__"):
        name = name[:-9]
    return name


def _iter_production_files() -> list[Path]:
    files: list[Path] = []
    for p in sorted(ROOT.glob("*.py")):
        if not _is_root_shim(p):
            files.append(p)
    for folder in ("api", "plugins", "src"):
        base = ROOT / folder
        if base.exists():
            files.extend(sorted(base.rglob("*.py")))
    return files


def _raw_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
    return found


def _canonical_target(imp: str, known: set[str]) -> str | None:
    if imp in known:
        return imp
    if imp in LEGACY_STREAMLIT_SHIMS:
        mapped = f"src.pacs.legacy_streamlit.{imp}"
        return mapped if mapped in known else None
    parts = imp.split(".")
    for n in range(len(parts) - 1, 0, -1):
        prefix = ".".join(parts[:n])
        if prefix in known:
            return prefix
    return None


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_no_circular_dependencies_in_production_modules(self):
        files = _iter_production_files()
        mod_map = {p: _module_name(p) for p in files}
        known = set(mod_map.values())
        graph: dict[str, set[str]] = defaultdict(set)

        for path, mod in mod_map.items():
            for imp in _raw_imports(path):
                target = _canonical_target(imp, known)
                if target and target != mod:
                    graph[mod].add(target)

        state: dict[str, int] = {}
        cycles: list[list[str]] = []

        def dfs(node: str, stack: list[str]) -> None:
            state[node] = 1
            stack.append(node)
            for nxt in sorted(graph.get(node, ())):
                st = state.get(nxt, 0)
                if st == 1:
                    idx = stack.index(nxt)
                    cycles.append(stack[idx:] + [nxt])
                elif st == 0:
                    dfs(nxt, stack)
            stack.pop()
            state[node] = 2

        for mod in sorted(known):
            if state.get(mod, 0) == 0:
                dfs(mod, [])

        self.assertEqual(cycles, [], f"Circular dependencies detected: {cycles}")

    def test_core_api_plugins_and_shared_never_import_streamlit(self):
        violations: list[str] = []
        forbidden_roots = {"streamlit", "src.pacs.legacy_streamlit"} | LEGACY_STREAMLIT_SHIMS

        for path in _iter_production_files():
            mod = _module_name(path)
            if mod.startswith("src.pacs.legacy_streamlit"):
                continue
            for imp in _raw_imports(path):
                top = imp.split(".")[0]
                if imp in forbidden_roots or top in forbidden_roots or imp.startswith("src.pacs.legacy_streamlit"):
                    violations.append(f"{mod} -> {imp}")

        self.assertEqual(violations, [], f"Streamlit leakage into non-UI modules: {violations}")

    def test_core_does_not_import_plugins_except_composition_router(self):
        violations: list[str] = []
        allowed = {"api.plugins_router"}

        for path in _iter_production_files():
            mod = _module_name(path)
            if mod.startswith("plugins") or mod in allowed:
                continue
            for imp in _raw_imports(path):
                if imp == "plugins" or imp.startswith("plugins."):
                    violations.append(f"{mod} -> {imp}")

        self.assertEqual(violations, [], f"Core/UI modules must not import plugins directly: {violations}")

    def test_strict_layer_boundaries_shared_infra_domains(self):
        violations: list[str] = []
        for path in _iter_production_files():
            mod = _module_name(path)
            imports = _raw_imports(path)
            if mod.startswith("src.pacs.shared"):
                for imp in imports:
                    if imp.startswith(("src.pacs.infra", "src.pacs.domains", "src.pacs.legacy_streamlit", "api", "plugins")):
                        violations.append(f"shared violation: {mod} -> {imp}")
            elif mod.startswith("src.pacs.infra"):
                for imp in imports:
                    if imp.startswith(("src.pacs.domains", "src.pacs.legacy_streamlit", "api", "plugins")):
                        violations.append(f"infra violation: {mod} -> {imp}")
            elif mod.startswith("src.pacs.domains"):
                for imp in imports:
                    if imp.startswith(("src.pacs.legacy_streamlit", "api", "plugins")):
                        violations.append(f"domain violation: {mod} -> {imp}")
        self.assertEqual(violations, [], f"Layer boundary violations: {violations}")

    def test_api_routers_do_not_import_each_other_or_main(self):
        routers_dir = ROOT / "api" / "routers"
        violations: list[str] = []
        for path in sorted(routers_dir.glob("*.py")):
            mod = _module_name(path)
            if mod == "api.routers":
                continue
            for imp in _raw_imports(path):
                if imp == "api.main" or imp.startswith("api.main."):
                    violations.append(f"{mod} -> {imp} (upward import to api.main)")
                if imp.startswith("api.routers.") and imp != mod:
                    violations.append(f"{mod} -> {imp} (cross-router import)")
                if imp == "api.plugins_router":
                    violations.append(f"{mod} -> {imp} (cross-router import)")
        self.assertEqual(violations, [], f"API router boundary violations: {violations}")


if __name__ == "__main__":
    unittest.main()
