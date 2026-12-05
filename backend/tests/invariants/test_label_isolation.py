"""Machine-checked label isolation between the runtime and the reviewer annotations.

Gold labels under `evaluations/annotations/` exist so reviewers can judge an assessment; they are
never an input to the engine. Plan section 10.1 makes that a gate rather than a promise, and this
module proves it three ways:

* no module under `backend/roleward/` builds a filesystem path into the annotations tree. The scan
  parses every runtime module and looks at path joins, filesystem calls and globs whose argument
  names the directory, not at the bare word: the fixture loader legitimately names `annotations` in
  the rejection rule it applies, and a scan that failed on that word could only be made green by
  deleting the rule;
* verifying and loading the real fixture tree opens no file under `evaluations/annotations/`. A
  CPython audit hook on `open` records a read however its path was built, and a positive control
  reads one real annotation file so the recorder cannot pass by seeing nothing;
* the loader still rejects an `annotations` manifest entry, here for D3's held-out scenario, and
  that scenario carries no labels at all: a held-out pairing exists without an adjudicated answer
  anywhere on the runtime path.

Nothing here reads annotation content except the positive control, which reads a file the assertions
above have already proved is outside the loader's reach.
"""

from __future__ import annotations

import ast
import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pytest

from roleward.dev import cli, fixtures
from roleward.dev.fixtures import FixtureError, check_fixtures, discover_scenarios, load_scenario

#: Backend root, resolved from this file so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: The runtime tree the source scan governs, and the only tree it reads.
ROLEWARD_ROOT: Final[Path] = BACKEND_ROOT / "roleward"

#: The reviewed fixture root and the gold-label tree inside it.
EVALUATIONS_ROOT: Final[Path] = fixtures.DEFAULT_EVALUATIONS_ROOT
ANNOTATIONS_ROOT: Final[Path] = EVALUATIONS_ROOT / fixtures.ANNOTATIONS_DIRECTORY

#: The directory component that marks a path as reviewer-only.
ANNOTATIONS_COMPONENT: Final[str] = fixtures.ANNOTATIONS_DIRECTORY

#: The one runtime module allowed to name the directory, because it is the module that rejects it.
LOADER_MODULE: Final[Path] = ROLEWARD_ROOT / "dev" / "fixtures.py"

#: D3's minimal held-out scenario, which deliberately carries no annotation directory.
HELD_OUT_SCENARIO_ID: Final[str] = "gameplay-01"

#: A shape-valid manifest entry; the loader must reject it before any such file could be read.
PLACEHOLDER_ENTRY: Final[dict[str, object]] = {"bytes": 0, "sha256": "0" * 64}

#: Call names that build or read a filesystem path, called either bare or as a method.
#:
#: The set is deliberately wider than the calls the runtime makes today: a `read_text`, an `iterdir`
#: or an `os.path.join` into the tree is the same violation as an `open`, and a scan that only knew
#: `open` would miss it.
FILESYSTEM_API_NAMES: Final[frozenset[str]] = frozenset(
    {
        "Path",
        "PurePath",
        "PosixPath",
        "WindowsPath",
        "glob",
        "iglob",
        "is_dir",
        "is_file",
        "iterdir",
        "join",
        "joinpath",
        "listdir",
        "open",
        "read_bytes",
        "read_text",
        "resolve",
        "rglob",
        "scandir",
        "walk",
    }
)

#: A temporary module shaped like the fixture loader's rejection rule: it names the directory.
#:
#: The scan must pass on this shape, because the alternative is a gate that can only be made green
#: by deleting the loader's rejection rule.
REJECTION_RULE_SOURCE: Final[str] = '''\
"""Synthetic module shaped like the fixture loader's rejection rule."""

from __future__ import annotations

ANNOTATIONS_DIRECTORY: str = "annotations"


def reject(entry: str) -> None:
    """Reject one manifest entry that names the annotations directory."""
    if ANNOTATIONS_DIRECTORY in entry.split("/"):
        raise ValueError(f"{entry!r} names the {ANNOTATIONS_DIRECTORY!r} directory")
'''


@dataclass(frozen=True, slots=True)
class AnnotationsPathUse:
    """One runtime expression that builds a filesystem path into the annotations tree.

    Attributes:
        module: Module the expression appears in.
        line: One-based line number, so the failure points at the expression.
        statement: The expression's own source text, normalised by `ast.unparse` and truncated, so a
            red build shows what to move without opening the file.
        reason: The rule that matched — a path join, or the filesystem call and the token it saw.
    """

    module: Path
    line: int
    statement: str
    reason: str


