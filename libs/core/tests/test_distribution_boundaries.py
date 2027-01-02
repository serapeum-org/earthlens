"""Guard the public API boundary between `earthlens-core` and the providers.

`earthlens-core` and the five provider distributions are versioned and released
independently, so a provider that imports an underscore-private core symbol has an
undeclared contract: any core release free to rename its internals breaks the
installed provider at runtime, in one code path, without failing core's own tests.
These tests keep that boundary explicit.

The file has since grown the repo's other layering guards, which share the same
shape -- walk the source, assert a rule no single review would catch. The
largest is the GDAL rule: GIS I/O belongs to pyramids, so `osgeo` must not be
imported anywhere in earthlens, including its tests, tooling and notebooks.
"""

from __future__ import annotations

import ast
import functools
import importlib
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from types import MappingProxyType

import pytest
import yaml

#: Repo root, resolved from this file (libs/core/tests/ -> three levels up).
_ROOT = Path(__file__).resolve().parents[3]

#: The GitHub Actions workflow directory, where the release chain lives.
_WORKFLOWS = _ROOT / ".github" / "workflows"

#: The core packages a provider may import from.
_CORE_ROOTS = {
    "aggregate",
    "base",
    "earthlens",
    "_backends",
    "grids",
    "core",
    # `biodiversity` and `cli` ship from core too. Leaving them out did not
    # merely under-cover the rule — it exempted them, so osm and overture
    # imported `earthlens.biodiversity._helpers` (a private module) for as long
    # as this guard has existed, and it reported a clean boundary.
    "biodiversity",
    "cli",
}

#: Private core modules a provider must not reach into; the public re-export is
#: `earthlens.base`, which exposes every one of these modules' supported names.
_PRIVATE_CORE_MODULES = {"earthlens.base._dates", "earthlens.base._requests"}


def _provider_sources() -> list[Path]:
    """Return every provider source file (excluding build artefacts)."""
    return sorted(
        path
        for path in _ROOT.glob("libs/providers/*/src/earthlens/**/*.py")
        if "build" not in path.parts
    )


def _core_imports(path: Path):
    """Yield `(module, imported_name)` for every `earthlens.*` import in `path`."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if not node.module.startswith("earthlens."):
                continue
            for alias in node.names:
                yield node.module, alias.name


#: GDAL and its siblings belong to pyramids, never to earthlens. `osgeo` is not
#: even importable on its own here -- pyramids vendors it and puts it on the
#: path as a side effect of being imported -- so a bare import is both a layering
#: break and a latent `ModuleNotFoundError`.
_BANNED_GIS_MODULES = frozenset({"osgeo", "gdal", "ogr", "osr"})


def _banned_gis_target(name: str) -> str | None:
    """Return the banned GIS module a dotted import path reaches, else `None`.

    Matching only the first segment would miss the one spelling most likely to
    be reached for: pyramids vendors GDAL at `pyramids/_vendor/osgeo`, and
    CLAUDE.md names that path, so `from pyramids._vendor.osgeo import gdal` is
    documented, rooted at `pyramids`, and exactly what this rule forbids. Any
    segment naming a banned module counts, wherever it sits in the path.
    """
    parts = name.split(".")
    for index, part in enumerate(parts):
        if part in _BANNED_GIS_MODULES:
            return ".".join(parts[: index + 1])
    return None


#: Files allowed to reach for GDAL directly. Empty, and meant to stay that way.
#:
#: It held one entry: `jrc/_helpers.py`, whose `gdal_module()` read a CF `time`
#: coordinate's `units` through the multidim API because under the HDF5 driver
#: (which GDAL picks for any NetCDF-4 over `/vsicurl` on Windows) that attribute
#: never reached `meta_data.get_dimension().attrs`. serapeum-org/pyramids#1078
#: fixed that, pyramids 0.59 shipped it, and the accessor is gone -- so the
#: allowance retired itself: `test_the_allowance_is_still_used` failed on the
#: merge that removed the import, which is exactly what it is for.
#:
#: Adding an entry means a pyramids gap you have filed an issue for. Name the
#: issue here, and note that `test_the_sanctioned_site_imports_pyramids_first`
#: only has something to check while this set is non-empty.
_GDAL_ALLOWED: frozenset[str] = frozenset()


def _enclosing_functions(tree: ast.AST) -> dict[int, ast.AST]:
    """Map each node to the innermost function containing it.

    Carries the current function down the tree rather than reading it back out
    of a traversal order. `ast.walk` happens to be breadth-first today, which
    would make the deepest assignment land last, but its own docstring promises
    "no specified order" -- so depending on that would be building on something
    CPython declines to guarantee.

    A node inside a nested function maps to the inner function alone, which is
    what keeps one GDAL import from being reported once per enclosing function.
    """
    owners: dict[int, ast.AST] = {}
    stack: list[tuple[ast.AST, ast.AST | None]] = [(tree, None)]
    while stack:
        node, current = stack.pop()
        for child in ast.iter_child_nodes(node):
            if current is not None:
                owners[id(child)] = current
            deeper = (
                child
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                else current
            )
            stack.append((child, deeper))
    return owners


def _pyramids_ordering_problems(path: Path) -> list[str]:
    """Return one complaint per GDAL import pyramids does not correctly precede.

    The rule is that `import pyramids` runs inside the same function, above the
    GDAL import: pyramids vendors osgeo and only puts it on the path as a side
    effect of being imported. A module-scope GDAL import breaks that too -- the
    cost is paid on every import of the module, and nothing guarantees pyramids
    ran first -- so both shapes are reported here, not just the ordering.

    "Above" is textual, not reachability: an `import pyramids` guarded by a
    condition that never holds still satisfies the check. Proving it runs would
    need control-flow analysis, and the rule is a layering convention rather
    than a runtime assertion -- the import failing loudly is the backstop.
    """
    tree = ast.parse(_source_text(path), filename=str(path))
    owners = _enclosing_functions(tree)
    problems: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not _is_banned_gis_import(node):
            continue
        func = owners.get(id(node))
        if func is None:
            problems.append((node.lineno, "GDAL imported at module scope"))
            continue
        satisfied = any(
            _imports_pyramids(other) and other.lineno < node.lineno
            for other in ast.walk(func)
        )
        if not satisfied:
            problems.append(
                (
                    node.lineno,
                    f"GDAL imported in {func.name}() with no pyramids above it",
                )
            )
    # Sort on the line number, not the rendered string: lexicographically
    # "line 10" precedes "line 2", which reports a file out of source order.
    return [f"line {line}: {text}" for line, text in sorted(problems)]


#: Directory names that are never repo source. `.ipynb_checkpoints` is Jupyter's
#: autosave and is gitignored, so scanning it would fail the guard on a file the
#: author cannot fix by editing the tracked notebook.
_EXCLUDED_DIRS = frozenset({"build", "__pycache__", ".ipynb_checkpoints"})


def _earthlens_sources() -> list[Path]:
    """Return every earthlens Python file the GDAL rule governs.

    Covers the test and tooling trees and the example notebooks, not just
    shipped source. Both have carried direct GDAL in this repo's history, so a
    rule that watched `src/` alone would be looking in the wrong place.
    """
    return sorted(
        path
        for pattern in (
            "libs/core/src/earthlens/**/*.py",
            "libs/providers/*/src/earthlens/**/*.py",
            "libs/core/tests/**/*.py",
            "libs/providers/*/tests/**/*.py",
            "tools/**/*.py",
            # Notebooks are where this repo's raw-GDAL escape hatches have
            # actually lived, so a rule that skipped them would watch the wrong
            # tree. `_source_text` lifts their code cells out for parsing.
            "docs/examples/**/*.ipynb",
            "examples/**/*.ipynb",
        )
        for path in _ROOT.glob(pattern)
        if not _EXCLUDED_DIRS.intersection(path.parts)
    )


@functools.cache
def _governed_findings() -> MappingProxyType[str, list[tuple[int, str]]]:
    """Return `{path: findings}` for every governed file that has any.

    Cached because two tests ask for it and a full scan parses over a thousand
    files. Read-only for the same reason: a cached mapping is shared, so a
    caller that added or removed a key would be editing what every later test
    sees. Callers build their own filtered views instead.
    """
    return MappingProxyType(
        {
            name: hits
            for path in _earthlens_sources()
            if (hits := _gis_imports(path))
            and (name := str(path.relative_to(_ROOT)).replace("\\", "/"))
        }
    )


#: IPython help on an object: `obj?` / `pd.DataFrame??`. Matched as a whole line
#: rather than by a trailing `?`, so a prose line inside a triple-quoted string
#: ("is this a question?") is left alone -- blanking that would break the string
#: and turn a clean file into an `unparseable` finding.
_IPYTHON_HELP = re.compile(r"[A-Za-z_][\w.]*\?{1,2}")

#: An IPython capture: `files = !ls`, `a, b = !cmd`. The shell escape is what
#: makes the line non-Python; the assignment target itself is ordinary.
_IPYTHON_CAPTURE = re.compile(r"[A-Za-z_][\w\s,.\[\]]*=\s*!.*")


def _source_text(path: Path) -> str:
    """Return a file's Python source, unwrapping a notebook into one module.

    A `.ipynb` is JSON, so its code has to be lifted out before it can be
    parsed. IPython syntax that is not Python -- line magics (`%timeit`), shell
    escapes (`!pip`), captures (`files = !ls`), help (`obj?`) and the entire
    body of a `%%bash`-style cell magic -- is blanked rather than dropped, so a
    reported line number still points at the right place in the concatenated
    cells. Blanking beats skipping the cell, which would stop scanning the rest.
    """
    if path.suffix != ".ipynb":
        return path.read_text(encoding="utf-8")
    notebook = json.loads(path.read_text(encoding="utf-8"))
    lines: list[str] = []
    for cell in notebook.get("cells", []):
        if cell.get("cell_type") != "code":
            continue
        # nbformat types `source` as multiline_string -- a list of lines OR one
        # plain string, both valid. Iterating a string yields CHARACTERS, which
        # would put one character on each line and hide every import in the
        # cell, so normalise the shape before splitting.
        source = cell.get("source") or []
        if isinstance(source, str):
            source = source.splitlines(keepends=True)
        # A cell magic governs the whole cell: `%%bash` makes the body shell,
        # not Python. Only its header line starts with `%`, so blanking per line
        # would hand the shell body to `ast.parse`.
        cell_magic = bool(source) and source[0].lstrip().startswith("%%")
        for line in source:
            body = line.rstrip("\n")
            stripped = body.strip()
            not_python = (
                cell_magic
                or stripped[:1] in {"%", "!", "?"}
                or _IPYTHON_HELP.fullmatch(stripped) is not None
                or _IPYTHON_CAPTURE.fullmatch(stripped) is not None
            )
            lines.append("\n" if not_python else body + "\n")
        lines.append("\n")
    return "".join(lines)


def _gis_imports(path: Path) -> list[tuple[int, str]]:
    """Return `(lineno, what)` for every banned GIS import in `path`.

    Walks the AST rather than grepping, so `from osgeo.gdal import Translate`,
    `import osgeo.gdal as g`, multi-line `from ... import (...)` continuations
    and the dynamic forms are all caught. "Dynamic" means a STRING LITERAL
    argument: `importlib.import_module("osgeo")`, a bare `import_module("osgeo")`
    pulled in with `from importlib import import_module`, and
    `__import__("osgeo")`. A name computed at runtime is out of reach of a static
    walk, and pretending otherwise would overstate what this guard proves.
    """
    found: list[tuple[int, str]] = []
    try:
        tree = ast.parse(_source_text(path), filename=str(path))
    except (SyntaxError, ValueError) as error:
        # A file the guard cannot read is a hole in the guard. Report it as a
        # finding so the failure names the file, rather than letting the whole
        # test error out with a traceback that buries which one was at fault.
        return [(getattr(error, "lineno", 0) or 0, f"unparseable: {error}")]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _banned_gis_target(alias.name):
                    found.append((node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom):
            # `node.level` > 0 is a relative import, which resolves to a sibling
            # module inside earthlens -- a local `osgeo.py` would be odd, but it
            # is not GDAL, so flagging it would be a false positive.
            if not node.level:
                # Check each imported name too: `from pyramids._vendor
                # import osgeo` puts the banned module in the alias, not
                # in `node.module`.
                module = node.module or ""
                for alias in node.names:
                    reached = _banned_gis_target(f"{module}.{alias.name}")
                    if reached:
                        found.append((node.lineno, f"from {reached}"))
                        break
        elif isinstance(node, ast.Call):
            # Match on the callee's NAME, not on the node shape: an attribute
            # call (`importlib.import_module`) and a plain name call (a bare
            # `import_module` imported from importlib, or `__import__`) reach
            # the same place, and keying off the shape silently missed the
            # bare form.
            func = node.func
            if isinstance(func, ast.Attribute):
                called: str | None = func.attr
            elif isinstance(func, ast.Name):
                called = func.id
            else:
                called = None
            target = None
            if (
                called in {"import_module", "__import__"}
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                target = node.args[0].value
            if target and _banned_gis_target(target):
                found.append((node.lineno, f"dynamic:{target}"))
    return found


def _is_banned_gis_import(node: ast.AST) -> bool:
    """Return whether `node` is an absolute import of a banned GIS module.

    Relative imports are excluded: `from .osgeo import gdal` names a sibling
    module inside earthlens, not GDAL, so treating it as a violation would fail
    correct code.
    """
    if isinstance(node, ast.Import):
        return any(_banned_gis_target(alias.name) for alias in node.names)
    if isinstance(node, ast.ImportFrom):
        if node.level:
            return False
        module = node.module or ""
        return any(_banned_gis_target(f"{module}.{alias.name}") for alias in node.names)
    return False


def _imports_pyramids(node: ast.AST) -> bool:
    """Return whether `node` imports pyramids in a form that vendors osgeo.

    A reach into `pyramids._vendor.osgeo` does not count. It is rooted at
    `pyramids`, so a first-segment test would let the banned import satisfy the
    very rule that exists to precede it.
    """
    if _is_banned_gis_import(node):
        return False
    if isinstance(node, ast.Import):
        return any(alias.name.split(".", 1)[0] == "pyramids" for alias in node.names)
    if isinstance(node, ast.ImportFrom):
        # `from pyramids import dataset` imports the PACKAGE first and runs its
        # __init__, so it puts the vendored osgeo on the path exactly as a plain
        # `import pyramids` does. Rejecting this form would fail correct code.
        return not node.level and (node.module or "").split(".", 1)[0] == "pyramids"
    return False


_SOURCES = _provider_sources()
_IDS = [str(path.relative_to(_ROOT)).replace("\\", "/") for path in _SOURCES]


def _unbounded_caches(path: Path) -> list[str]:
    """Return cache-looking names still bound to a fresh unbounded `dict`.

    One entry per declaration, so a file that bounds one cache and leaves two
    beside it is still reported. Matches `{}` and `dict()`, any capitalisation of
    "cache", every target of a tuple/multiple assignment, and declarations nested
    inside a class — the first version saw only module-level `_*CACHE*: ... = {}`
    and would have missed each of those.
    """
    found: list[str] = []

    def is_empty_dict(value: ast.expr | None) -> bool:
        if isinstance(value, ast.Dict):
            return not value.keys
        return (
            isinstance(value, ast.Call)
            and getattr(value.func, "id", "") == "dict"
            and not value.args
            and not value.keywords
        )

    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        targets: list[ast.expr] = []
        if isinstance(node, ast.AnnAssign):
            targets = [node.target]
        elif isinstance(node, ast.Assign):
            targets = list(node.targets)
        else:
            continue
        if not is_empty_dict(node.value):
            continue
        for target in targets:
            names = (
                [e for e in target.elts]
                if isinstance(target, (ast.Tuple, ast.List))
                else [target]
            )
            for name in names:
                ident = getattr(name, "id", None)
                if ident and "cache" in ident.lower():
                    found.append(ident)
    return found


def _separator_replacements(path: Path) -> list[int]:
    """Return line numbers of `.replace(<sep>, "_")` calls on a path separator.

    Matched from the AST, so the quote style is irrelevant — the earlier
    double-quoted string grep missed `osm/_pbf.py`'s single-quoted
    `replace('/', '_')` entirely.
    """
    found: list[int] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr != "replace" or len(node.args) != 2:
            continue
        first, second = node.args
        if not (isinstance(first, ast.Constant) and isinstance(second, ast.Constant)):
            continue
        if first.value in ("/", "\\") and second.value == "_":
            found.append(node.lineno)
    return found


def _swallows_everything(node: ast.AST) -> bool:
    """Whether `node` contains a handler that silently absorbs `Exception`.

    Structural, not textual: an earlier version tested `"pass" in unparse(...)`,
    which matched the substring inside identifiers like `password` and so
    false-positived on functions that actually re-raise. `contextlib.suppress`
    counts too — it is the same swallow written differently.
    """
    for sub in ast.walk(node):
        if isinstance(sub, ast.ExceptHandler):
            names = (
                {sub.type.id}
                if isinstance(sub.type, ast.Name)
                else {
                    e.id
                    for e in getattr(sub.type, "elts", [])
                    if isinstance(e, ast.Name)
                }
            )
            if not names & {"Exception", "BaseException"}:
                continue
            if all(isinstance(s, ast.Pass) for s in sub.body):
                return True
        if isinstance(sub, ast.With):
            for item in sub.items:
                call = item.context_expr
                if (
                    isinstance(call, ast.Call)
                    and getattr(call.func, "attr", getattr(call.func, "id", ""))
                    == "suppress"
                ):
                    return True
    return False


def _quiet_close_lookalikes(path: Path) -> list[str]:
    """Return functions whose body is the quiet-close shape.

    The shape is "look up `close`, call it, swallow whatever it raises" — the
    duplication `earthlens.base.close_quietly` replaced. Detected from the AST so
    renaming the helper cannot hide it.

    Covers module-level *and* method definitions, `async def`, and any body length,
    since the previous version's "one or two statements, module level, `def` only"
    shape was easy to slip past. The discriminator is that `close` is the only
    method called: chc's FTP teardown calls `quit()` first and so is a genuinely
    different protocol-specific sequence, and an unrelated `try: return int(v)
    except Exception: pass` helper calls no method at all.
    """
    found: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not _swallows_everything(node):
            continue
        methods = {
            sub.func.attr
            for sub in ast.walk(node)
            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute)
        }
        # `contextlib.suppress(...)` is itself an attribute call, so it landed
        # in this set and the `== {"close"}` test rejected the very form the
        # docstring says is caught. It is the swallow, not a second method the
        # function calls, so it is discounted here.
        methods.discard("suppress")
        # `close` called, and nothing else — a lone `close` inside a
        # swallow-everything handler is the helper, whatever it is named.
        if methods == {"close"}:
            found.append(node.name)
    return found


class TestNoPrivateCoreImports:
    """No provider imports a private symbol or module from core."""

    @pytest.mark.parametrize("path", _SOURCES, ids=_IDS)
    def test_no_private_symbol_from_core(self, path):
        """A provider may only import public names out of a core package."""
        offenders = [
            f"{module}.{name}"
            for module, name in _core_imports(path)
            if module.split(".")[1] in _CORE_ROOTS
            and module.split(".")[1] != path.parent.name
            # Dunders (`__version__`) are public by convention, not internals.
            and name.startswith("_")
            and not name.startswith("__")
        ]
        assert not offenders, (
            f"{path.name} imports private core symbols {offenders}; promote them to "
            f"the core package's __all__ instead"
        )

    @pytest.mark.parametrize("path", _SOURCES, ids=_IDS)
    def test_no_private_core_module(self, path):
        """A provider imports from `earthlens.base`, not `earthlens.base._dates`."""
        offenders = [
            module
            for module, _name in _core_imports(path)
            if module in _PRIVATE_CORE_MODULES
        ]
        assert not offenders, (
            f"{path.name} imports from private core module(s) {offenders}; use the "
            f"`earthlens.base` re-export"
        )


class TestCoreModuleListsAreCurrent:
    """The hand-written lists of core modules name only modules core ships."""

    def test_every_listed_module_is_shipped(self):
        """A deleted core module leaves no name behind in either list."""
        package = _ROOT / "libs" / "core" / "src" / "earthlens"
        cli_app = importlib.import_module("earthlens.cli.app")
        stale = sorted(
            name
            for name in _CORE_ROOTS | cli_app._CORE_MODULES
            if not (package / f"{name}.py").is_file()
            and not (package / name / "__init__.py").is_file()
        )
        assert not stale, (
            f"{stale} are not core modules any more; remove them from `_CORE_ROOTS` "
            f"here and `_CORE_MODULES` in `earthlens/cli/app.py`"
        )


class TestAggregatePublicSurface:
    """The primitives providers need are part of `aggregate.__all__`."""

    def test_reduce_and_window_groups_are_public(self):
        """Both primitives are importable and exported."""
        from earthlens import aggregate

        assert "reduce_time_axis" in aggregate.__all__
        assert "window_groups" in aggregate.__all__

    def test_public_names_are_importable(self):
        """The promoted names resolve to callables."""
        from earthlens.aggregate import reduce_time_axis, window_groups

        assert callable(reduce_time_axis)
        assert callable(window_groups)

    def test_private_aliases_are_gone(self):
        """The old underscore names are not left behind as a second spelling."""
        from earthlens import aggregate

        assert not hasattr(aggregate, "_reduce")
        assert not hasattr(aggregate, "_window_groups")


class TestSharedHelpersAreNotReimplemented:
    """The base helpers that exist are the ones the providers use."""

    def test_no_provider_reimplements_filename_sanitising(self):
        """Every path-sanitising site routes through `base.safe_filename`.

        The three local sanitisers only replaced path separators, so a
        Windows-illegal character (`:` in a timestamped product id) passed
        straight through into a filename.
        """
        offenders = [
            f"{str(path.relative_to(_ROOT)).replace(chr(92), '/')}:{line}"
            for path in _provider_sources()
            for line in _separator_replacements(path)
        ]
        assert not offenders, (
            f"{offenders} sanitise a path separator by hand; use "
            f"`earthlens.base.safe_filename`, which also strips the "
            f"Windows-illegal characters"
        )

    def test_no_provider_reimplements_quiet_close(self):
        """No provider re-declares the best-effort handle-release shape.

        Matched structurally, on the function's body, rather than by its name: the
        earlier name-grep version passed while two byte-equivalent copies survived
        as `_close_dataset`, certifying a property that did not hold.
        """
        offenders = [
            f"{str(path.relative_to(_ROOT)).replace(chr(92), '/')}::{name}"
            for path in _provider_sources()
            for name in _quiet_close_lookalikes(path)
        ]
        assert not offenders, (
            f"{offenders} re-implement the best-effort close shape; use "
            f"`earthlens.base.close_quietly`"
        )

    def test_close_quietly_is_exported(self):
        """The shared helper is part of the public base surface."""
        from earthlens.base import close_quietly

        assert callable(close_quietly)

    def test_timeout_is_exported(self):
        """The public timeout alias is re-exported from the base package."""
        from earthlens.base import Timeout, __all__
        from earthlens.base.http import Timeout as HttpTimeout

        assert Timeout is HttpTimeout
        assert "Timeout" in __all__


class TestCatalogParseCacheIsBounded:
    """Every backend's parse cache evicts superseded generations."""

    def test_all_catalogs_use_the_bounded_cache(self):
        """Every `(path, mtime)`-keyed parse cache is a bounded one.

        Checks each cache declaration individually, not merely that the file
        mentions `CatalogParseCache` somewhere: the earlier version passed a file
        that converted one cache and left two unbounded beside it.
        """
        scope = [
            *_ROOT.glob("libs/providers/*/src/earthlens/*/catalog.py"),
            _ROOT / "libs/core/src/earthlens/base/providers.py",
        ]
        offenders = [
            f"{str(path.relative_to(_ROOT)).replace(chr(92), '/')}::{name}"
            for path in scope
            for name in _unbounded_caches(path)
        ]
        assert not offenders, (
            f"{offenders} memoise into a plain dict keyed on (path, mtime), which "
            f"retains every past generation; use "
            f"`earthlens.base.yaml_loader.CatalogParseCache`"
        )

    def test_reparsing_after_an_edit_evicts_the_old_entry(self):
        """A second mtime for one path leaves a single entry behind."""
        from earthlens.base.yaml_loader import CatalogParseCache

        cache = CatalogParseCache()
        for mtime in range(50):
            cache[("/catalog.yaml", mtime)] = f"parse {mtime}"
        assert len(cache) == 1
        assert cache[("/catalog.yaml", 49)] == "parse 49"

    def test_distinct_paths_are_retained(self):
        """Bounding is per path, so unrelated catalogs still cache."""
        from earthlens.base.yaml_loader import CatalogParseCache

        cache = CatalogParseCache()
        cache[("/a.yaml", 1)] = "a"
        cache[("/b.yaml", 1)] = "b"
        assert len(cache) == 2

    def test_non_tuple_keys_are_stored_untouched(self):
        """A cache used with a plain key still behaves like a dict."""
        from earthlens.base.yaml_loader import CatalogParseCache

        cache = CatalogParseCache()
        cache["plain"] = 1
        cache["other"] = 2
        assert cache == {"plain": 1, "other": 2}


