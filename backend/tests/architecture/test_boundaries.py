"""Machine-enforced architecture boundary: the engine imports no transport, storage or adapter.

ADR-001 and plan section 4.1 state the rule this test enforces: `roleward.engine.*` is
transport-free and storage-free. It may import the standard library, pydantic and its own
`roleward.engine` modules — nothing else. It must not import a web framework (`fastapi`,
`starlette`, `uvicorn`), a database driver (`sqlite3`) or ORM (`sqlalchemy`, `alembic`), an HTTP
client (`httpx`, `requests`), a provider SDK (`openai`, `anthropic`), or any `roleward.adapters`,
`roleward.api` or `roleward.dev` module.

The scan is static: every `.py` file under `roleward/engine` is parsed with `ast`, so an import that
no test happens to exercise is still caught, and a conditional or `try`-guarded import is caught
too. Relative imports are resolved to absolute names first, so `from ...adapters import store` is
the same violation as `from roleward.adapters import store`.

Two properties matter as much as the rule itself. A violation names the file, the line, the module
and the offending statement, so a red build explains what to move. And the scan cannot pass
vacuously: if the engine directory is missing, empty or resolved to the wrong place, a separate test
fails instead of reporting a clean boundary over nothing.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Final

#: Backend root, resolved from this file so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: The tree the rule governs, and the only tree this module reads.
ENGINE_ROOT: Final[Path] = BACKEND_ROOT / "roleward" / "engine"

#: Package name of the scanned tree; used to turn a relative import into an absolute one.
ENGINE_PACKAGE: Final[str] = "roleward.engine"

#: Third-party top-level modules the engine must never import.
#:
#: The list is plan section 4.1's, plus the two storage libraries the backend pins: importing a
#: driver, an ORM or a migration tool from the engine is the same violation as importing `sqlite3`,
#: and naming them here keeps the rule about storage rather than about one package.
FORBIDDEN_TOP_LEVEL_MODULES: Final[frozenset[str]] = frozenset(
    {
        "fastapi",
        "starlette",
        "uvicorn",
        "sqlite3",
        "sqlalchemy",
        "alembic",
        "httpx",
        "requests",
        "openai",
        "anthropic",
    }
)

#: `roleward.*` prefixes the engine may import. Everything else under `roleward` is a violation.
ALLOWED_ROLEWARD_PREFIXES: Final[tuple[str, ...]] = ("roleward.engine",)

#: One file whose absence would mean the scan is looking in the wrong place.
EXPECTED_ENGINE_MODULE: Final[str] = "runtime/facade.py"


@dataclass(frozen=True, slots=True)
class EngineImport:
    """One absolute import name found in one engine module.

    Attributes:
        path: Absolute path of the file the import appears in.
        line: One-based line number of the import statement.
        statement: The import statement's own source text, stripped, for the failure message.
        target: Absolute dotted module name that is imported.
    """

    path: Path
    line: int
    statement: str
    target: str


def _package_name(path: Path) -> str:
    """Return the package one file's relative imports are resolved against.

    Args:
        path: Python file under `ENGINE_ROOT`.

    Returns:
        The dotted package name, for example `roleward.engine.runtime` for both
        `runtime/facade.py` and `runtime/__init__.py`: a module's package is its parent, and a
        package's own package is itself.
    """
    parts = list(path.relative_to(BACKEND_ROOT).with_suffix("").parts)
    # Dropping the last component covers both cases: `facade` is a module, `__init__` a package.
    return ".".join(parts[:-1])


def _resolve_relative(module: str | None, level: int, package: str) -> str:
    """Turn a relative import into the absolute module name it refers to.

    Args:
        module: The `module` part of a `from ... import` node, or `None` for `from . import x`.
        level: Number of leading dots; 0 means the import is already absolute.
        package: Package of the importing file, from `_package_name`.

    Returns:
        The absolute module name. A level that climbs past the top-level package yields an empty
        base, because such a statement cannot import anything at runtime and must not be reported as
        a leak.
    """
    if level == 0:
        return module or ""
    parts = package.split(".")
    keep = len(parts) - (level - 1)
    base = parts[:keep] if keep > 0 else []
    if module:
        base = [*base, *module.split(".")]
    return ".".join(base)


def _iter_imports(path: Path) -> Iterator[EngineImport]:
    """Yield every absolute import target of one engine module.

    A `from x import a, b` statement yields `x.a` and `x.b` as well as `x`, so both
    `from roleward.adapters import store` and `from roleward import adapters` are caught by the same
    check on complete dotted names.

    Args:
        path: Python file to parse.

    Yields:
        One `EngineImport` per imported absolute name, in source order.

    Raises:
        SyntaxError: If the file is not valid Python. That is a build failure in its own right, so
            it propagates rather than being skipped.
    """
    source = path.read_text(encoding="utf-8")
    lines = source.splitlines()
    package = _package_name(path)
    for node in ast.walk(ast.parse(source, filename=str(path))):
        if isinstance(node, ast.Import):
            statement = lines[node.lineno - 1].strip()
            for alias in node.names:
                yield EngineImport(path, node.lineno, statement, alias.name)
        elif isinstance(node, ast.ImportFrom):
            statement = lines[node.lineno - 1].strip()
            base = _resolve_relative(node.module, node.level, package)
            for alias in node.names:
                target = f"{base}.{alias.name}" if base else alias.name
                yield EngineImport(path, node.lineno, statement, target)


def _allowed_roleward(module: str) -> bool:
    """Report whether a `roleward.*` module is on the engine allowlist.

    Args:
        module: Absolute dotted module name.

    Returns:
        True when the name is `roleward.engine` or a module inside it. The comparison is made on dot
        boundaries, so a hypothetical `roleward.enginekit` would not be accepted.
    """
    return any(
        module == prefix or module.startswith(f"{prefix}.") for prefix in ALLOWED_ROLEWARD_PREFIXES
    )


def _violation_reason(target: str) -> str | None:
    """Explain why one absolute module name may not be imported from the engine.

    Args:
        target: Absolute dotted module name, or a single top-level name.

    Returns:
        A one-line reason, or `None` when the import is allowed. Standard-library and pydantic
        imports beyond the forbidden list are permitted because plan section 4.1 allows the standard
        library and pydantic; the forbidden list names the dependency classes that would destroy the
        boundary.
    """
    top_level = target.split(".", 1)[0]
    if top_level == "roleward":
        if _allowed_roleward(target):
            return None
        return (
            "only roleward.engine modules may be imported from the engine "
            f"(allowed prefixes: {', '.join(ALLOWED_ROLEWARD_PREFIXES)})"
        )
    if top_level in FORBIDDEN_TOP_LEVEL_MODULES:
        return (
            f"'{top_level}' is a transport, storage or provider dependency; the engine reaches "
            "adapters through ports instead"
        )
    return None


def _violations() -> tuple[str, ...]:
    """Scan the engine tree and describe every import that breaks the boundary.

    Returns:
        One multi-line report per violation, naming the file, the line, the statement, the module
        and the reason. Empty when the boundary holds.
    """
    reports: list[str] = []
    for path in sorted(ENGINE_ROOT.rglob("*.py")):
        for found in _iter_imports(path):
            reason = _violation_reason(found.target)
            if reason is None:
                continue
            location = found.path.relative_to(BACKEND_ROOT).as_posix()
            reports.append(
                f"{location}:{found.line} imports '{found.target}'\n"
                f"    statement: {found.statement}\n"
                f"    reason: {reason}"
            )
    return tuple(reports)


def test_the_engine_tree_is_scanned_and_not_empty() -> None:
    """The scan reads a non-empty engine tree, so a green boundary cannot be vacuous."""
    files = sorted(ENGINE_ROOT.rglob("*.py"))
    assert ENGINE_ROOT.is_dir(), f"engine root not found at {ENGINE_ROOT}"
    assert files, f"no Python files under {ENGINE_ROOT}; the boundary scan would prove nothing"
    assert (ENGINE_ROOT / EXPECTED_ENGINE_MODULE).is_file(), (
        f"{EXPECTED_ENGINE_MODULE} is missing from {ENGINE_ROOT}; "
        "the boundary scan is looking at the wrong tree"
    )


def test_the_engine_imports_nothing_outside_its_boundary() -> None:
    """No engine module imports a transport, storage, provider, adapter, API or dev module."""
    violations = _violations()
    assert not violations, (
        "the engine boundary is broken (ADR-001, plan section 4.1): roleward.engine may import "
        "only the standard library, pydantic and roleward.engine modules.\n\n"
        + "\n".join(violations)
    )