class OpenRecorder:
    """Record file opens that name the annotations tree while recording is switched on.

    CPython raises an `open` audit event for every `io.open`, which is the call behind `open`,
    `Path.read_bytes` and `Path.read_text`, so the recorder sees the read whatever route the path
    took. Recording is inert until `start()` and again after `stop()`, which is what keeps a
    session-wide hook from observing, or slowing, the rest of the suite.
    """

    def __init__(self) -> None:
        """Create an inert recorder with no recorded paths."""
        self.paths: list[str] = []
        self._active = False
        self._installed = False

    def install(self) -> OpenRecorder:
        """Install this recorder as an audit hook, at most once per process.

        Returns:
            This recorder, so a test can read the paths it collected. `sys.addaudithook` cannot be
            removed once installed, so the hook stays for the session and stays inert.
        """
        if not self._installed:
            sys.addaudithook(self._observe)
            self._installed = True
        return self

    def start(self) -> None:
        """Begin recording opens of paths that name the annotations tree."""
        self.paths.clear()
        self._active = True

    def stop(self) -> None:
        """Stop recording, leaving the collected paths for the test to inspect."""
        self._active = False

    def _observe(self, event: str, args: tuple[object, ...]) -> None:
        """Audit callback: remember an open whose path names the annotations directory.

        Args:
            event: Audit event name; only `open` is recorded.
            args: Event arguments. The first is the path as a `str` or `bytes`; anything else is
                ignored rather than coerced, because the hook must never raise into the audited
                call.
        """
        if not self._active or event != "open" or not args:
            return
        candidate = args[0]
        if isinstance(candidate, bytes):
            candidate = candidate.decode("utf-8", "replace")
        if isinstance(candidate, str) and ANNOTATIONS_COMPONENT in candidate.casefold():
            self.paths.append(candidate)


#: The one recorder for the session; a hook cannot be uninstalled, so there is exactly one.
RECORDER: Final[OpenRecorder] = OpenRecorder()


def _runtime_modules() -> tuple[Path, ...]:
    """List every runtime module the scan governs.

    Returns:
        Sorted `*.py` files under `backend/roleward/`, so a new module is scanned without being
        added to a list here.
    """
    return tuple(sorted(path for path in ROLEWARD_ROOT.rglob("*.py") if path.is_file()))