class TestAuthDefaultPredicate:
    """`AbstractAuth.is_authenticated` defaults to the configured flag."""

    def test_default_is_false_before_configure(self):
        """A fresh auth object reports itself unauthenticated."""
        from pydantic import BaseModel

        from earthlens.base import AbstractAuth

        class _Creds(BaseModel):
            token: str

        class _Auth(AbstractAuth[_Creds]):
            def configure(self):
                self.mark_configured()

        assert _Auth(_Creds(token="x")).is_authenticated() is False

    def test_mark_configured_flips_the_default(self):
        """`mark_configured()` is what the inherited predicate reads."""
        from pydantic import BaseModel

        from earthlens.base import AbstractAuth

        class _Creds(BaseModel):
            token: str

        class _Auth(AbstractAuth[_Creds]):
            def configure(self):
                self.mark_configured()

        auth = _Auth(_Creds(token="x"))
        auth.configure()
        assert auth.is_authenticated() is True

    def test_no_provider_reimplements_the_default_predicate(self):
        """No auth class re-declares `return self._configured`."""
        import ast

        offenders = []
        for path in _ROOT.glob("libs/providers/*/src/earthlens/*/auth.py"):
            for cls in [
                n
                for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                if isinstance(n, ast.ClassDef)
            ]:
                for fn in cls.body:
                    if (
                        isinstance(fn, ast.FunctionDef)
                        and fn.name == "is_authenticated"
                    ):
                        body = [
                            s
                            for s in fn.body
                            if not (
                                isinstance(s, ast.Expr)
                                and isinstance(s.value, ast.Constant)
                            )
                        ]
                        if (
                            "\n".join(ast.unparse(s) for s in body)
                            == "return self._configured"
                        ):
                            offenders.append(f"{path.parent.name}.{cls.name}")
        assert not offenders, (
            f"{offenders} re-declare the inherited default; drop the override"
        )


class TestCatalogLoaderAdoption:
    """ARC-8: a catalog must not re-implement the shared cache-key dance."""

    def _catalog_sources(self):
        """Yield `(path, source)` for every provider `catalog.py`."""
        import pathlib

        root = pathlib.Path(__file__).resolve().parents[2] / "providers"
        for path in sorted(root.rglob("src/earthlens/*/catalog.py")):
            yield path, path.read_text(encoding="utf-8")

    def test_catalog_modules_were_scanned(self):
        """Guard the guard: the glob must actually find the catalogs."""
        found = [p.parent.name for p, _ in self._catalog_sources()]
        assert len(found) > 40, f"only scanned {len(found)} catalogs: {found[:5]}"

    def test_no_catalog_rebuilds_the_mtime_cache_key(self):
        """No loader hand-rolls `st_mtime_ns` — they go through load_catalog.

        Each hand-rolled copy drifts on its own: the size half of the key, the
        missing-file error, and whether a cache hit hands out a shared mutable
        object were all inconsistent before the migration.
        """
        import ast as ast_module

        offenders = []
        for path, source in self._catalog_sources():
            # A mention in a comment or docstring is fine — only a real
            # attribute read means the loader is computing its own key.
            reads_mtime = any(
                isinstance(node, ast_module.Attribute) and node.attr == "st_mtime_ns"
                for node in ast_module.walk(ast_module.parse(source))
            )
            if reads_mtime:
                offenders.append(path.parent.name)
        # All 48 now route through load_catalog, including the five sharded
        # catalogs that used to carry extra work of their own: chc expands
        # regions across two layouts, hdx / earthdata keep a huge `available_*`
        # index in a sibling JSON, and gee / jaxa merge per-family shards. The
        # list stays here (rather than the assertion becoming `not offenders`)
        # so re-introducing a hand-rolled key names the catalog that did it.
        assert sorted(offenders) == [], (
            "these catalogs re-implement the mtime cache key instead of using "
            f"earthlens.base.catalog_source.load_catalog: {sorted(offenders)}"
        )


class TestAggregateCapabilityIsCentral:
    """ARC-1: no backend re-implements the `aggregate=` refusal."""

    def _backend_sources(self):
        """Yield `(path, source)` for every provider `backend.py`."""
        import pathlib

        root = pathlib.Path(__file__).resolve().parents[2] / "providers"
        for path in sorted(root.rglob("src/earthlens/*/backend.py")):
            yield path, path.read_text(encoding="utf-8")

    def test_backends_were_scanned(self):
        """Guard the guard: the glob must actually find the backends."""
        found = [p.parent.name for p, _ in self._backend_sources()]
        assert len(found) > 40, f"only scanned {len(found)}: {found[:5]}"

    def test_no_backend_hand_rolls_the_refusal(self):
        """The policy lives once, in `_refuse_unsupported_aggregate`.

        40 backends used to each declare `aggregate=` and raise their own
        `NotImplementedError`, so the rule was written 40 times and the argument
        sat in the signature of backends it meant nothing to. A backend that
        cannot aggregate now declares nothing; one that can sets
        `SUPPORTS_AGGREGATE` and may add `AGGREGATE_REFUSAL_REASON`.
        """
        import re

        # A *refusal*, not any use of the condition: an implementer legitimately
        # writes `if aggregate is not None:` to branch into the reducer. What
        # must not come back is that branch raising NotImplementedError.
        refusal = re.compile(
            r"if aggregate is not None:\s*\n\s+raise NotImplementedError", re.M
        )
        offenders = [
            path.parent.name
            for path, source in self._backend_sources()
            if refusal.search(source)
        ]
        assert offenders == [], (
            "these backends re-implement the aggregate= refusal instead of "
            f"declaring SUPPORTS_AGGREGATE: {offenders}"
        )

    def test_only_real_implementers_declare_support(self):
        """A backend claiming `SUPPORTS_AGGREGATE` must actually use the argument.

        The reverse of the check above: declaring the capability without wiring
        the reducer would silently accept `aggregate=` and ignore it, which is
        worse than refusing it.
        """
        import ast as ast_module

        liars = []
        for path, source in self._backend_sources():
            # Read the declaration from the AST, not the text: this very test
            # file's own explanatory comments contain the literal
            # `SUPPORTS_AGGREGATE = True`, and so does drought's comment saying
            # it deliberately does *not* declare it.
            declares = False
            for node in ast_module.walk(ast_module.parse(source)):
                # `SUPPORTS_AGGREGATE: bool = True` is an `AnnAssign`, which an
                # `Assign`-only scan would skip — the declaration would be live
                # and this guard blind to it.
                if isinstance(node, ast_module.Assign):
                    names = [getattr(t, "id", "") for t in node.targets]
                    value = node.value
                elif isinstance(node, ast_module.AnnAssign):
                    names = [getattr(node.target, "id", "")]
                    value = node.value
                else:
                    continue
                if (
                    "SUPPORTS_AGGREGATE" in names
                    and getattr(value, "value", None) is True
                ):
                    declares = True
                    break
            if not declares:
                continue
            # Read the AST, not the text. A substring search is fooled by a
            # backend that only *names* the aggregator in its error message —
            # cmip6 did exactly that ("reduce them separately with
            # ...aggregate_netcdf"), and a text scan classified it as an
            # implementer.
            uses_it = False
            for node in ast_module.walk(ast_module.parse(source)):
                if isinstance(node, ast_module.Name) and node.id == "aggregate":
                    uses_it = True
                    break
                if isinstance(node, ast_module.Attribute) and node.attr.startswith(
                    "_aggregate"
                ):
                    uses_it = True
                    break
            # Merely *naming* `aggregate` is not using it. drought declared
            # support while its only references were
            # `if aggregate is not None: raise NotImplementedError` — the name
            # appears, so a name-scan passed it, and the central gate then
            # waved the call through on a declaration that was false. Consuming
            # it means passing it to a call or storing it (openeo and worldpop
            # assign it to an instance attribute rather than forwarding it
            # directly, and both are genuine implementers).
            #
            # Note this cannot be "declares and also raises NotImplementedError
            # about aggregate": s3 legitimately reduces NetCDF and refuses only
            # its COG datasets, and that partial support is not a lie.
            consumes_it = False
            for node in ast_module.walk(ast_module.parse(source)):
                if isinstance(node, ast_module.Call):
                    passed = list(node.args) + [kw.value for kw in node.keywords]
                    if any(
                        isinstance(arg, ast_module.Name) and arg.id == "aggregate"
                        for arg in passed
                    ):
                        consumes_it = True
                        break
                if isinstance(node, (ast_module.Assign, ast_module.AnnAssign)):
                    value = node.value
                    if isinstance(value, ast_module.Name) and value.id == "aggregate":
                        consumes_it = True
                        break
            if not (uses_it and consumes_it):
                liars.append(path.parent.name)
        assert liars == [], (
            f"these declare SUPPORTS_AGGREGATE but never use aggregate: {liars}"
        )