def _display(path: Path) -> str:
    """Render one path for a failure message, relative to the backend root when it is inside it.

    Args:
        path: Path to render.

    Returns:
        A POSIX-relative path for a runtime module, or the path itself when it lies elsewhere, as a
        temporary module written by the scanner tests does.
    """
    try:
        return path.relative_to(BACKEND_ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def _module_tree(module: Path) -> ast.Module:
    """Parse one runtime module into its syntax tree.

    Args:
        module: Python file to parse.

    Returns:
        The module's parsed tree.

    Raises:
        SyntaxError: If the file is not valid Python; that is a real failure, not a scan miss.
    """
    return ast.parse(module.read_text(encoding="utf-8"), filename=str(module))


def _annotations_token(node: ast.AST) -> str | None:
    """Return the token in one expression that names the annotations directory, or `None`.

    Args:
        node: Expression to inspect, for example a path operand or a call argument.

    Returns:
        The first string literal or identifier naming the directory, rendered for a failure
        message. Only expressions are searched, so a `from __future__ import annotations` import and
        every prose docstring are outside the scan by construction.
    """
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            if ANNOTATIONS_COMPONENT in child.value.casefold():
                return repr(child.value)
        if isinstance(child, ast.Name) and ANNOTATIONS_COMPONENT in child.id.casefold():
            return child.id
        if isinstance(child, ast.Attribute) and ANNOTATIONS_COMPONENT in child.attr.casefold():
            return child.attr
    return None


def _filesystem_call_violation(node: ast.Call) -> str | None:
    """Return why one call builds a filesystem path into the annotations tree, or `None`.

    Args:
        node: Call expression to inspect.

    Returns:
        A description naming the call and the token that names the directory, when the call is one
        of the filesystem APIs and one of its arguments, keywords or receiver names the tree.
    """
    function = node.func
    if isinstance(function, ast.Name):
        name = function.id
        receiver: ast.expr | None = None
    elif isinstance(function, ast.Attribute):
        name = function.attr
        receiver = function.value
    else:
        return None
    if name not in FILESYSTEM_API_NAMES:
        return None
    arguments = [*node.args, *(keyword.value for keyword in node.keywords)]
    if receiver is not None:
        arguments.append(receiver)
    for argument in arguments:
        token = _annotations_token(argument)
        if token is not None:
            return f"{name}() builds a path from {token}"
    return None


def _annotations_path_uses(source: Path) -> tuple[AnnotationsPathUse, ...]:
    """Find every filesystem path into the annotations tree in one module.

    Args:
        source: Runtime module to scan.

    Returns:
        The violations found, ordered by line. A path join is a violation when either operand names
        the directory; a call is a violation when a filesystem API receives such an operand.
    """
    uses: list[AnnotationsPathUse] = []
    tree = _module_tree(source)
    for node in ast.walk(tree):
        reason: str | None = None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            token = _annotations_token(node.left) or _annotations_token(node.right)
            if token is not None:
                reason = f"path join with {token}"
        elif isinstance(node, ast.Call):
            reason = _filesystem_call_violation(node)
        if reason is not None:
            line = getattr(node, "lineno", 0)
            uses.append(
                AnnotationsPathUse(
                    module=source,
                    line=line,
                    statement=ast.unparse(node)[:120],
                    reason=reason,
                )
            )
    return tuple(sorted(uses, key=lambda use: (use.line, use.reason)))


def _docstring_nodes(tree: ast.Module) -> frozenset[int]:
    """Return the identity of every string statement in one module.

    Args:
        tree: Parsed module.

    Returns:
        The `id` of each string constant used as a bare expression statement, which is how a module,
        class or function docstring is parsed. A scan ignores those, so prose that names the
        annotations tree stays prose instead of being reported as a path.
    """
    return frozenset(
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    )


def _module_annotations_tokens(module: Path) -> tuple[str, ...]:
    """Return every token in one module that names the annotations directory.

    Args:
        module: Runtime module to scan.

    Returns:
        Sorted, unique tokens: string literals that contain the directory component, and identifiers
        or attribute names that contain it. Docstrings are excluded, because prose is not a path.
        Used to prove the scan is looking at the real tree and that the only reference is the
        loader's rejection rule.
    """
    tree = _module_tree(module)
    docstrings = _docstring_nodes(tree)
    tokens: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in docstrings and ANNOTATIONS_COMPONENT in node.value.casefold():
                tokens.add(repr(node.value))
        elif isinstance(node, ast.Name) and ANNOTATIONS_COMPONENT in node.id.casefold():
            tokens.add(node.id)
        elif isinstance(node, ast.Attribute) and ANNOTATIONS_COMPONENT in node.attr.casefold():
            tokens.add(node.attr)
    return tuple(sorted(tokens))


def _scenario_copy(root: Path) -> Path:
    """Copy one real scenario into a temporary evaluations root.

    Args:
        root: Temporary evaluations root to write into.

    Returns:
        The copied scenario directory, with its manifest still matching its files, so a test can
        edit only the manifest and leave the frozen content intact.
    """
    source = EVALUATIONS_ROOT / fixtures.SCENARIOS_DIRECTORY / HELD_OUT_SCENARIO_ID
    directory = root / fixtures.SCENARIOS_DIRECTORY / HELD_OUT_SCENARIO_ID
    shutil.copytree(source, directory)
    return directory


def test_no_runtime_module_builds_an_annotations_path() -> None:
    """No runtime module joins, opens or globs a path into the annotations tree."""
    violations = [use for module in _runtime_modules() for use in _annotations_path_uses(module)]

    assert violations == [], (
        "runtime code must not build a path into the annotations tree: "
        + "; ".join(
            f"{_display(use.module)}:{use.line} {use.reason} ({use.statement})"
            for use in violations
        )
    )


def test_the_only_runtime_reference_to_annotations_is_the_loader_rejection() -> None:
    """The scan reads the real tree, and the loader's rejection rule is the only reference."""
    modules = _runtime_modules()

    assert modules, "the scan must read the runtime tree, not an empty directory"
    assert LOADER_MODULE in modules, "the fixture loader must be inside the scanned tree"
    referencing = {
        module.relative_to(BACKEND_ROOT): _module_annotations_tokens(module) for module in modules
    }
    referencing = {module: tokens for module, tokens in referencing.items() if tokens}
    assert set(referencing) == {LOADER_MODULE.relative_to(BACKEND_ROOT)}, (
        "only the fixture loader may name the annotations directory: "
        f"{sorted(str(module) for module in referencing)}"
    )
    tokens = referencing[LOADER_MODULE.relative_to(BACKEND_ROOT)]
    assert repr(ANNOTATIONS_COMPONENT) in tokens
    assert "ANNOTATIONS_DIRECTORY" in tokens


def test_checking_the_real_fixture_tree_opens_no_annotations_file() -> None:
    """Verifying, loading and listing every real scenario reads no file under annotations/."""
    recorder = RECORDER.install()
    recorder.start()
    try:
        outcome = check_fixtures()
        loaded = tuple(
            load_scenario(scenario_id).scenario_id for scenario_id in discover_scenarios()
        )
        exit_code = cli.main(["check-fixtures"])
    finally:
        recorder.stop()

    assert outcome.scenarios == 3
    assert outcome.problems == ()
    assert loaded == ("backend-01", HELD_OUT_SCENARIO_ID, "i2-i4")
    assert exit_code == 0
    assert recorder.paths == [], f"the fixture path opened annotation files: {recorder.paths}"


def test_the_open_recorder_sees_a_real_annotation_read() -> None:
    """The recorder is not vacuous: it records a read of a real annotation file."""
    annotation_file = ANNOTATIONS_ROOT / "backend-01" / "requirements.json"
    recorder = RECORDER.install()
    recorder.start()
    try:
        content = annotation_file.read_bytes()
    finally:
        recorder.stop()

    assert content, "the golden scenario must carry a non-empty requirements annotation"
    assert recorder.paths == [str(annotation_file)]


def test_loader_rejects_an_annotations_entry_for_the_heldout_scenario(tmp_path: Path) -> None:
    """A manifest entry naming annotations fails before the held-out content is read."""
    directory = _scenario_copy(tmp_path / "evaluations")
    manifest_path = directory / fixtures.MANIFEST_FILENAME
    document = json.loads(manifest_path.read_text(encoding="utf-8"))
    entry = f"{fixtures.ANNOTATIONS_DIRECTORY}/{HELD_OUT_SCENARIO_ID}/requirements.json"
    document["files"][entry] = PLACEHOLDER_ENTRY
    manifest_path.write_bytes(
        (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")
    )

    with pytest.raises(FixtureError, match="annotations") as caught:
        load_scenario(HELD_OUT_SCENARIO_ID, root=tmp_path / "evaluations")

    assert "gold labels are never loaded" in str(caught.value)


def test_the_heldout_scenario_carries_no_reviewer_labels() -> None:
    """The minimal held-out scenario loads and has no annotation directory of its own."""
    scenario = load_scenario(HELD_OUT_SCENARIO_ID)

    assert scenario.scenario_id == HELD_OUT_SCENARIO_ID
    assert scenario.job_text is not None
    assert scenario.candidate_text is not None
    assert scenario.constraints is not None
    assert not (ANNOTATIONS_ROOT / HELD_OUT_SCENARIO_ID).exists(), (
        "the held-out scenario is deliberately unlabelled; labels for it are a deliberate change"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('root / "annotations" / "requirements.json"\n', "path join"),
        ('open("evaluations/annotations/backend-01/requirements.json").read()\n', "open()"),
        (
            'ANNOTATIONS_DIRECTORY = "annotations"\n'
            'paths = tuple(root.glob(f"{ANNOTATIONS_DIRECTORY}/**"))\n',
            "glob()",
        ),
        ('paths = tuple(root.rglob("annotations/**"))\n', "rglob()"),
    ],
)
def test_the_scan_detects_a_path_join_an_open_and_a_glob(
    tmp_path: Path, source: str, expected: str
) -> None:
    """The scan fails on each way a runtime module could reach the annotations tree."""
    module = tmp_path / "offending.py"
    module.write_text(source, encoding="utf-8")

    violations = _annotations_path_uses(module)

    assert violations, f"the scan missed {source.strip()!r}"
    assert any(expected in violation.reason for violation in violations), [
        violation.reason for violation in violations
    ]


def test_the_scan_ignores_the_loader_style_rejection_rule(tmp_path: Path) -> None:
    """Naming the directory in a rejection rule is not path construction, so it must pass."""
    module = tmp_path / "rejection.py"
    module.write_text(REJECTION_RULE_SOURCE, encoding="utf-8")

    assert _annotations_path_uses(module) == ()
    assert _module_annotations_tokens(module) == (
        repr(ANNOTATIONS_COMPONENT),
        "ANNOTATIONS_DIRECTORY",
    )