class TestDownloadSignatureContract:
    """ARC-2: `download` has one shape every backend satisfies."""

    def _download_defs(self):
        """Yield `(backend_name, ast.FunctionDef)` for each `download` override."""
        import ast as ast_module
        import pathlib

        root = pathlib.Path(__file__).resolve().parents[2] / "providers"
        for path in sorted(root.rglob("src/earthlens/*/backend.py")):
            tree = ast_module.parse(path.read_text(encoding="utf-8"))
            for node in ast_module.walk(tree):
                if isinstance(node, ast_module.FunctionDef) and node.name == "download":
                    yield path.parent.name, node

    def test_download_overrides_were_found(self):
        """Guard the guard: the walk must actually find the overrides."""
        names = [name for name, _ in self._download_defs()]
        assert len(names) > 40, f"only found {len(names)}: {names[:5]}"

    def test_every_download_takes_progress_bar_first(self):
        """`progress_bar` is the one universal argument, so it comes first.

        The base used to declare `download(self)` while every override took two
        to five arguments. Nothing could catch drift, and the argument order
        varied. Pinning the first parameter keeps a positional
        `download(False)` meaning the same thing on all 48.
        """
        offenders = []
        for name, node in self._download_defs():
            args = [a.arg for a in node.args.args]
            if args[:2] != ["self", "progress_bar"]:
                offenders.append(f"{name}: {args}")
        assert offenders == [], (
            f"download must start with (self, progress_bar, ...): {offenders}"
        )

    def test_capability_arguments_are_annotated(self):
        """A shared argument carries the same annotation everywhere it appears.

        `aggregate=` was spelled four ways across the tree
        (`AggregationConfig | None`, `Any`, `Any | None`, and unannotated), which
        is how a shared contract stops being checkable.
        """
        import ast as ast_module

        expected = {
            "aggregate": "AggregationConfig | None",
            "progress_bar": "bool",
            "errors": "str",
            "force": "bool",
        }
        offenders = []
        for name, node in self._download_defs():
            for arg in node.args.args + node.args.kwonlyargs:
                want = expected.get(arg.arg)
                if want is None:
                    continue
                got = ast_module.unparse(arg.annotation) if arg.annotation else "(none)"
                if got != want:
                    offenders.append(f"{name}.{arg.arg}: {got} (want {want})")
        assert offenders == [], f"annotation drift: {offenders}"


class TestCatalogAutoloadIsShared:
    """ARC-4: the load-if-empty rule lives once, in `AbstractCatalog`."""

    def _catalog_sources(self):
        """Yield `(backend_name, source)` for every provider `catalog.py`."""
        import pathlib

        root = pathlib.Path(__file__).resolve().parents[2] / "providers"
        for path in sorted(root.rglob("src/earthlens/*/catalog.py")):
            yield path.parent.name, path.read_text(encoding="utf-8")

    def test_catalogs_were_scanned(self):
        """Guard the guard: the glob must find the catalogs."""
        names = [name for name, _ in self._catalog_sources()]
        assert len(names) > 40, f"only scanned {len(names)}: {names[:5]}"

    def test_most_catalogs_use_the_shared_autoload(self):
        """The simple shape declares `_autoload`, not its own `model_post_init`.

        A catalog with real post-init work (an alias index, a per-instance
        `OUTPUT_KIND`, a second cache) still overrides `model_post_init` — the
        point is that the *shared* rule is not restated alongside it. This pins
        the ratio so the duplication cannot creep back one catalog at a time.
        """
        autoload, bespoke = [], []
        for name, source in self._catalog_sources():
            if "def _autoload" in source:
                autoload.append(name)
            elif "def model_post_init" in source:
                bespoke.append(name)
        # 32 today. Pinned just under, so losing a handful is a failure
        # rather than a floor that a halved population still clears.
        assert len(autoload) >= 30, (
            f"only {len(autoload)} catalogs use the shared autoload; "
            f"still hand-rolling post-init: {bespoke}"
        )

    def test_no_catalog_reimplements_the_load_if_empty_guard(self):
        """A converted catalog must not also carry the `if not self.datasets` test."""
        offenders = [
            name
            for name, source in self._catalog_sources()
            if "def _autoload" in source and "if not self.datasets" in source
        ]
        assert offenders == [], (
            f"these declare _autoload and still guard on an empty catalog "
            f"themselves, so the rule is applied twice: {offenders}"
        )


class TestRateLimitDeclarationIsWired:
    """ARC-10: a declared `MIN_REQUEST_INTERVAL` must reach an `HttpClient`."""

    def _backend_sources(self):
        """Yield `(backend_name, source)` for every provider `backend.py`."""
        import pathlib

        root = pathlib.Path(__file__).resolve().parents[2] / "providers"
        for path in sorted(root.rglob("src/earthlens/*/backend.py")):
            yield path.parent.name, path.read_text(encoding="utf-8")

    def test_backends_were_scanned(self):
        """Guard the guard: the glob must find the backends."""
        names = [name for name, _ in self._backend_sources()]
        assert len(names) > 40, f"only scanned {len(names)}"

    def test_a_declared_interval_is_passed_to_a_client(self):
        """Declaring a limit without passing it would be decorative.

        `min_interval` sat on `HttpClient` unused by every call site, which is how
        a feature, its lock and its tests end up carried for nothing. A backend
        that now declares a limit has to hand it to the client that makes the
        requests.
        """
        offenders = [
            name
            for name, source in self._backend_sources()
            if "MIN_REQUEST_INTERVAL: float = " in source
            and "min_interval=self.MIN_REQUEST_INTERVAL" not in source
        ]
        assert offenders == [], (
            f"these declare MIN_REQUEST_INTERVAL but never pass it to an "
            f"HttpClient, so nothing paces their requests: {offenders}"
        )

    def test_at_least_one_backend_paces_itself(self):
        """The mechanism is live, not merely available."""
        wired = [
            name
            for name, source in self._backend_sources()
            if "min_interval=self.MIN_REQUEST_INTERVAL" in source
        ]
        assert wired, (
            "no backend passes a rate limit to its client; min_interval is dead "
            "code again"
        )


class TestDocstringSectionsHaveBodies:
    """No Google-style section header is left without content.

    A sweep that deletes the last entry from a `Raises:` block leaves the header
    behind, which renders as an empty section in the docs. That happened here:
    removing the `aggregate=` refusals orphaned 22 `Raises:` headers, and nothing
    objected — ruff and mypy do not read docstring structure.
    """

    def _source_files(self):
        """Yield every provider and core source file, skipping build artefacts."""
        import pathlib

        root = pathlib.Path(__file__).resolve().parents[3]
        for pattern in (
            "libs/providers/*/src/earthlens/**/*.py",
            "libs/core/src/earthlens/**/*.py",
        ):
            for path in sorted(root.glob(pattern)):
                if "build" not in path.parts:
                    yield path

    def test_files_were_scanned(self):
        """Guard the guard: the globs must find the sources."""
        assert len(list(self._source_files())) > 200

    def test_no_orphaned_section_headers(self):
        """Every `Args:` / `Returns:` / `Raises:` / `Yields:` has an indented body."""
        import re

        orphans = []
        for path in self._source_files():
            lines = path.read_text(encoding="utf-8").splitlines()
            for index, line in enumerate(lines):
                match = re.match(r"^(\s+)(Raises|Args|Returns|Yields):\s*$", line)
                if not match:
                    continue
                indent = len(match.group(1))
                nxt = lines[index + 1] if index + 1 < len(lines) else ""
                body_indent = len(nxt) - len(nxt.lstrip()) if nxt.strip() else -1
                if (
                    not nxt.strip()
                    or nxt.strip().startswith('"""')
                    or body_indent <= indent
                ):
                    orphans.append(f"{path.name}:{index + 1} {match.group(2)}:")
        assert orphans == [], f"empty docstring sections: {orphans}"


class TestLimitIsBoundedNotTrimmed:
    """ARC-3: a backend that accepts `limit=` must let it stop the work.

    The failure this guards against is a `limit=` that reads as a cap but is
    really a slice: the backend fetches every product, concatenates, and returns
    the first `n` rows. That bounds the *return value* while the memory and the
    request count stay unbounded, which is the opposite of what a caller passing
    a cap is asking for. A conforming backend validates the cap through
    `check_limit` and routes its assembly through one of the bounding helpers,
    all of which consume their input lazily.
    """

    #: The helpers that consume fragments lazily and stop at the cap.
    #: `_search_fetch_each` qualifies because the base composition itself runs
    #: through `_take_limited` on both its paths (pinned by
    #: `TestSearchFetchEachIsBounded`), so a backend built on it inherits the
    #: bound without naming a helper of its own.
    BOUNDING_HELPERS = (
        "_take_limited",
        "_fetch_limited",
        "iter_download",
        "_search_fetch_each",
    )

    def _pushes_limit_to_the_service(self, source: str) -> bool:
        """Whether the cap is handed to the provider's own query.

        The strongest bound available: the service never sends the rows past
        the cap, so there is nothing to trim client-side and no helper is
        needed. fdsn does this — `limit=self._request_limit` goes into the FDSN
        `get_events` call. Detected structurally (a `limit=` keyword bound to a
        cap attribute, on a call that is not one of the bounding helpers) so a
        backend cannot claim it with a comment.

        `_request_limit` is the provider-side name; `_limit` is the base's
        client-side total. Both count here, because either can legitimately be
        the value a backend forwards to its own query.
        """
        cap_attributes = {"self._limit", "self._request_limit"}
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = (
                func.attr
                if isinstance(func, ast.Attribute)
                else getattr(func, "id", "")
            )
            if name in self.BOUNDING_HELPERS:
                continue
            for keyword in node.keywords:
                if (
                    keyword.arg == "limit"
                    and ast.unparse(keyword.value) in cap_attributes
                ):
                    return True
        return False

    def _backends_accepting_limit(self):
        """Yield `(name, source)` for each backend that takes a `limit`.

        Both entry points count: a cap can arrive as a `download(limit=)`
        keyword (the facade forwards `**kwargs` to it) or as a constructor
        argument held for the whole session, as openaq does. A backend that
        takes one anywhere owes the caller the same guarantee.
        """
        root = Path(__file__).resolve().parents[2] / "providers"
        for path in sorted(root.rglob("src/earthlens/*/backend.py")):
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if not (
                    isinstance(node, ast.FunctionDef)
                    and node.name in {"download", "__init__"}
                ):
                    continue
                args = [a.arg for a in node.args.args + node.args.kwonlyargs]
                if "limit" in args:
                    yield path.parent.name, source
                    break

    def test_some_backends_accept_a_limit(self):
        """Guard the guard: the scan must actually find the converted backends."""
        found = [name for name, _ in self._backends_accepting_limit()]
        # 15 backends take a cap today; a floor of 8 was set before most
        # were converted and would now pass with half of them regressed.
        assert len(found) >= 14, f"only found {found}"

    def test_an_accepted_limit_is_validated(self):
        """An unchecked cap lets `limit=0` or `limit=-1` through to the fetch."""
        offenders = [
            name
            for name, source in self._backends_accepting_limit()
            if "check_limit(" not in source
        ]
        assert offenders == [], (
            f"these accept limit= without validating it through check_limit, so "
            f"a zero or negative cap reaches the fetch loop: {offenders}"
        )

    def test_an_accepted_limit_actually_bounds_the_work(self):
        """Without a lazy helper or a server-side push, a cap is a post-hoc slice."""
        offenders = [
            name
            for name, source in self._backends_accepting_limit()
            if not any(helper in source for helper in self.BOUNDING_HELPERS)
            and not self._pushes_limit_to_the_service(source)
        ]
        assert offenders == [], (
            f"these accept limit= but neither route through "
            f"{self.BOUNDING_HELPERS} nor push the cap into the provider query, "
            f"so every product is still fetched and the cap only trims the "
            f"returned value: {offenders}"
        )

    def test_the_server_side_form_is_recognised_and_not_a_free_pass(self):
        """Guard the guard: the escape hatch must be structural, not textual.

        A backend that merely mentions `limit` in a comment, or passes its own
        page size, must not read as bounded — otherwise the exemption that lets
        fdsn through would excuse every unbounded backend too.
        """
        assert self._pushes_limit_to_the_service(
            "client.get_events(starttime=t, limit=self._limit)"
        )
        assert not self._pushes_limit_to_the_service(
            "# we pass limit=self._limit somewhere\nclient.get(limit=self._page_limit)"
        )
        assert not self._pushes_limit_to_the_service(
            "self._take_limited(frames, limit=self._limit)"
        )


class TestProviderCapsDoNotShadowTheBaseAttribute:
    """`self._limit` is the base's client-side total; providers must not reuse it.

    usgs_water is why this exists. It stored its constructor's *server-side*
    per-request cap in `self._limit` long before the base claimed that name, so
    adding `download(limit=)` made a plain `download()` overwrite it with
    `None` — turning a bounded request into an unbounded one, silently, in the
    one backend family the bounded-result work was supposed to protect. A
    provider-side cap belongs in its own attribute (`_request_limit`).
    """

    #: Attribute the base class owns for the client-side total cap.
    BASE_ATTR = "self._limit"

    def _assignments_to_base_attr(self, source: str) -> list[str]:
        """Return the right-hand sides assigned to `self._limit` in `source`."""
        found: list[str] = []
        for node in ast.walk(ast.parse(source)):
            # `AnnAssign` too: `self._limit: int | None = limit` is the same
            # shadowing written with an annotation, and an `Assign`-only walk
            # lets it back in unflagged.
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                targets, value = [node.target], node.value
            else:
                continue
            for target in targets:
                if ast.unparse(target) == self.BASE_ATTR:
                    found.append(ast.unparse(value))
        return found

    def test_only_a_validated_cap_is_stored_in_the_base_attribute(self):
        """Every write to `self._limit` must be a `check_limit(...)` result.

        A raw `self._limit = limit` is the shape of a provider borrowing the
        name for its own meaning — and it also skips validation.
        """
        offenders: list[str] = []
        root = Path(__file__).resolve().parents[2] / "providers"
        for path in sorted(root.rglob("src/earthlens/*/backend.py")):
            for value in self._assignments_to_base_attr(
                path.read_text(encoding="utf-8")
            ):
                if "check_limit(" not in value:
                    offenders.append(f"{path.parent.name}: self._limit = {value}")
        assert offenders == [], (
            f"these assign something other than a validated cap to the "
            f"base-owned self._limit; a provider-side cap needs its own "
            f"attribute: {offenders}"
        )

    def test_a_provider_side_cap_still_reaches_its_query(self):
        """The renamed attribute is wired, not merely stored.

        Guards the rename itself: moving fdsn/usgs_water to `_request_limit`
        would be a regression if the query kept reading the old name.
        """
        checks = {
            "libs/providers/hazards/src/earthlens/fdsn/backend.py": (
                "limit=self._request_limit,"
            ),
            "libs/providers/ocean/src/earthlens/usgs_water/backend.py": (
                "limit=self._request_limit,"
            ),
        }
        root = Path(__file__).resolve().parents[3]
        for relative, expected in checks.items():
            source = (root / relative).read_text(encoding="utf-8")
            assert expected in source, (
                f"{relative} no longer passes its provider-side cap to the "
                f"query; the server-side bound is gone"
            )


class TestSourceTextIsNotDoubleEncoded:
    """No source file carries mojibake from a UTF-8/cp1252 round-trip.

    Six backends shipped `â€"` where an em-dash belonged — the byte sequence a
    UTF-8 em-dash becomes when it is decoded as cp1252 and re-encoded. It hid
    well: ruff, mypy and the whole suite are indifferent to string *contents*,
    and a Windows terminal renders the mangled bytes back as `—`, so reading
    the file in a console makes it look correct. These strings are user-facing
    (they are the `aggregate=` refusal messages), so the corruption reaches
    error output and the rendered docs.
    """

    #: `â€"` / `â€"` / `â€¦` — the cp1252 re-encodings of U+2014, U+201D, U+2026.
    MOJIBAKE = "\u00e2\u20ac"

    def test_no_source_file_contains_mojibake(self):
        """A `â€`-prefixed sequence is never intentional in this codebase."""
        root = Path(__file__).resolve().parents[3]
        offenders: list[str] = []
        for pattern in (
            "libs/providers/*/src/earthlens/**/*.py",
            "libs/core/src/earthlens/**/*.py",
        ):
            for path in sorted(root.glob(pattern)):
                if "build" in path.parts:
                    continue
                text = path.read_text(encoding="utf-8")
                if self.MOJIBAKE in text:
                    line = next(
                        index
                        for index, content in enumerate(text.splitlines(), 1)
                        if self.MOJIBAKE in content
                    )
                    offenders.append(f"{path.name}:{line}")
        assert offenders == [], (
            f"double-encoded characters found; these render as 'â€\"' in error "
            f"messages and docs: {offenders}"
        )


class TestArgsEntriesAreOnTheirOwnLine:
    """Two `Args:` entries must never share a physical line.

    A scripted docstring edit that inserts `limit:` after `progress_bar:`
    without a newline produces
    `progress_bar: Show a bar.            limit: Cap on the rows...`.
    Python does not care, the tests do not care, and ruff does not read
    docstring structure — but Google-style parsers key on one entry per line,
    so the second parameter silently vanishes from the rendered documentation.
    That happened to nrel and pvgis in this branch.
    """

    def test_no_two_arg_entries_share_a_line(self):
        """Each `name: description` entry starts its own line."""
        import re

        root = Path(__file__).resolve().parents[3]
        offenders: list[str] = []
        pattern = re.compile(r"\S {2,}[a-z_]+:\s")
        for glob in (
            "libs/providers/*/src/earthlens/**/*.py",
            "libs/core/src/earthlens/**/*.py",
        ):
            for path in sorted(root.glob(glob)):
                if "build" in path.parts:
                    continue
                # Scoped to lines *inside* an `Args:` block. The first version
                # skipped any line containing `{}=()[]` instead, which is most
                # real Args prose (`lat_lim: [lat_min, lat_max] in degrees`) —
                # it would have missed the nrel/pvgis defect it was written for.
                in_args = False
                args_indent = 0
                for index, line in enumerate(
                    path.read_text(encoding="utf-8").splitlines(), 1
                ):
                    stripped = line.strip()
                    if not stripped:
                        continue
                    indent = len(line) - len(line.lstrip())
                    if stripped in ("Args:", "Arguments:"):
                        in_args, args_indent = True, indent
                        continue
                    if in_args and indent <= args_indent:
                        in_args = False
                    if not in_args:
                        continue
                    # Doctest lines carry their own `name: value` syntax —
                    # class-body annotations and inline YAML — which is not an
                    # Args entry at all.
                    if stripped.startswith(("#", ">>>", "...")):
                        continue
                    if pattern.search(line):
                        offenders.append(f"{path.name}:{index}")
        assert offenders == [], (
            f"two Args entries share one line, so the second is dropped from "
            f"the rendered docs: {offenders}"
        )


class TestCatalogLoadingUsesOneMechanism:
    """A catalog must not define `_autoload` that its own post-init skips.

    ARC-4 moved 32 catalogs onto the shared `_autoload` hook and deliberately
    left the rest loading inline in their own `model_post_init`. Both are fine.
    What is not fine is a class doing both halves inconsistently: defining
    `_autoload` while overriding `model_post_init` without chaining to the base
    means the hook is never called, and the catalog silently loads by whichever
    path happens to be wired — with the dead one sitting there looking correct.
    """

    def _catalog_classes(self):
        """Yield `(label, ClassDef)` for every `AbstractCatalog` subclass."""
        root = Path(__file__).resolve().parents[2] / "providers"
        for path in sorted(root.rglob("src/earthlens/*/catalog.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.ClassDef):
                    continue
                if any("AbstractCatalog" in ast.unparse(b) for b in node.bases):
                    yield f"{path.parent.name}.{node.name}", node

    def test_catalog_classes_were_found(self):
        """Guard the guard: the scan must reach the shipped catalogs."""
        found = [label for label, _ in self._catalog_classes()]
        # ~48 backends ship a catalog; a floor of 40 fails if the scan
        # silently stops finding most of them.
        assert len(found) >= 40, f"only found {len(found)}: {found}"

    def test_no_catalog_defines_an_autoload_it_never_calls(self):
        """Defining `_autoload` and skipping `super()` leaves it dead."""
        offenders: list[str] = []
        for label, node in self._catalog_classes():
            body = ast.unparse(node)
            defines_autoload = any(
                isinstance(member, ast.FunctionDef) and member.name == "_autoload"
                for member in node.body
            )
            overrides = [
                member
                for member in node.body
                if isinstance(member, ast.FunctionDef)
                and member.name == "model_post_init"
            ]
            if not defines_autoload or not overrides:
                continue
            if "super().model_post_init" not in body:
                offenders.append(label)
        assert offenders == [], (
            f"these define _autoload but override model_post_init without "
            f"calling super(), so the hook never runs: {offenders}"
        )


class TestLimitIsReachableThroughTheFacade:
    """A backend that takes a `limit` must accept it on `download`.

    The facade forwards `**kwargs` to `backend.download`, so a backend whose
    cap lives only on `__init__` answers `EarthLens(...).download(limit=100)`
    with `TypeError: got an unexpected keyword argument`. openaq and fdsn were
    in that shape while thirteen other backends took the keyword happily —
    the same argument name working or failing depending on which backend was
    bound is the kind of inconsistency a user cannot predict.
    """

    def test_every_backend_with_a_cap_takes_it_on_download(self):
        """No backend accepts `limit` only at construction."""
        root = Path(__file__).resolve().parents[2] / "providers"
        offenders: list[str] = []
        for path in sorted(root.rglob("src/earthlens/*/backend.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            takes = {"__init__": False, "download": False}
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name in takes:
                    names = [a.arg for a in node.args.args + node.args.kwonlyargs]
                    takes[node.name] = takes[node.name] or "limit" in names
            if takes["__init__"] and not takes["download"]:
                offenders.append(path.parent.name)
        assert offenders == [], (
            f"these take a limit= at construction but not on download, so "
            f"EarthLens(...).download(limit=...) raises TypeError for them: "
            f"{offenders}"
        )


class TestBoundedResultsDocMatchesTheCode:
    """The `limit=` reference page must list every backend that takes one.

    Documentation that enumerates backends goes stale the moment one is added,
    and a table that silently omits a backend is worse than no table — a reader
    concludes the cap is unavailable there. This pins the list to the code that
    it describes.
    """

    def test_every_capped_backend_appears_in_the_table(self):
        """A backend with `download(limit=)` is named on the page."""
        root = Path(__file__).resolve().parents[3]
        page = root / "docs" / "reference" / "base" / "bounded-results.md"
        assert page.exists(), f"the bounded-results reference page is missing: {page}"
        text = page.read_text(encoding="utf-8")

        missing: list[str] = []
        provider_root = root / "libs" / "providers"
        for path in sorted(provider_root.rglob("src/earthlens/*/backend.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not (isinstance(node, ast.FunctionDef) and node.name == "download"):
                    continue
                names = [a.arg for a in node.args.args + node.args.kwonlyargs]
                if "limit" in names and path.parent.name not in text:
                    missing.append(path.parent.name)
                break
        assert missing == [], (
            f"these backends accept limit= but are not named on "
            f"docs/reference/base/bounded-results.md, so a reader would think "
            f"the cap is unavailable for them: {missing}"
        )


class TestCliIsBackendAgnostic:
    """#863: core's CLI must not name a backend once tooling migration completes.

    Core defines the catalog-tooling mechanism but must own no per-backend
    handler: each provider publishes its refresh / probe / validate handlers
    through the `earthlens.cli` entry-point group, and core's dispatch dicts are
    projected from that discovery (`earthlens._cli_tooling.dispatch_table`).

    The migration is incremental, so the two allow-lists below name the backends
    whose tooling still lives in core's `cli/` — as literal dispatch-dict keys
    (`PENDING`) or as `earthlens.<backend>` imports (`PENDING_IMPORTS`). Each is
    an exact set: migrating a provider deletes it from both, and adding a new
    hard-coded backend fails the test. When both reach `frozenset()`, the exact
    assertions become "core names no backend", which is the closing condition
    for the issue. The `query.DEFAULT_PROVIDER_PRIORITY` ordering tuple is a
    deliberate exception (a UX precedence hint, env-overridable, coupling to no
    provider code), so it is not scanned — only dict keys and imports are.
    """

    #: Backends still named as dispatch-dict keys in core's CLI (shrinks to
    #: empty as #863 lands provider by provider).
    PENDING: frozenset[str] = frozenset()

    #: Backends core's CLI still imports directly (`from earthlens.<backend>`),
    #: also shrinking to empty.
    PENDING_IMPORTS: frozenset[str] = frozenset()

    def _cli_sources(self):
        """Yield every core CLI source file, skipping build artefacts.

        Covers the `cli/` package plus `earthlens/_cli_tooling.py` — the
        discovery mechanism sits one level above `cli/` but is exactly the
        module that defines provider dispatch, so a hard-coded fallback added
        there must be caught too.
        """
        src = Path(__file__).resolve().parents[1] / "src" / "earthlens"
        paths = [*sorted((src / "cli").rglob("*.py")), src / "_cli_tooling.py"]
        for path in paths:
            if "build" not in path.parts:
                yield path

    def _provider_ids(self) -> set[str]:
        """The canonical provider ids (the `earthlens.<id>` package names)."""
        from earthlens.cli.adapter import list_backends

        return {info.provider for info in list_backends()}

    def _provider_keys(self) -> set[str]:
        """Every facade key a hard-coded branch might name — canonical + aliases.

        Keying the dict-key / comparison scans off this (rather than the
        canonical ids only) closes the alias hole: a branch written against an
        alias (`"chirps"` for chc, `"amazon-s3"` for s3) is still recognised as
        naming a backend.
        """
        from earthlens.cli.adapter import known_provider_keys

        return set(known_provider_keys())

    def test_dispatch_dicts_name_exactly_the_pending_backends(self):
        """Every provider-id dict key in core's CLI is an unmigrated backend."""
        provider_keys = self._provider_keys()
        named: set[str] = set()
        for path in self._cli_sources():
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Dict):
                    continue
                for key in node.keys:
                    if isinstance(key, ast.Constant) and key.value in provider_keys:
                        named.add(key.value)
        assert named == self.PENDING, (
            "core CLI dispatch dicts name a set of backends other than the "
            f"pending allow-list; extra={sorted(named - self.PENDING)}, "
            f"missing={sorted(self.PENDING - named)}. Migrate the backend to "
            "earthlens.<backend>.cli and update PENDING (empty = #863 closed)."
        )

    def test_no_provider_id_comparisons_in_core_cli(self):
        """No core CLI branch compares against a backend id / alias string.

        Catches the coupling forms the dict-key scan cannot see: a
        `provider == "gee"` equality, an `!=`, or a membership test against a
        set/list/tuple literal (`provider in {"gee", "ecmwf"}`) — the shapes a
        reintroduced `if`/`elif` dispatch would take. Docstring examples are
        exempt automatically: they parse as a single string constant, never as
        `ast.Compare` nodes.
        """
        provider_keys = self._provider_keys()
        offenders: set[str] = set()
        for path in self._cli_sources():
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Compare):
                    continue
                operands = [node.left, *node.comparators]
                literals: list[ast.expr] = []
                for operand in operands:
                    if isinstance(operand, ast.Set | ast.List | ast.Tuple):
                        literals.extend(operand.elts)
                    else:
                        literals.append(operand)
                for literal in literals:
                    if (
                        isinstance(literal, ast.Constant)
                        and literal.value in provider_keys
                    ):
                        offenders.add(literal.value)
        allowed = self.PENDING | self.PENDING_IMPORTS
        assert offenders <= allowed, (
            "core CLI compares against backend id / alias string(s) "
            f"{sorted(offenders - allowed)} — a hard-coded provider branch. "
            "Dispatch on a role via earthlens._cli_tooling instead."
        )

    def test_no_provider_id_dispatch_shapes_in_core_cli(self):
        """No core CLI branch dispatches on a backend id via subscript/call/match.

        Complements the dict-key and comparison scans by catching the remaining
        shapes a hand-rolled dispatch could take: a constant subscript against a
        name-bound registry (`REGISTRY["gee"]`), a backend id passed as a call
        argument (`table.get("gee")`, `f("ecmwf", ...)`), or a structural
        `match` / `case "gee":`. Docstring examples are exempt automatically
        (they parse as a single string constant, not as these nodes).
        """
        provider_keys = self._provider_keys()
        offenders: set[str] = set()

        def flag(node: ast.expr | None) -> None:
            if isinstance(node, ast.Constant) and node.value in provider_keys:
                offenders.add(node.value)

        for path in self._cli_sources():
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Subscript):
                    flag(node.slice)
                elif isinstance(node, ast.Call):
                    for arg in node.args:
                        flag(arg)
                    for kw in node.keywords:
                        flag(kw.value)
                elif isinstance(node, ast.MatchValue):
                    flag(node.value)
        allowed = self.PENDING | self.PENDING_IMPORTS
        assert offenders <= allowed, (
            "core CLI dispatches on backend id / alias string(s) "
            f"{sorted(offenders - allowed)} via a subscript / call arg / match "
            "case — a hard-coded provider branch. Use a role via "
            "earthlens._cli_tooling instead."
        )

    def test_provider_imports_are_exactly_the_pending_ones(self):
        """Every `earthlens.<backend>` import in core's CLI is unmigrated.

        Scans both `from earthlens.<backend> import …` (`ast.ImportFrom`) and
        the plain `import earthlens.<backend>[.…]` form (`ast.Import`).
        """
        provider_ids = self._provider_ids()
        imported: set[str] = set()
        for path in self._cli_sources():
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                modules: list[str] = []
                if isinstance(node, ast.ImportFrom) and node.module:
                    modules.append(node.module)
                elif isinstance(node, ast.Import):
                    modules.extend(alias.name for alias in node.names)
                for module in modules:
                    parts = module.split(".")
                    if len(parts) > 1 and parts[0] == "earthlens":
                        if parts[1] in provider_ids:
                            imported.add(parts[1])
        assert imported == self.PENDING_IMPORTS, (
            "core CLI imports a set of provider packages other than the pending "
            f"allow-list; extra={sorted(imported - self.PENDING_IMPORTS)}, "
            f"missing={sorted(self.PENDING_IMPORTS - imported)}. Move the handler "
            "into the provider and update PENDING_IMPORTS (empty = #863 closed)."
        )


class TestSingleSecretAuthAdoption:
    """#833: the single-secret credential ceremony lives once, in the base.

    Six backends authenticate with a single *mandatory* API key / token and each
    used to carry the same ceremony by hand: resolve an explicit argument, fall
    back to an environment variable, raise `AuthenticationError` when neither is
    present, then memoise. That ceremony now lives in
    `earthlens.base.SingleSecretAuth`; each backend supplies only its `ENV_VARS`
    / `PROVIDER` and the `_explicit_credential` / `_connect` hooks. This guard
    keeps them on the shared base and off a re-grown `os.environ` fallback.

    The exclusions are deliberate, not omissions:

    * `usgs_water` has the same single-secret *shape* but its token is optional —
      a missing one falls back to anonymous access rather than raising, so it does
      not fit the always-raise `SingleSecretAuth` contract and keeps its own
      `configure`.
    * the multi-field / OAuth backends (`nrel`, `cmems`, `earthdata`, `emdat`,
      `eumetsat`, `jaxa`, `openeo`, `sentinel_hub`, `gee`) resolve more than one
      field and extend `AbstractAuth` directly by design.
    """

    #: Backends whose single mandatory secret must resolve through the base.
    SINGLE_SECRET = frozenset(
        {"airnow", "firms", "iucn", "openaq", "risk_indicators", "wdpa"}
    )

    def _auth_path(self, backend: str) -> Path:
        """Return the one `auth.py` for `backend`, asserting it is unique."""
        matches = sorted(
            _ROOT.glob(f"libs/providers/*/src/earthlens/{backend}/auth.py")
        )
        assert len(matches) == 1, f"expected one auth.py for {backend}, got {matches}"
        return matches[0]

    def test_single_secret_backends_were_found(self):
        """Guard the guard: every named backend resolves to exactly one auth.py."""
        for backend in sorted(self.SINGLE_SECRET):
            assert self._auth_path(backend).exists()

    def test_single_secret_backends_extend_the_shared_base(self):
        """Each single-secret `Auth` subclasses `SingleSecretAuth`, not `AbstractAuth`."""
        offenders = []
        for backend in sorted(self.SINGLE_SECRET):
            tree = ast.parse(self._auth_path(backend).read_text(encoding="utf-8"))
            bases = {
                ast.unparse(base)
                for node in ast.walk(tree)
                if isinstance(node, ast.ClassDef)
                for base in node.bases
            }
            if not any(base.startswith("SingleSecretAuth[") for base in bases):
                offenders.append(backend)
        assert offenders == [], (
            f"these single-secret backends do not extend SingleSecretAuth, so "
            f"they carry their own credential ceremony: {offenders}"
        )

    def test_single_secret_backends_do_not_reimplement_the_env_fallback(self):
        """None of them still reads `os.environ` — the fallback lives in the base.

        The explicit-or-`os.environ.get` chain that raises when the secret is
        absent now lives once in `SingleSecretAuth._resolve_credential`. A read of
        `os.environ` in one of these modules means a hand-rolled copy has crept
        back in.
        """
        offenders = []
        for backend in sorted(self.SINGLE_SECRET):
            source = self._auth_path(backend).read_text(encoding="utf-8")
            for node in ast.walk(ast.parse(source)):
                if (
                    isinstance(node, ast.Attribute)
                    and node.attr == "environ"
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "os"
                ):
                    offenders.append(backend)
                    break
        assert offenders == [], (
            f"these single-secret backends still read os.environ instead of "
            f"delegating the fallback to SingleSecretAuth: {offenders}"
        )


class TestNoDirectGdal:
    """GIS I/O goes through pyramids; earthlens imports `osgeo` nowhere."""

    def test_every_governed_file_parses(self):
        """A file the guard cannot parse is a blind spot, and says so itself."""
        # Kept apart from the GDAL assertion below: a syntax error is not a
        # layering break, and telling its author to use `Dataset` / `NetCDF` or
        # to add the file to `_GDAL_ALLOWED` would send them somewhere useless.
        broken = {
            name: hits
            for name, hits in _governed_findings().items()
            if any(what.startswith("unparseable") for _, what in hits)
        }
        assert broken == {}, (
            "the guard could not parse these, so it cannot vouch for them. Fix the "
            "syntax, or -- for a notebook -- teach `_source_text` the cell form it "
            f"chokes on: {broken}"
        )

    def test_no_unsanctioned_gdal_import(self):
        """Every earthlens source is free of GDAL beyond the declared allowance."""
        unsanctioned = {
            name: [(line, what) for line, what in hits if "unparseable" not in what]
            for name, hits in _governed_findings().items()
            if name not in _GDAL_ALLOWED
        }
        unsanctioned = {name: hits for name, hits in unsanctioned.items() if hits}
        assert unsanctioned == {}, (
            "GIS I/O belongs to pyramids -- use Dataset / NetCDF / FeatureCollection. "
            "If pyramids genuinely cannot do it, file an issue there and add the site "
            f"to _GDAL_ALLOWED with the issue number: {unsanctioned}"
        )

    def test_the_allowance_is_still_used(self):
        """A stale allowance is a lie about the codebase, so it must still bite."""
        if not _GDAL_ALLOWED:
            pytest.skip("the allowance is empty, so no entry in it can be stale")
        live = {
            str(path.relative_to(_ROOT)).replace("\\", "/")
            for path in _earthlens_sources()
            if _gis_imports(path)
        }
        assert _GDAL_ALLOWED <= live, (
            "_GDAL_ALLOWED names a file that no longer imports GDAL; drop the entry: "
            f"{sorted(_GDAL_ALLOWED - live)}"
        )

    def test_the_sanctioned_site_imports_pyramids_first(self):
        """A sanctioned site loads pyramids before osgeo, in that same function."""
        # Skipping rather than passing: with no allowance there is no site to
        # check, and a green tick would claim an assurance nothing produced. The
        # rule itself stays covered -- TestGdalGuardDetection exercises
        # `_pyramids_ordering_problems` directly on synthetic files.
        if not _GDAL_ALLOWED:
            pytest.skip(
                "no sanctioned GDAL site; the rule is covered on synthetic files"
            )
        for name in sorted(_GDAL_ALLOWED):
            problems = _pyramids_ordering_problems(_ROOT / name)
            assert problems == [], f"{name}: {'; '.join(problems)}"


#: `(id, source, has_problem)` for the pyramids-before-osgeo rule. These keep the
#: rule covered while `_GDAL_ALLOWED` is empty and the repo test above skips.
_ORDERING_PROBES = [
    (
        "pyramids-first",
        """
def read():
    import pyramids
    from osgeo import gdal
""",
        False,
    ),
    (
        "pyramids-after",
        """
def read():
    from osgeo import gdal
    import pyramids
""",
        True,
    ),
    (
        "no-pyramids",
        """
def read():
    from osgeo import gdal
""",
        True,
    ),
    (
        "module-scope",
        """
from osgeo import gdal


def read():
    return gdal
""",
        True,
    ),
    (
        "pyramids-in-another-function",
        """
def warm():
    import pyramids


def read():
    from osgeo import gdal
""",
        True,
    ),
    (
        "from-import-vendors-too",
        """
def read():
    from pyramids.dataset import Dataset
    import osgeo.gdal
""",
        False,
    ),
    (
        "unreachable-pyramids",
        """
def read():
    if False:
        import pyramids
    from osgeo import gdal
""",
        False,
    ),
]


#: Every spelling that reaches GDAL, paired with the id it reports under. The
#: guard is only worth its name if it catches all of them, and nothing here is
#: hypothetical -- the bare `import_module` form slipped through until it was
#: probed, because the matcher keyed off the AST node shape instead of the
#: callee's name.
_GDAL_SPELLINGS = [
    ("plain", "import osgeo\n"),
    ("dotted", "import osgeo.gdal\n"),
    ("aliased", "import osgeo.gdal as g\n"),
    ("from", "from osgeo import gdal\n"),
    ("from-dotted", "from osgeo.gdal import Translate\n"),
    ("sibling-ogr", "from ogr import Open\n"),
    ("sibling-osr", "import osr\n"),
    (
        "dynamic-dotted",
        'import importlib\nimportlib.import_module("osgeo")\n',
    ),
    (
        "dynamic-bare",
        'from importlib import import_module\nimport_module("osgeo")\n',
    ),
    ("dynamic-dunder", '__import__("osgeo")\n'),
    # pyramids vendors GDAL at `pyramids/_vendor/osgeo` and CLAUDE.md names that
    # path, so this is the documented spelling -- rooted at `pyramids`, which a
    # first-segment test reads as an ordinary pyramids import.
    ("vendored-from", "from pyramids._vendor.osgeo import gdal\n"),
    ("vendored-import", "import pyramids._vendor.osgeo.gdal as gdal\n"),
    ("vendored-fromlist", "from pyramids._vendor import osgeo\n"),
    (
        "vendored-dynamic",
        'import importlib\nimportlib.import_module("pyramids._vendor.osgeo")\n',
    ),
]

#: Sources that must NOT trip the guard, so it stays usable. The relative forms
#: matter: `from .osgeo import gdal` names a sibling module inside earthlens, so
#: it is not GDAL and flagging it would be a false positive.
_INNOCENT_SOURCES = [
    ("relative-module", "from .osgeo import gdal\n"),
    # The IPython-help rule matches a whole line, so prose that merely ends in a
    # question mark keeps its line -- blanking it would break the string it sits
    # in and report the file as unparseable.
    ("prose-question", 'MSG = """\nis this a question?\n"""\n'),
    ("relative-package", "from . import osgeo\n"),
    ("pyramids", "import pyramids\n"),
    ("pyramids-from", "from pyramids.dataset import Dataset\n"),
    (
        "unrelated-dynamic",
        'import importlib\nimportlib.import_module("json")\n',
    ),
    ("name-merely-contains-osgeo", "import osgeohelper\n"),
]


class TestGdalGuardDetection:
    """The GDAL guard is only as good as what `_gis_imports` can see."""

    @pytest.mark.parametrize(
        "source",
        [src for _, src in _GDAL_SPELLINGS],
        ids=[i for i, _ in _GDAL_SPELLINGS],
    )
    def test_every_gdal_spelling_is_caught(self, source, tmp_path):
        """Each way of reaching GDAL is detected, static or dynamic."""
        probe = tmp_path / "probe.py"
        probe.write_text(source, encoding="utf-8")
        assert _gis_imports(probe), f"guard missed this import:\n{source}"

    @pytest.mark.parametrize(
        "source",
        [src for _, src in _INNOCENT_SOURCES],
        ids=[i for i, _ in _INNOCENT_SOURCES],
    )
    def test_innocent_sources_are_left_alone(self, source, tmp_path):
        """A guard that fires on ordinary imports would be turned off."""
        probe = tmp_path / "probe.py"
        probe.write_text(source, encoding="utf-8")
        assert _gis_imports(probe) == [], f"guard false-positived on:\n{source}"

    @pytest.mark.parametrize(
        "source, has_problem",
        [(src, bad) for _, src, bad in _ORDERING_PROBES],
        ids=[name for name, _, _ in _ORDERING_PROBES],
    )
    def test_pyramids_ordering_is_judged_inside_the_function(
        self, source, has_problem, tmp_path
    ):
        """The pyramids-before-osgeo rule is judged per function, not per file."""
        probe = tmp_path / "probe.py"
        probe.write_text(source, encoding="utf-8")
        assert bool(_pyramids_ordering_problems(probe)) is has_problem, source

    def test_a_nested_function_import_is_reported_once(self, tmp_path):
        """One violation is one complaint, attributed to the innermost function."""
        probe = tmp_path / "probe.py"
        probe.write_text(
            "def outer():\n    def inner():\n        from osgeo import gdal\n",
            encoding="utf-8",
        )
        problems = _pyramids_ordering_problems(probe)
        assert len(problems) == 1, problems
        assert "inner()" in problems[0], problems
        assert "outer()" not in problems[0], problems

    def test_ordering_problems_are_sorted_by_line_number(self, tmp_path):
        """Complaints come back in source order, so line 2 precedes line 10."""
        probe = tmp_path / "probe.py"
        probe.write_text(
            "def a():\n    from osgeo import gdal\n"
            + "\n" * 6
            + "def b():\n    from osgeo import ogr\n",
            encoding="utf-8",
        )
        problems = _pyramids_ordering_problems(probe)
        assert [p.split(":")[0] for p in problems] == ["line 2", "line 10"], problems

    def test_ordering_problems_name_the_line_and_the_function(self, tmp_path):
        """A violation reports where it is, so the failure is actionable."""
        probe = tmp_path / "probe.py"
        probe.write_text("def read():\n    from osgeo import gdal\n", encoding="utf-8")
        problems = _pyramids_ordering_problems(probe)
        assert len(problems) == 1
        assert "line 2" in problems[0], problems
        assert "read()" in problems[0], problems

    def test_a_notebook_code_cell_is_scanned(self, tmp_path):
        """A GDAL import inside a notebook code cell is found, JSON and all."""
        probe = tmp_path / "probe.ipynb"
        probe.write_text(
            json.dumps(
                {
                    "cells": [
                        {
                            "cell_type": "markdown",
                            "source": ["from osgeo import gdal\n"],
                        },
                        {"cell_type": "code", "source": ["import pyramids\n"]},
                        {"cell_type": "code", "source": ["from osgeo import gdal\n"]},
                    ]
                }
            ),
            encoding="utf-8",
        )
        assert _gis_imports(probe), "a code cell's GDAL import was missed"

    def test_a_notebook_markdown_cell_is_not_scanned(self, tmp_path):
        """Prose that mentions the import is not a violation."""
        probe = tmp_path / "probe.ipynb"
        probe.write_text(
            json.dumps(
                {
                    "cells": [
                        {
                            "cell_type": "markdown",
                            "source": ["Do not write `from osgeo import gdal`.\n"],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        assert _gis_imports(probe) == []

    def test_ipython_magics_do_not_break_parsing(self, tmp_path):
        """A cell using `%` / `!` still parses, so the rest of it is scanned."""
        probe = tmp_path / "probe.ipynb"
        probe.write_text(
            json.dumps(
                {
                    "cells": [
                        {
                            "cell_type": "code",
                            "source": [
                                "%matplotlib inline\n",
                                "!echo hello\n",
                                "from osgeo import gdal\n",
                            ],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        assert _gis_imports(probe) == [(3, "from osgeo")]

    def test_a_string_valued_source_is_scanned(self, tmp_path):
        """nbformat allows `source` to be one string, and it is still scanned."""
        # Iterating a string yields characters, which would put one character on
        # each line and hide every import in the cell.
        probe = tmp_path / "probe.ipynb"
        probe.write_text(
            json.dumps(
                {"cells": [{"cell_type": "code", "source": "from osgeo import gdal\n"}]}
            ),
            encoding="utf-8",
        )
        assert _gis_imports(probe) == [(1, "from osgeo")]

    def test_a_string_valued_source_does_not_manufacture_a_finding(self, tmp_path):
        """A clean cell given as one string parses, rather than reporting garbage."""
        probe = tmp_path / "probe.ipynb"
        probe.write_text(
            json.dumps(
                {"cells": [{"cell_type": "code", "source": "import pyramids\nx = 1\n"}]}
            ),
            encoding="utf-8",
        )
        assert _gis_imports(probe) == []

    @pytest.mark.parametrize(
        "source",
        [
            pytest.param(["import os\n", "pd.DataFrame?\n"], id="trailing-help"),
            pytest.param(["files = !ls\n"], id="capture"),
            pytest.param(
                ["if True:\n", "    %matplotlib inline\n", "    x = 1\n"],
                id="indented-magic",
            ),
            pytest.param(["%%bash\n", "echo hello && ls -la\n"], id="cell-magic"),
        ],
    )
    def test_ipython_syntax_is_not_reported_as_a_violation(self, source, tmp_path):
        """Ordinary IPython cell syntax is not Python, and not a GDAL finding."""
        probe = tmp_path / "probe.ipynb"
        probe.write_text(
            json.dumps({"cells": [{"cell_type": "code", "source": source}]}),
            encoding="utf-8",
        )
        assert _gis_imports(probe) == []

    def test_a_cell_magic_does_not_hide_a_later_cell(self, tmp_path):
        """Blanking a `%%bash` body stops at that cell, so the rest stays scanned."""
        probe = tmp_path / "probe.ipynb"
        probe.write_text(
            json.dumps(
                {
                    "cells": [
                        {"cell_type": "code", "source": ["%%bash\n", "echo hi\n"]},
                        {"cell_type": "code", "source": ["from osgeo import gdal\n"]},
                    ]
                }
            ),
            encoding="utf-8",
        )
        assert _gis_imports(probe) == [(4, "from osgeo")]

    def test_the_vendored_path_does_not_satisfy_the_ordering_rule(self, tmp_path):
        """Reaching into pyramids' vendored osgeo is the violation, not the remedy."""
        probe = tmp_path / "probe.py"
        probe.write_text(
            "def read():\n    from pyramids._vendor.osgeo import gdal\n",
            encoding="utf-8",
        )
        assert _pyramids_ordering_problems(probe) != []

    def test_an_unparseable_file_is_reported_not_raised(self, tmp_path):
        """A file the guard cannot parse becomes a finding naming the file."""
        probe = tmp_path / "broken.py"
        probe.write_text("def oops(:\n", encoding="utf-8")
        found = _gis_imports(probe)
        assert found, "a file the guard cannot parse produced no finding"
        assert "unparseable" in found[0][1], found

    def test_generated_and_checkpoint_files_are_not_source(self, monkeypatch, tmp_path):
        """Build output, bytecode caches and Jupyter autosaves are not repo source."""
        # Driven off a tree of our own rather than the repo, since none of these
        # exist here right now and committing one to prove the point would be
        # absurd. `_governed_findings` is cached and reads `_ROOT` too, so this
        # must not call it -- doing so would cache this tmp tree for every later
        # test in the session.
        (tmp_path / "libs/core/src/earthlens").mkdir(parents=True)
        (tmp_path / "libs/core/src/earthlens/real.py").write_text(
            "import pyramids\n", encoding="utf-8"
        )
        (tmp_path / "libs/core/src/earthlens/__pycache__").mkdir()
        (tmp_path / "libs/core/src/earthlens/__pycache__/real.py").write_text(
            "from osgeo import gdal\n", encoding="utf-8"
        )
        (tmp_path / "docs/examples/demo/.ipynb_checkpoints").mkdir(parents=True)
        (tmp_path / "docs/examples/demo/kept.ipynb").write_text(
            json.dumps({"cells": []}), encoding="utf-8"
        )
        (
            tmp_path / "docs/examples/demo/.ipynb_checkpoints/kept-checkpoint.ipynb"
        ).write_text(json.dumps({"cells": []}), encoding="utf-8")

        monkeypatch.setattr(
            sys.modules[_earthlens_sources.__module__], "_ROOT", tmp_path
        )
        governed = {
            str(path.relative_to(tmp_path)).replace("\\", "/")
            for path in _earthlens_sources()
        }
        assert governed == {
            "libs/core/src/earthlens/real.py",
            "docs/examples/demo/kept.ipynb",
        }, f"unexpected file set: {sorted(governed)}"

    def test_the_guard_governs_tests_and_tools_too(self):
        """Every tree the rule claims to cover has governed files in it."""
        # Scope is a behavioural contract, not an implementation detail. An
        # `osgeo` import in a test or a notebook is the same layering break as
        # one in src/, so a glob narrowed back to src/ would un-govern most of
        # the repo.
        #
        # One `any()` per kind of tree does not catch that. Dropping the
        # provider-source pattern leaves all five providers unwatched while a
        # single core file still satisfies "some src is covered". So derive the
        # expectation from the repo's own layout and check it tree by tree: a
        # new provider theme is then covered without editing this test, and a
        # narrowed glob fails naming the trees it dropped.
        governed = {
            str(path.relative_to(_ROOT)).replace("\\", "/")
            for path in _earthlens_sources()
        }
        themes = sorted(
            path.name for path in (_ROOT / "libs/providers").iterdir() if path.is_dir()
        )
        assert len(themes) >= 5, f"provider layout changed unexpectedly: {themes}"

        required = ["libs/core/src", "libs/core/tests", "tools", "docs/examples"]
        required += [f"libs/providers/{theme}/src" for theme in themes]
        required += [f"libs/providers/{theme}/tests" for theme in themes]
        unwatched = [
            tree
            for tree in required
            if not any(name.startswith(f"{tree}/") for name in governed)
        ]
        assert unwatched == [], f"the guard no longer watches: {unwatched}"

        assert any(name.endswith(".ipynb") for name in governed), (
            "the example notebooks are ungoverned, and they are where this repo's "
            "raw-GDAL workarounds have historically lived"
        )
        junk = [
            name
            for name in governed
            if "__pycache__" in name.split("/") or "build" in name.split("/")
        ]
        assert junk == [], f"generated files are not source: {sorted(junk)[:3]}"

    def test_reports_the_line_it_found(self, tmp_path):
        """The offender's line number is reported so the failure is actionable."""
        probe = tmp_path / "probe.py"
        probe.write_text("x = 1\n" + "from osgeo import gdal\n", encoding="utf-8")
        assert _gis_imports(probe) == [(2, "from osgeo")]

    def test_is_banned_gis_import_matches_only_import_nodes(self):
        """The node predicate accepts GDAL imports and rejects anything else."""
        banned = ast.parse("from osgeo import gdal").body[0]
        innocent = ast.parse("import pyramids").body[0]
        call = ast.parse("f()").body[0]
        assert _is_banned_gis_import(banned)
        assert not _is_banned_gis_import(innocent)
        assert not _is_banned_gis_import(call)

    def test_imports_pyramids_matches_every_vendoring_form(self):
        """Any import that loads the pyramids package counts, from-imports included."""
        vendoring = [
            "import pyramids",
            "import pyramids.dataset",
            "from pyramids import dataset",
            "from pyramids.dataset import Dataset",
        ]
        for source in vendoring:
            node = ast.parse(source).body[0]
            assert _imports_pyramids(node), f"{source!r} does vendor osgeo"
        assert not _imports_pyramids(ast.parse("from json import loads").body[0])

    @pytest.mark.parametrize(
        "source",
        [
            pytest.param("from .pyramids import helper", id="relative-module"),
            pytest.param("from . import pyramids", id="relative-package"),
            pytest.param(
                "from pyramids._vendor.osgeo import gdal", id="vendored-osgeo"
            ),
        ],
    )
    def test_imports_pyramids_rejects_what_does_not_vendor_osgeo(self, source):
        """Only the real pyramids package counts as having put osgeo on the path."""
        # A relative `.pyramids` is a sibling module inside earthlens, not the
        # package, so it runs no vendoring __init__. The vendored path is the
        # banned import itself -- letting it count would have it satisfy the very
        # rule that exists to precede it.
        assert not _imports_pyramids(ast.parse(source).body[0])


def _seed_a_role_tree(root: Path, self_relative: str) -> None:
    """Write one file per decision the role scan makes, each carrying a role.

    The scan reports a path relative to the root it walks, so the cases have to
    be laid out as a real tree rather than assembled in memory.
    """
    for relative in (
        "docs/page.md",
        "libs/core/src/earthlens/module.py",
        "examples/notebook.ipynb",
        "docs/notes.txt",
        "planning/unsearched.md",
        self_relative,
    ):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("see :meth:`GEE.download` for the call\n", encoding="utf-8")
    (root / "docs/plain.md").write_text("`Reducer` is the strategy\n", encoding="utf-8")


class TestNoRstRoles:
    """Docs are rendered as Markdown, so an rST cross-reference role is literal text."""

    #: The roles that were swept out of the repository. mkdocstrings parses
    #: docstring bodies as Markdown with no rST handler, so `:class:`Foo``
    #: renders as the text `:class:` followed by inline code - and the three
    #: hand-written Markdown pages that carried them are in the nav, where a
    #: reader sees the prefix directly.
    ROLE = re.compile(r":(?:class|meth|func|data|attr|mod|exc|obj|ref|term):`")

    #: Everything the sweep covered: the six source roots plus the hand-written
    #: docs, the runnable examples and the CI scripts.
    SEARCHED = ("libs", "docs", "examples", ".github", "tools")

    SUFFIXES = frozenset({".py", ".md", ".ipynb"})

    #: This module is the one file that must contain the pattern, because its
    #: negative control below spells out real roles. The exemption is checked
    #: rather than assumed: `test_the_exemption_is_still_needed` fails if this
    #: file ever stops carrying one, which would mean the control went missing.
    SELF = Path(__file__).resolve().relative_to(_ROOT).as_posix()

    def _offenders(self) -> list[str]:
        """Every file under the searched roots that still carries a role."""
        found: list[str] = []
        for root in self.SEARCHED:
            base = _ROOT / root
            if not base.exists():
                continue
            for path in base.rglob("*"):
                if not path.is_file() or path.suffix not in self.SUFFIXES:
                    continue
                try:
                    text = path.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    continue
                relative = path.relative_to(_ROOT).as_posix()
                if relative != self.SELF and self.ROLE.search(text):
                    found.append(relative)
        return sorted(found)

    def test_no_file_carries_an_rst_role(self):
        """The repository is free of rST roles, and stays that way."""
        assert self._offenders() == [], (
            "rST cross-reference roles render as literal text here; use single "
            f"backticks instead: {self._offenders()}"
        )

    def test_the_exemption_is_still_needed(self):
        """The one exempted file must be the one that spells roles out."""
        text = (_ROOT / self.SELF).read_text(encoding="utf-8")
        assert self.ROLE.search(text), (
            f"{self.SELF} no longer carries a role, so its exemption now hides "
            "whatever else lands there - drop it"
        )

    def test_the_search_reaches_the_files_it_claims_to(self):
        """The guard above is only evidence if it actually read the repository."""
        counted = sum(
            1
            for root in self.SEARCHED
            for path in (_ROOT / root).rglob("*")
            if (_ROOT / root).exists()
            and path.is_file()
            and path.suffix in self.SUFFIXES
        )
        assert counted > 1000, f"only {counted} files searched; the roots look wrong"

    def test_the_pattern_matches_a_role_and_spares_plain_code(self):
        """A negative control, so an empty result cannot come from a dead regex."""
        assert self.ROLE.search(":class:`Reducer`")
        assert self.ROLE.search("see :meth:`GEE.download` for the call")
        assert self.ROLE.search(":py:class:`Reducer`")
        assert not self.ROLE.search("`Reducer` is the strategy")
        assert not self.ROLE.search("a dict like {'a': 'b'} and `x`")

    def test_the_scan_reports_the_files_that_carry_a_role(self, monkeypatch, tmp_path):
        """The empty result is evidence only if the scan can report a hit at all.

        The other tests here each check one part in isolation - that the roots
        hold files, that the regex still matches. None of them runs the
        reporting path, so a suffix set that excluded everything, a typo in a
        root name, or an exemption that swallowed the repository would all pass
        green.
        """
        monkeypatch.setattr(sys.modules[__name__], "_ROOT", tmp_path)
        _seed_a_role_tree(tmp_path, self.SELF)
        assert self._offenders() == [
            "docs/page.md",
            "examples/notebook.ipynb",
            "libs/core/src/earthlens/module.py",
        ], (
            "the scan must report a role in each searched suffix, and skip the "
            "unsearched suffix, the unsearched root, the exempted file and the "
            "file that only uses plain inline code"
        )

    def test_an_undecodable_file_is_skipped_rather_than_failing_the_sweep(
        self, monkeypatch, tmp_path
    ):
        """One unreadable byte must not take the whole sweep down with it."""
        monkeypatch.setattr(sys.modules[__name__], "_ROOT", tmp_path)
        (tmp_path / "docs").mkdir(parents=True)
        (tmp_path / "docs/page.md").write_text(
            "see :meth:`GEE.download` for the call\n", encoding="utf-8"
        )
        (tmp_path / "docs/latin1.md").write_bytes(b"\xff\xfe :class:`Reducer`\n")
        assert self._offenders() == ["docs/page.md"], (
            "a file the scan cannot decode must be passed over, not raise"
        )


# ---------------------------------------------------------------------------
# Test-suite hygiene: the three rules the live-gating seam replaced an idiom
# for. Same shape as the GDAL rule above -- walk the source, assert something no
# single review would catch -- but pointed at `tests/` rather than `src/`,
# because that is where each of these regressions actually happened.
# ---------------------------------------------------------------------------

#: Dotted network entry points that must never be reached at *import* time. A
#: `-m "not e2e"` run still imports every module it then deselects, so a probe
#: at module scope (or in a decorator expression, which is evaluated just as
#: eagerly) puts real sockets in the unit lane and makes its skip reason
#: unreadable to both masked-lane guards.
_NETWORK_CALLS: frozenset[str] = frozenset(
    {
        "socket.create_connection",
        "socket.gethostbyname",
        "urllib.request.urlopen",
        "requests.get",
        "requests.head",
        "requests.post",
        "requests.put",
        "requests.delete",
        "requests.request",
        "boto3.client",
        "boto3.resource",
        "HttpClient",
    }
)

#: Words that mark a skip reason as an *availability* skip. One of these in a
#: bare `pytest.skip` is the bug this rule exists for: the two masked-lane
#: guards read an unprefixed skip as "this backend was never configured", so an
#: outage is reported as a missing credential and, beside passing neighbours,
#: reddens the whole lane (issue in `planning/testing`, finding `C1`).
_AVAILABILITY_WORDS = re.compile(
    r"\b(unavailable|unreachable|offline|is down|not responding)\b", re.IGNORECASE
)


def _test_modules() -> list[Path]:
    """Return every test module and conftest across the six members."""
    return sorted(
        path
        for pattern in ("libs/core/tests/**/*.py", "libs/providers/*/tests/**/*.py")
        for path in _ROOT.glob(pattern)
        if not _EXCLUDED_DIRS.intersection(path.parts)
    )


_TEST_MODULES = _test_modules()
_TEST_IDS = [str(p.relative_to(_ROOT)).replace("\\", "/") for p in _TEST_MODULES]


def _dotted(node: ast.AST) -> str:
    """Return the dotted source spelling of a call target (`a.b.c`), or `""`."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _is_network_call(node: ast.Call) -> bool:
    """Return whether `node` calls one of the known network entry points."""
    dotted = _dotted(node.func)
    if dotted in _NETWORK_CALLS:
        return True
    # `from socket import create_connection` / `from requests import get` leave
    # only the bare name, so match the tail too -- but only for the distinctive
    # ones, or every `get()` in the suite would trip.
    return dotted in {"create_connection", "urlopen"}


def _import_time_nodes(tree: ast.Module):
    """Yield the nodes evaluated when the module is imported.

    A function body is deferred, but its *decorators* and argument defaults are
    not: `@pytest.mark.skipif(not _probe(), ...)` runs the probe at import, which
    is exactly the idiom this rule retired.
    """
    stack: list[ast.AST] = list(tree.body)
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            stack.extend(node.decorator_list)
            stack.extend(node.args.defaults)
            stack.extend(d for d in node.args.kw_defaults if d is not None)
            continue
        stack.extend(ast.iter_child_nodes(node))


def _networking_helpers(tree: ast.Module) -> set[str]:
    """Return module-level function names whose body reaches the network."""
    return {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and any(
            isinstance(child, ast.Call) and _is_network_call(child)
            for child in ast.walk(node)
        )
    }


@functools.cache
def _import_time_probes(path: Path) -> tuple[tuple[int, str], ...]:
    """Return `(line, target)` for every network call made at import time."""
    tree = ast.parse(_source_text(path))
    helpers = _networking_helpers(tree)
    found: list[tuple[int, str]] = []
    for node in _import_time_nodes(tree):
        if not isinstance(node, ast.Call):
            continue
        target = _dotted(node.func)
        if _is_network_call(node) or target in helpers:
            found.append((node.lineno, target or "<call>"))
    return tuple(sorted(set(found)))


@functools.cache
def _unprefixed_availability_skips(path: Path) -> tuple[tuple[int, str], ...]:
    """Return `(line, reason)` for every bare `pytest.skip` naming an outage."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(_source_text(path))):
        if not isinstance(node, ast.Call) or _dotted(node.func) != "pytest.skip":
            continue
        if not node.args:
            continue
        text = " ".join(
            part.value
            for part in ast.walk(node.args[0])
            if isinstance(part, ast.Constant) and isinstance(part.value, str)
        )
        if _AVAILABILITY_WORDS.search(text):
            found.append((node.lineno, text.strip()))
    return tuple(sorted(set(found)))


class TestNoImportTimeNetworkProbes:
    """No test module opens a socket while pytest is still collecting."""

    @pytest.mark.parametrize("path", _TEST_MODULES, ids=_TEST_IDS)
    def test_no_probe_at_module_scope(self, path):
        """Reachability is decided by `requires_host` at run time, not at import."""
        offenders = _import_time_probes(path)
        assert not offenders, (
            f"{path.name} reaches the network at import time "
            f"{[f'line {line}: {target}' for line, target in offenders]}. "
            "`-m` deselects after collection, so this runs in the unit lane too: "
            "move the probe behind `@pytest.mark.requires_host(...)` or an autouse "
            "fixture that calls `earthlens.testing.require_reachable`"
        )

    def test_the_walk_sees_a_decorator_expression(self):
        """A probe inside a `skipif` decorator is import-time, and is caught."""
        tree = ast.parse(
            "import socket\n"
            "@pytest.mark.skipif(not socket.create_connection(('h', 443)), reason='x')\n"
            "def test_x():\n"
            "    pass\n"
        )
        calls = [n for n in _import_time_nodes(tree) if isinstance(n, ast.Call)]
        assert any(_is_network_call(call) for call in calls)

    def test_the_walk_leaves_a_function_body_alone(self):
        """The same call inside the test body is exactly what the rule wants."""
        tree = ast.parse(
            "import socket\ndef test_x():\n    socket.create_connection(('h', 443))\n"
        )
        calls = [n for n in _import_time_nodes(tree) if isinstance(n, ast.Call)]
        assert not any(_is_network_call(call) for call in calls)

    def test_a_local_probe_helper_is_followed_one_level(self):
        """`_host_ok()` called at module scope counts as the probe it wraps."""
        tree = ast.parse(
            "import socket\n"
            "def _host_ok(h):\n"
            "    return socket.create_connection((h, 443))\n"
            "_ONLINE = _host_ok('example.org')\n"
        )
        assert "_host_ok" in _networking_helpers(tree)


class TestAvailabilitySkipsCarryTheGuardPrefix:
    """An outage skips through the shared helpers, never a bare `pytest.skip`."""

    @pytest.mark.parametrize("path", _TEST_MODULES, ids=_TEST_IDS)
    def test_no_unprefixed_availability_skip(self, path):
        """A skip that says "unavailable" must be one the guards can count."""
        offenders = _unprefixed_availability_skips(path)
        assert not offenders, (
            f"{path.name} skips for upstream availability without the guard prefix "
            f"{[f'line {line}: {reason!r}' for line, reason in offenders]}. "
            "Use `earthlens.testing.skip_on_upstream(exc)` (classify and re-raise) "
            "or `skip_live_unavailable(reason)`, so a masked lane is diagnosed as an "
            "outage instead of a missing credential"
        )

    def test_the_rule_matches_the_idiom_it_retired(self):
        """The detector fires on the exact spelling the migration removed."""
        tree = ast.parse('pytest.skip(f"EMODnet WCS unavailable: {exc}")')
        node = tree.body[0].value
        text = " ".join(
            part.value
            for part in ast.walk(node.args[0])
            if isinstance(part, ast.Constant) and isinstance(part.value, str)
        )
        assert _AVAILABILITY_WORDS.search(text)

    def test_the_rule_leaves_a_configuration_skip_alone(self):
        """A missing credential is not an outage and must stay a plain skip."""
        assert not _AVAILABILITY_WORDS.search("set AIRNOW_API_KEY to run live e2e")


#: Import roots that only exist when an optional extra is installed. Derived
#: from the `[project.optional-dependencies]` tables of the seven distributions
#: (distribution name -> import name, which differ often enough to be worth
#: spelling out: `earthengine-api` -> `ee`, `hdx-python-api` -> `hdx`,
#: `herbie-data` -> `herbie`, `isimip-client` -> `isimip_client`).
_OPTIONAL_SDKS: frozenset[str] = frozenset(
    {
        "airbase",
        "argopy",
        "asf_search",
        "boto3",
        "botocore",
        "cartopy",
        "cdsapi",
        "copernicusmarine",
        "dataretrieval",
        "duckdb",
        "earthaccess",
        "ee",
        "erddapy",
        "eumdac",
        "googleapiclient",
        "gportal",
        "hdx",
        "herbie",
        "isimip_client",
        "obspy",
        "ohsome",
        "openeo",
        "osmium",
        "overpy",
        "overturemaps",
        "py7zr",
        "pygbif",
        "pyobis",
        "pyramids_eo",
        "pyrosm",
        "rtree",
        "sentinelhub",
        "tropycal",
        "utm",
        "worldpoppy",
    }
)

#: Test modules permitted a hard module-scope SDK import, each with the reason.
#: Empty: every remaining case became `pytest.importorskip`, which skips the
#: module instead of erroring the whole directory's collection. Kept as the
#: same explicit escape hatch `_GDAL_ALLOWED` is, and policed the same way --
#: an entry that stops being needed fails the test below.
_SDK_IMPORT_ALLOWED: frozenset[str] = frozenset()


def _module_scope_sdk_imports(path: Path) -> list[tuple[int, str]]:
    """Return `(line, root)` for each unguarded module-scope optional-SDK import.

    An import inside a function, under `if TYPE_CHECKING:`, or in a
    `try: ... except ImportError:` is already soft and does not count.
    """
    tree = ast.parse(_source_text(path))
    soft: set[int] = set()
    for node in ast.walk(tree):
        deferred = (
            isinstance(node, ast.Try)
            and any(_handles_import_error(h) for h in node.handlers)
        ) or (isinstance(node, ast.If) and _is_type_checking(node.test))
        if deferred or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            soft.update(
                line
                for child in ast.walk(node)
                if (line := getattr(child, "lineno", None)) is not None
            )
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if getattr(node, "lineno", None) in soft:
            continue
        if isinstance(node, ast.Import):
            roots = [alias.name.split(".")[0] for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            roots = [(node.module or "").split(".")[0]] if node.level == 0 else []
        else:
            continue
        found.extend((node.lineno, root) for root in roots if root in _OPTIONAL_SDKS)
    return sorted(set(found))


def _handles_import_error(handler: ast.ExceptHandler) -> bool:
    """Return whether an `except` clause catches `ImportError`/`ModuleNotFoundError`."""
    names = {"ImportError", "ModuleNotFoundError", "Exception"}
    node = handler.type
    if node is None:
        return True
    if isinstance(node, ast.Name):
        return node.id in names
    if isinstance(node, ast.Tuple):
        return any(isinstance(e, ast.Name) and e.id in names for e in node.elts)
    return False


def _is_type_checking(node: ast.AST) -> bool:
    """Return whether an `if` test is the `TYPE_CHECKING` guard."""
    return (isinstance(node, ast.Name) and node.id == "TYPE_CHECKING") or (
        isinstance(node, ast.Attribute) and node.attr == "TYPE_CHECKING"
    )


class TestOptionalSdkAbsenceIsASkip:
    """A missing extra skips the module; it never errors the whole directory."""

    @pytest.mark.parametrize("path", _TEST_MODULES, ids=_TEST_IDS)
    def test_no_hard_sdk_import_at_module_scope(self, path):
        """`pytest.importorskip`, a `sys.modules` fake, or a function-local import."""
        rel = str(path.relative_to(_ROOT)).replace("\\", "/")
        if rel in _SDK_IMPORT_ALLOWED:
            pytest.skip(f"{rel} is an explicit allowance")
        offenders = _module_scope_sdk_imports(path)
        assert not offenders, (
            f"{path.name} imports optional SDK(s) at module scope "
            f"{[f'line {line}: {root}' for line, root in offenders]}. A missing extra "
            "then interrupts collection for the whole directory instead of skipping "
            "one module -- which is what any environment narrower than `extras: all` "
            "gets. Use "
            "`pytest.importorskip(\"<sdk>\")`"
        )

    def test_the_allowances_are_still_used(self):
        """An allowance that no longer applies is a false claim; drop it."""
        stale = [
            rel
            for rel in _SDK_IMPORT_ALLOWED
            if not _module_scope_sdk_imports(_ROOT / rel)
        ]
        assert not stale, f"_SDK_IMPORT_ALLOWED entries no longer needed: {stale}"

    def test_a_guarded_import_is_not_an_offender(self):
        """The soft forms the policy allows do not trip the rule."""
        tree = ast.parse(
            "try:\n    import boto3\nexcept ImportError:\n    boto3 = None\n"
        )
        node = next(n for n in ast.walk(tree) if isinstance(n, ast.Try))
        assert _handles_import_error(node.handlers[0])


#: The provider subpackages. Core is released independently of all five, so a
#: core test that imports one has an undeclared dependency on it.
_PROVIDER_PACKAGES: frozenset[str] = frozenset(
    path.name
    for pattern in ("libs/providers/*/src/earthlens/*",)
    for path in _ROOT.glob(pattern)
    if path.is_dir() and not path.name.startswith(("_", "."))
)

#: Core tests allowed to reach a provider's *private* module, each with the
#: reason. Same shape and the same self-policing as `_GDAL_ALLOWED`: an entry
#: that stops being needed fails the test below.
_CORE_PRIVATE_PROVIDER_ALLOWED: dict[str, str] = {
    # These two drive a *core CLI* branch (`datasets refresh --tiles`, the
    # `--live` validator's error path) and the only way in is to monkeypatch
    # the helper the CLI calls. Moving them to the land tests would make a
    # provider's suite responsible for core's CLI, which is worse. They are
    # soft imports, so a core-only environment skips them.
    "libs/core/tests/cli/test_datasets.py": "monkeypatches ghsl/gee helpers to drive core CLI branches",
    "libs/core/tests/cli/test_validate.py": "monkeypatches ghsl_url to drive the core --live validator",
}


def _core_test_modules() -> list[Path]:
    """Return every test module under `libs/core/tests`."""
    return sorted(
        path
        for path in _ROOT.glob("libs/core/tests/**/*.py")
        if not _EXCLUDED_DIRS.intersection(path.parts)
    )


_CORE_TESTS = _core_test_modules()
_CORE_IDS = [str(p.relative_to(_ROOT)).replace("\\", "/") for p in _CORE_TESTS]


def _provider_imports(path: Path) -> list[tuple[int, str, bool, bool]]:
    """Return `(line, module, is_private, is_soft)` per provider import.

    Three spellings count, at any depth — a function-local import is still a
    dependency, it just fails later:

    * `import earthlens.<provider>...`
    * `from earthlens.<provider> import ...`
    * `pytest.importorskip("earthlens.<provider>...")`, which is *soft* (the
      point of this rule) but still names the module, so the private-module
      rule below can see it.
    """
    found: list[tuple[int, str, bool, bool]] = []
    for node in ast.walk(ast.parse(_source_text(path))):
        soft = False
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            modules = [node.module or ""]
        elif (
            isinstance(node, ast.Call)
            and _dotted(node.func).endswith("importorskip")
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            modules = [node.args[0].value]
            soft = True
        else:
            continue
        for module in modules:
            parts = module.split(".")
            if len(parts) < 2 or parts[0] != "earthlens":
                continue
            if parts[1] not in _PROVIDER_PACKAGES:
                continue
            private = any(part.startswith("_") for part in parts[2:])
            found.append((node.lineno, module, private, soft))
    return found


def _is_soft_import(path: Path, lineno: int) -> bool:
    """Return whether the import at `lineno` is guarded (importorskip / try)."""
    text = _source_text(path)
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, ast.Try) and any(
            _handles_import_error(handler) for handler in node.handlers
        ):
            if any(
                getattr(child, "lineno", None) == lineno for child in ast.walk(node)
            ):
                return True
    return False


class TestCoreTestsDoNotDependOnProviders:
    """Core is released on its own, so its tests must run without the providers."""

    @pytest.mark.parametrize("path", _CORE_TESTS, ids=_CORE_IDS)
    def test_provider_imports_are_soft(self, path):
        """A provider import in a core test is `importorskip`, not a hard import."""
        offenders = [
            f"line {line}: {module}"
            for line, module, _private, soft in _provider_imports(path)
            if not soft and not _is_soft_import(path, line)
        ]
        assert not offenders, (
            f"{path.name} hard-imports provider package(s) {offenders}. core is "
            "released independently of all five providers, so `cd libs/core && "
            'pytest` must skip these rather than error: use '
            '`pytest.importorskip("earthlens.<provider>")`'
        )

    @pytest.mark.parametrize("path", _CORE_TESTS, ids=_CORE_IDS)
    def test_no_private_provider_modules(self, path):
        """Core never reaches into a provider's underscore-private modules."""
        rel = str(path.relative_to(_ROOT)).replace("\\", "/")
        offenders = [
            f"line {line}: {module}"
            for line, module, private, _soft in _provider_imports(path)
            if private
        ]
        if rel in _CORE_PRIVATE_PROVIDER_ALLOWED:
            assert offenders, (
                f"{rel} is in _CORE_PRIVATE_PROVIDER_ALLOWED "
                f"({_CORE_PRIVATE_PROVIDER_ALLOWED[rel]!r}) but no longer imports a "
                "private provider module -- drop the allowance"
            )
            return
        assert not offenders, (
            f"{path.name} imports private provider module(s) {offenders}. This is "
            "the reverse of TestNoPrivateCoreImports: the provider owns that name "
            "and may rename it in any release. Assert the promise from the "
            "provider's own tests, or add an entry to "
            "_CORE_PRIVATE_PROVIDER_ALLOWED with the reason"
        )

    def test_the_provider_list_was_discovered(self):
        """The rule is only meaningful if the provider packages were found."""
        assert len(_PROVIDER_PACKAGES) > 40, (
            f"expected the 60-odd provider subpackages, found {len(_PROVIDER_PACKAGES)}"
        )


#: The part of the S3 surface that is unmistakably S3 and unmistakably drifts:
#: the listing contract, with its `Delimiter` / `CommonPrefixes` branch and its
#: pagination envelope. A class re-implementing it is standing in for botocore,
#: which `earthlens.testing.s3_emulator` does with a real S3 instead.
#:
#: Deliberately excludes `get_object` / `download_file` / `head_object`: other
#: SDK doubles define those names, and a stub that overrides only one of them
#: to raise is injecting a transport failure, which is not a bucket state the
#: emulator can hold.
_S3_CLIENT_METHODS = frozenset({"list_objects_v2", "get_paginator"})

#: Test modules still allowed to define an S3 client double, each with the
#: reason the emulator cannot serve that case. Anything else is a regression.
_S3_DOUBLE_ALLOWED: dict[str, str] = {
    # Unit-tests the pagination helper itself by driving continuation tokens
    # directly; the emulator only paginates past a thousand keys.
    "libs/providers/atmosphere/tests/goes/conftest.py": "drives continuation tokens",
    # Three tests assert what the SDK was *called with* (`downloaded`,
    # `extra_args`) and one injects a mid-transfer failure. A call log is the
    # double's job, and a transport error is not a bucket state.
    "libs/providers/atmosphere/tests/s3/conftest.py": "asserts call shape",
    # Asserts the helper requests the *second* page — the emulator paginates
    # faithfully, but only past a thousand keys, so forcing the branch there
    # would mean seeding a thousand objects to test one `if`.
    "libs/providers/atmosphere/tests/goes/test_helpers.py": "drives a second page",
    # Same: proves the station walk follows `IsTruncated` across two pages.
    "libs/providers/atmosphere/tests/radar/test_cli.py": "drives a second page",
}


def _s3_doubles(path: Path) -> list[str]:
    """Return the names of classes in `path` that stand in for an S3 client."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):  # pragma: no cover - unreadable test module
        return []
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        methods = {
            child.name
            for child in node.body
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        if methods & _S3_CLIENT_METHODS:
            found.append(node.name)
    return found


class TestBucketTestsUseTheEmulator:
    """A bucket backend is tested against S3's semantics, not a re-implementation."""

    @pytest.mark.parametrize("path", _TEST_MODULES, ids=_TEST_IDS)
    def test_no_new_s3_client_double(self, path):
        """A hand-written S3 client belongs in the allow-list or nowhere."""
        relative = path.relative_to(_ROOT).as_posix()
        doubles = _s3_doubles(path)
        if relative in _S3_DOUBLE_ALLOWED:
            return
        assert not doubles, (
            f"{relative} defines {doubles}, standing in for an S3 client. "
            "Use the `s3_emulator` fixture from `earthlens.testing`, which runs "
            "a real S3 in-process, so the error shapes, the pagination envelope "
            "and the streaming body are S3's rather than the double's. If the "
            "case genuinely cannot be expressed against a real bucket, add the "
            "file to `_S3_DOUBLE_ALLOWED` with the reason"
        )

    @pytest.mark.parametrize("relative", sorted(_S3_DOUBLE_ALLOWED))
    def test_the_allowance_is_still_used(self, relative):
        """An allowance that stopped being used is a false claim; delete it."""
        path = _ROOT / relative
        assert path.exists(), f"{relative} is gone; drop its _S3_DOUBLE_ALLOWED entry"
        assert _s3_doubles(path), (
            f"{relative} no longer defines an S3 client double "
            f"({_S3_DOUBLE_ALLOWED[relative]}); drop its _S3_DOUBLE_ALLOWED entry"
        )


#: Packages that must never be reachable from an `import earthlens.*` — the
#: rendering stack earthlens delegates to rather than depends on. Each is
#: declared as an optional extra and imported inside the one method that needs
#: it, so a bare install pulls no plotting stack at all.
_RENDERER_MODULES = ("digitalearth", "cleopatra", "matplotlib")

#: The earthlens modules a renderer could plausibly leak into, including the
#: visualization package itself — whose whole point is that it resolves style
#: hints and Earth Engine preview URLs without importing a renderer.
_RENDERER_FREE_IMPORTS = (
    "earthlens.core",
    "earthlens.gee",
    "earthlens.gee.viz",
    "earthlens.gee.viz.facade",
)


class TestRenderingStaysOptional:
    """earthlens owns no plotting layer, and importing it must not load one.

    The `viz` extra pulls digitalearth, which renders through cleopatra and
    matplotlib. Those are heavy, and they are the layer earthlens delegates
    to — so the import has to stay inside the `Visualizer` method that needs
    it. A module-scope `import digitalearth` would be invisible in review and
    would quietly make a bare install carry the whole plotting stack.
    """

    @pytest.mark.parametrize("module", _RENDERER_FREE_IMPORTS)
    def test_importing_earthlens_does_not_import_a_renderer(self, module):
        """A fresh interpreter importing earthlens loads no rendering stack."""
        banned = ", ".join(repr(m) for m in _RENDERER_MODULES)
        code = (
            f"import importlib, sys; importlib.import_module({module!r}); "
            f"print([m for m in ({banned},) if m in sys.modules])"
        )
        completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [sys.executable, "-I", "-c", code],
            capture_output=True,
            text=True,
            check=False,
        )
        assert completed.returncode == 0, completed.stderr
        assert completed.stdout.strip() == "[]", (
            f"importing {module} pulled in {completed.stdout.strip()}. "
            "earthlens renders nothing itself: digitalearth must be imported "
            "inside the `Visualizer` method that needs it, so a bare install "
            "carries no plotting stack"
        )

    def test_the_viz_extra_is_declared(self):
        """The dependency the lazy import needs must be a declared extra."""
        text = (_ROOT / "libs" / "providers" / "imagery" / "pyproject.toml").read_text(
            encoding="utf-8"
        )
        assert "\nviz = [" in text, (
            "earthlens-imagery must declare a `viz` extra; a package the code "
            "imports is never allowed to arrive transitively"
        )
        assert "digitalearth" in text

    def test_no_shipped_module_imports_a_renderer_at_module_scope(self):
        """The rule the lazy import exists for, over the shipped package only.

        Scoped to `libs/*/src/earthlens/**.py` deliberately. The example
        notebooks may import matplotlib at the top — they are allowed it for
        figure/axes **layout**, which pyramids then draws into — and the test
        modules fake renderers on purpose. Neither ships in a wheel, so
        neither can make a bare install carry the plotting stack.
        """
        shipped = [
            path
            for path in _earthlens_sources()
            if path.suffix == ".py" and "src" in path.parts and "libs" in path.parts
        ]
        assert shipped, "no shipped sources found; the path filter is wrong"
        offenders: list[str] = []
        for path in shipped:
            tree = ast.parse(_source_text(path))
            scopes = _enclosing_functions(tree)
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif (
                    isinstance(node, ast.ImportFrom) and node.module and not node.level
                ):
                    names = [node.module]
                for name in names:
                    root = name.split(".")[0]
                    if root in _RENDERER_MODULES and scopes.get(id(node)) is None:
                        relative = path.relative_to(_ROOT).as_posix()
                        offenders.append(f"{relative}:{node.lineno} imports {name}")
        assert not offenders, (
            "a renderer is imported at module scope: "
            + "; ".join(offenders)
            + ". Move it inside the function that needs it, so importing "
            "earthlens stays free of the plotting stack"
        )


def _load_workflow(name: str) -> dict:
    """Parse a workflow file, mapping PyYAML's truthy `on:` key back to the string `on`."""
    data = yaml.safe_load((_WORKFLOWS / name).read_text(encoding="utf-8"))
    if True in data and "on" not in data:
        data["on"] = data.pop(True)
    return data


def _step_using(job: dict, uses_prefix: str) -> dict:
    """Return the first step of a job whose `uses:` begins with the given prefix."""
    result: dict = {}
    for step in job.get("steps", []):
        if not result and str(step.get("uses", "")).startswith(uses_prefix):
            result = step
    return result


def _step_named(job: dict, name_prefix: str) -> dict:
    """Return the first step of a job whose `name:` begins with the given prefix."""
    result: dict = {}
    for step in job.get("steps", []):
        if not result and str(step.get("name", "")).startswith(name_prefix):
            result = step
    return result


class TestReleaseWorkflows:
    """Guard the github-release -> pypi-release contract (serapeum-org/earthlens#1440).

    The release chain hands the bumped commit across the workflow_run boundary as the
    `release-ref` artifact; a one-sided rename or a slip back to releasing on main is the
    kind of regression no single-file review catches, so pin the cross-file invariants.
    """

    def test_release_is_not_cut_on_main_by_default(self):
        """An empty release-branch auto-creates a branch; main is refused, never the default."""
        workflow = _load_workflow("github-release.yml")
        inputs = workflow["on"]["workflow_dispatch"]["inputs"]
        assert inputs["release-branch"]["default"] == "", (
            "release-branch defaulting to a non-empty value re-arms releasing in place; "
            "it must be empty so prepare auto-creates a release branch"
        )
        text = (_WORKFLOWS / "github-release.yml").read_text(encoding="utf-8")
        assert "Cannot release on 'main'" in text, "the refuse-main guard is gone"

    def test_release_ref_artifact_name_agrees(self):
        """The hand-off only works if producer and consumer name the same artifact and file."""
        producer = _load_workflow("github-release.yml")
        consumer = _load_workflow("pypi-release.yml")
        upload = _step_using(producer["jobs"]["release"], "actions/upload-artifact")
        download = _step_using(consumer["jobs"]["resolve"], "actions/download-artifact")
        assert upload["with"]["name"] == download["with"]["name"] == "release-ref", (
            "upload and download must name the same artifact or every release publishes nothing"
        )
        assert "release-ref.txt" in upload["with"]["path"]
        assert "release-ref.txt" in (_WORKFLOWS / "pypi-release.yml").read_text(
            encoding="utf-8"
        )

    def test_publish_checks_out_the_resolved_commit(self):
        """Publish checks out resolve's recorded SHA, not the dispatched head_branch."""
        consumer = _load_workflow("pypi-release.yml")
        publish = consumer["jobs"]["publish"]
        checkout = _step_using(publish, "actions/checkout")
        # The resolved-ref checkout is the whole point: it pins the bumped commit, never the
        # dispatched head_branch that the old publish step used.
        assert checkout["with"]["ref"] == "${{ needs.resolve.outputs.ref }}"
        # Tolerate both `needs: resolve` (str) and `needs: [resolve]` (list) -- the invariant is the
        # dependency, not the YAML shape, so the list form must not flip this red for no behavioural reason.
        needs = publish["needs"]
        assert "resolve" in ([needs] if isinstance(needs, str) else needs)

    def test_publish_is_fork_guarded_on_the_privileged_job(self):
        """The identity fork guard sits on both resolve and the privileged publish checkout."""
        consumer = _load_workflow("pypi-release.yml")
        resolve = consumer["jobs"]["resolve"]
        publish = consumer["jobs"]["publish"]
        assert resolve["permissions"]["actions"] == "read"
        # Identity check, not `fork == false`: the latter is weaker (admits any non-fork, and GHA coerces a
        # null head_repository to pass) and trips CodeQL untrusted-checkout / Sonar S7631. The guard must be
        # on publish itself, the job that checks out workflow_run's ref while holding PYPI_PUBLISH.
        guard = "head_repository.full_name == github.repository"
        assert guard in resolve["if"]
        assert guard in publish["if"]

    def test_wheel_test_accepts_a_branch_input(self):
        """The release flow forwards its branch, so wheel-test must expose that input."""
        wheel = _load_workflow("wheel-test.yml")
        assert "branch" in wheel["on"]["workflow_call"]["inputs"]
        assert "branch" in wheel["on"]["workflow_dispatch"]["inputs"]
        release = _load_workflow("github-release.yml")
        assert release["jobs"]["wheel-test"]["with"]["branch"] == (
            "${{ needs.prepare.outputs.branch }}"
        )

    def test_pr_open_failure_is_surfaced_not_swallowed(self):
        """A failed `gh pr create` must be loud, not silently swallowed by continue-on-error.

        0.38.0 shipped to PyPI while main stayed unbumped with no PR because the create ran
        bare under `set -e` with `continue-on-error: true`: a transient GraphQL 5xx aborted the
        step with no annotation and took the job green. The step stays non-blocking (so the
        already-earned publish is not held up), but on failure it must retry and then emit an
        error annotation + job-summary note rather than vanish.
        """
        release = _load_workflow("github-release.yml")
        step = _step_named(release["jobs"]["release"], "Open the release PR")
        assert step, "the release job lost its Open-the-release-PR step"
        # Intentional non-blocking: failing here would block a publish whose tag/release/artifact
        # are already done. That is exactly why the failure must be surfaced some other way.
        assert step.get("continue-on-error") is True, (
            "the PR-open step must stay continue-on-error so a dropped PR does not block the publish"
        )
        script = step["run"]
        assert "gh pr create" in script, "the step no longer opens the release PR"
        # The revert this guards against: a bare `gh pr create` whose failure dies silently. The fix
        # surfaces it — an ::error:: annotation and a job-summary note — so it cannot go unnoticed again.
        assert "::error::" in script, (
            "a failed `gh pr create` must emit an ::error:: annotation, not abort the step silently"
        )
        assert "GITHUB_STEP_SUMMARY" in script, (
            "a failed `gh pr create` must record a job-summary note so the dropped PR is visible"
        )


#: A `pyramids-core` lower-bound pin, optionally extra-qualified, capturing the
#: floor version — e.g. `pyramids-core[viz] >=0.91.0` captures `0.91.0`.
_PYRAMIDS_CORE_PIN = re.compile(
    r"pyramids-core(?:\[[a-z,]+\])?\s*>=\s*([0-9]+(?:\.[0-9]+)+)"
)

#: A `pyramids-lazy` lower-bound pin, optionally extra-qualified, capturing the
#: floor version, e.g. `pyramids-lazy >=0.7.4` captures `0.7.4`.
_PYRAMIDS_LAZY_PIN = re.compile(
    r"pyramids-lazy(?:\[[a-z,]+\])?\s*>=\s*([0-9]+(?:\.[0-9]+)+)"
)


def _distribution_pins(pattern: re.Pattern[str]) -> dict[str, set[str]]:
    """Return the floor each workspace pyproject pins for `pattern`, keyed by file.

    Reads every `pyproject.toml` (root plus each member) through `tomllib` and
    scans the real requirement strings in `dependencies`, every
    `optional-dependencies` group and every `dependency-groups` group -- never
    the raw text, so a floor named in a prose comment is not mistaken for a pin.
    """
    pyprojects = [
        _ROOT / "pyproject.toml",
        *sorted(_ROOT.glob("libs/*/pyproject.toml")),
        *sorted(_ROOT.glob("libs/providers/*/pyproject.toml")),
    ]
    pins: dict[str, set[str]] = {}
    for path in pyprojects:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        project = data.get("project", {})
        reqs: list[str] = list(project.get("dependencies", []))
        for group in project.get("optional-dependencies", {}).values():
            reqs.extend(req for req in group if isinstance(req, str))
        for group in data.get("dependency-groups", {}).values():
            reqs.extend(req for req in group if isinstance(req, str))
        floors = {match.group(1) for req in reqs if (match := pattern.search(req))}
        if floors:
            pins[str(path.relative_to(_ROOT))] = floors
    return pins


def _pyramids_core_pins() -> dict[str, set[str]]:
    """Return the pyramids-core floor each workspace pyproject pins, keyed by file."""
    return _distribution_pins(_PYRAMIDS_CORE_PIN)


class TestPyramidsCorePinsShareOneFloor:
    """pyramids-core is pinned to a single floor across the whole workspace.

    It is bumped as a family; an extra left behind (the `[stac]` / `[parquet]`
    lag #1466 fixed) still resolves but drops the declared minimum below the
    version the code was exercised against, so a lean install can pull an
    untested pyramids-core.
    """

    def test_every_pyramids_core_pin_shares_one_floor(self):
        """All pyramids-core pins across the workspace name the same lower bound."""
        pins = _pyramids_core_pins()
        distinct = {floor for floors in pins.values() for floor in floors}
        assert len(distinct) == 1, f"pyramids-core floors disagree: {pins}"


class TestPyramidsLazyPinsShareOneFloor:
    """pyramids-lazy is pinned to a single floor across the whole workspace.

    Four provider extras (`nwp`, `earthdata`, `eedai`, `worldpop`) each declare it
    for the composite / zarr paths they route through pyramids-core's lazy
    backend. Bumping some but not all drops the declared minimum below the version
    those paths were exercised against, so a lean install can pull an untested
    pyramids-lazy backend.
    """

    def test_every_pyramids_lazy_pin_shares_one_floor(self):
        """All pyramids-lazy pins across the workspace name the same lower bound."""
        pins = _distribution_pins(_PYRAMIDS_LAZY_PIN)
        distinct = {floor for floors in pins.values() for floor in floors}
        assert len(distinct) == 1, f"pyramids-lazy floors disagree: {pins}"


#: Axes methods that draw data. Each has a cleopatra glyph the examples use instead.
_RAW_RENDER_METHODS = frozenset(
    "bar barh hexbin hist imshow line loglog plot scatter semilogx semilogy".split()
)

#: `kind=` values only pandas takes; `Dataset.plot` has a `kind=` of its own.
_PANDAS_KINDS = frozenset("area bar barh box density hexbin hist kde line pie".split())

#: What an axes object is called in the notebooks: `plt`, `ax`, `ax2`, `axes[0]`,
#: `ax_deaths`, `series_ax`, `glyph.ax`. A `.plot()` on anything else is a glyph, a dataset or a
#: feature collection drawing itself, which is the sanctioned route.
_AXES_NAME = re.compile(
    r"(?:.*\.)?(?:plt|(?:\w+_)?ax(?:es|is|s|t)?\d*(?:_\w+)?)(?:\[.*\])?"
)

#: Notebooks that may draw on a raw axes, and why no glyph can stand in.
_RAW_RENDER_ALLOWED = {
    "docs/examples/showcase/earthlens-satellites.ipynb": "3-D axes",
    "docs/examples/showcase/eclipse/eclipse_geometry_3d.ipynb": "3-D axes",
    "docs/examples/showcase/eclipse/solar_eclipse_2026_eumetsat_fci.ipynb": "schematic",
    "docs/examples/showcase/eclipse/solar_eclipse_2026_goes.ipynb": "schematic",
}


def _example_notebooks() -> list[Path]:
    """Every tracked notebook under `docs/examples/`."""
    return sorted(
        path
        for path in (_ROOT / "docs" / "examples").rglob("*.ipynb")
        if not _EXCLUDED_DIRS.intersection(path.parts)
    )


def _bare_environ_reads(source: str) -> list[int]:
    """Lines reading `os.environ[...]`, which raises `KeyError` when unset."""
    return [
        node.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Subscript)
        and isinstance(node.ctx, ast.Load)
        and ast.unparse(node.value) == "os.environ"
    ]


def _is_pandas_plot(call: ast.Call) -> bool:
    """Whether a `.plot(...)` call carries arguments only a pandas object takes."""
    keywords = {keyword.arg: keyword.value for keyword in call.keywords}
    kind = keywords.get("kind")
    return {"x", "y"} <= keywords.keys() or (
        isinstance(kind, ast.Constant) and kind.value in _PANDAS_KINDS
    )


def _raw_renders(source: str) -> list[int]:
    """Lines drawing data straight onto an axes, or through pandas.

    A bare `series.plot(ax=ax)` is not caught: nothing in the call tells it apart
    from the sanctioned `dataset.plot(ax=ax)`.
    """
    return [
        node.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in _RAW_RENDER_METHODS
        and (
            _AXES_NAME.fullmatch(ast.unparse(node.func.value))
            or ast.unparse(node.func.value).endswith(".plot")
            or (node.func.attr == "plot" and _is_pandas_plot(node))
        )
    ]


class TestExampleNotebookConventions:
    """The conventions `docs/contributing.md` sets for the example notebooks."""

    def _offenders(self, find) -> dict[str, list[int]]:
        """`{notebook: lines}` for every notebook `find` reports something in."""
        return {
            path.relative_to(_ROOT).as_posix(): lines
            for path in _example_notebooks()
            if (lines := find(_source_text(path)))
        }

    def test_credentials_are_read_with_get(self):
        """An unset credential must reach the backend, not raise `KeyError` in setup."""
        assert self._offenders(_bare_environ_reads) == {}, (
            "read a credential with os.environ.get(NAME): the backend then raises its "
            "own AuthenticationError naming the variable and where to get it"
        )

    def test_charts_are_drawn_by_glyphs(self):
        """Exactly the listed exceptions draw on a raw axes; the rest use cleopatra."""
        assert set(self._offenders(_raw_renders)) == set(_RAW_RENDER_ALLOWED)

    @pytest.mark.parametrize(
        ("source", "caught"),
        [
            ("ax.plot(x, y)", True),
            ("axes[0].bar(x, y)", True),
            ("plt.hist(x)", True),
            ("glyph.ax.plot(x, y)", True),
            ("series_ax.plot(x, y)", True),
            ("ax.semilogy(x, y)", True),
            ("counts.plot.bar(stacked=True)", True),
            ("counts.plot(kind='bar')", True),
            ("frame.plot(x='stage', y='discharge')", True),
            ("LineGlyph(x, y).line(ax=ax)", False),
            ("dataset.plot(ax=ax, kind='contourf')", False),
            ("ax.axhline(0)", False),
        ],
    )
    def test_the_render_rule_tells_an_axes_from_a_glyph(self, source, caught):
        """Raw axes calls are caught and the sanctioned routes are not."""
        assert bool(_raw_renders(source)) is caught
