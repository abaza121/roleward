"""Invariants of the compact advert extraction prototype (INF-D06).

The card asks one question: can the analyst response stop repeating what the server already holds,
without weakening a single acceptance rule? These tests answer it on synthetic data only, with no
provider, network or credential.

**Expansion is the same proposal, not a second validator.** A compact explicit item names a
server-supplied passage key and nothing else; the expander resolves it to `text=span.excerpt`,
`spans=(span,)` and `priority=stated_priority((excerpt,))`, which is exactly the document the
verbose response states. The test builds that verbose proposal literally and compares the two model
dumps, so a drift in any derived field fails rather than passing as "equivalent".

**A position and a quotation are unrepresentable.** `CompactRequirement` has no `priority`, `start`,
`end` or `excerpt`, so a compact response cannot state what the server derives. A compact item that
supplies its own wording for an explicit requirement is refused as a passage the server does not
hold, and two different passage wordings still derive different priorities.

**Refusals are closed and quiet.** An unknown or missing passage key, a passage from another
capture, a passage attached to an inference and an inference with no wording each raise
`CompactExpansionError` carrying one `CompactRefusal` value and no excerpt, offset or locator in
the message. Setup defects stay `ValueError`, and the existing `ProposedJobRequirement` rules — not
the expander — refuse an inference with no labelled basis.

**The acceptance path is untouched.** The expanded proposal is handed to
`job_task(snapshot).span_extractor` and every returned span is proved with
`CapturedSource.verify_span`; the verified span equals the context passage exactly and its excerpt
is the capture's own slice, so no re-typed text survives.

**Scripted bytes, honestly labelled.** The experiment reports a positive byte difference with
`savings_basis="scripted_bytes"`, `scripted=True`, `live_disposition="unmeasured"` and
`unmeasured_reason="no_live_approval"`. A measured arm is refused before anything is serialised,
which the test proves with a proposal that would otherwise be refused for a different reason and an
audit hook that records no socket event.

**The section split design tiles the document.** `section_windows` splits at Markdown headings into
contiguous windows whose concatenation is the input; `local_to_global` maps an offset back and
refuses one outside its window; and a claim spanning two sections resolves to one exact global slice
that names both windows. The design is recorded only: nothing in a runtime path calls it, the
overlap default stays 0, and the candidate prompt is versioned but unregistered.
"""

from __future__ import annotations

import ast
import json
import sys
from dataclasses import asdict, replace
from pathlib import Path
from typing import Final, cast

import pytest

from roleward.adapters.llm.scripted import PROMPTS_ROOT, load_prompt_manifest
from roleward.dev.inference_compact import (
    COMPACT_PROMPT_VERSION,
    SAVINGS_BASIS,
    SECTION_OVERLAP_CODE_POINTS,
    UNMEASURED_REASON,
    CompactBasis,
    CompactContext,
    CompactExpansionError,
    CompactProposal,
    CompactRefusal,
    CompactRequirement,
    expand_compact_proposal,
    local_to_global,
    run_compact_experiment,
    section_windows,
)
from roleward.engine.contracts.requirements import RequirementBasis, RequirementPriority
from roleward.engine.runtime.input_text import CapturedSource, PrivateInputText, SpanProposal
from roleward.engine.runtime.job_analysis import (
    JobAnalystProposal,
    ProposedJobRequirement,
    ProposedJobSpan,
    job_task,
    stated_priority,
)

#: Backend root, resolved from this file so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: The developer module under test, read by the import scan.
MODULE_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "dev" / "inference_compact.py"

#: This test module, read by the same scan so its own imports are proved offline.
TEST_PATH: Final[Path] = Path(__file__).resolve()

#: The session network guard, read as text so this module never imports `socket` itself.
CONFTEST_PATH: Final[Path] = Path(__file__).resolve().parents[1] / "conftest.py"

#: The candidate compact response, decoded into the records the tests expand.
FIXTURE_PATH: Final[Path] = (
    BACKEND_ROOT.parent / "evaluations" / "inference" / "compact-job-proposal.json"
)

#: The versioned candidate prompt. It is a versioned file only: no manifest entry names it.
PROMPT_PATH: Final[Path] = PROMPTS_ROOT / "experiments" / COMPACT_PROMPT_VERSION / "prompt.md"

#: Case label the candidate fixture and the scripted experiment are filed under.
CASE_ID: Final[str] = "analysis-backend-01"

#: Application-issued snapshot identifier the synthetic capture is bound to.
SNAPSHOT_ID: Final[str] = "source:0190f3a0-7100-7000-8000-000000000041"

#: A second capture, so one field separates a foreign passage from a permitted one.
OTHER_SNAPSHOT_ID: Final[str] = "source:0190f3a0-7100-7000-8000-000000000042"

#: A short synthetic advert with three heading sections, one must-have and one nice-to-have wording.
ADVERT_TEXT: Final[str] = (
    "# Backend Engineer\n"
    "\n"
    "## Responsibilities\n"
    "Design reliable HTTP APIs.\n"
    "\n"
    "## Requirements\n"
    "C# experience required.\n"
    "Experience with distributed systems is desirable.\n"
)

#: The exact passages the fixture's keys name, read out of the synthetic advert text.
PASSAGE_EXCERPTS: Final[dict[str, str]] = {
    "p1": "C# experience required",
    "p2": "Experience with distributed systems is desirable",
}

#: Module prefixes the prototype and its test may not import: a transport or a provider.
FORBIDDEN_IMPORT_PREFIXES: Final[tuple[str, ...]] = (
    "aiohttp",
    "anthropic",
    "http",
    "httpx",
    "openai",
    "requests",
    "socket",
    "ssl",
    "urllib",
    "roleward.adapters.llm.live",
    "roleward.api",
    "roleward.dev.cli",
    "roleward.dev.live",
    "roleward.dev.provider_probe",
)

#: The one adapter import this test may hold: the scripted manifest reader, not a transport.
PERMITTED_ADAPTER_IMPORT: Final[str] = "roleward.adapters.llm.scripted"

#: Closed credential shapes neither file may carry.
CREDENTIAL_MARKERS: Final[tuple[str, ...]] = (
    "sk-",
    "api_key",
    "apikey",
    "bearer",
    "authorization:",
    "password",
    "secret",
)


def _fixture_document() -> dict[str, object]:
    """Read the candidate fixture as a JSON object.

    Returns:
        The decoded document, with its marker, version and synthetic flag proven by this module.

    Raises:
        AssertionError: If the file is not a JSON object or does not declare the prototype's
            document marker, schema version, prompt version and synthetic flag.
    """
    decoded: object = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert isinstance(decoded, dict)
    document = cast("dict[str, object]", decoded)
    assert document["document"] == "roleward.inference-compact-proposal"
    assert document["schema_version"] == 1
    assert document["synthetic"] is True
    assert document["prompt_version"] == COMPACT_PROMPT_VERSION
    assert document["case_id"] == CASE_ID
    return document


def _fixture_requirement(entry: dict[str, object]) -> CompactRequirement:
    """Build one compact requirement from a fixture entry.

    Args:
        entry: One object from the fixture's `requirements` list.

    Returns:
        The typed compact requirement, with absent optional fields left at their defaults.
    """
    return CompactRequirement(
        skill=cast("str", entry["skill"]),
        mapping_rationale=cast("str", entry["mapping_rationale"]),
        basis=CompactBasis(cast("str", entry["basis"])),
        passage_key=cast("str | None", entry.get("passage_key")),
        text=cast("str | None", entry.get("text")),
        basis_note=cast("str | None", entry.get("basis_note")),
        uncertainty=cast("str | None", entry.get("uncertainty")),
        temporary_id=cast("str | None", entry.get("temporary_id")),
    )


def _fixture_proposal() -> CompactProposal:
    """Build the compact proposal the candidate fixture records.

    Returns:
        The typed proposal, in the fixture's own requirement order.
    """
    document = _fixture_document()
    entries = cast("list[dict[str, object]]", document["requirements"])
    return CompactProposal(
        requirements=tuple(_fixture_requirement(entry) for entry in entries),
        unknowns=tuple(cast("list[str]", document["unknowns"])),
    )


def _passage(excerpt: str, *, snapshot_id: str = SNAPSHOT_ID) -> SpanProposal:
    """Build the server's exact passage for one excerpt of the synthetic advert.

    Args:
        excerpt: Text to locate in the synthetic advert.
        snapshot_id: Capture the passage belongs to.

    Returns:
        The half-open passage the application would supply under a passage key.
    """
    start = ADVERT_TEXT.index(excerpt)
    return SpanProposal(
        snapshot_id=snapshot_id, start=start, end=start + len(excerpt), excerpt=excerpt
    )


def _fixture_context() -> CompactContext:
    """Build the server-held context for the fixture's passage keys.

    Returns:
        The pinned snapshot identifier and one exact passage per key the fixture names.
    """
    keys = cast("list[str]", _fixture_document()["passage_keys"])
    return CompactContext(
        snapshot_id=SNAPSHOT_ID,
        passages={key: _passage(PASSAGE_EXCERPTS[key]) for key in keys},
    )


def _compact_explicit(passage_key: str | None) -> CompactRequirement:
    """Build one valid explicit compact requirement naming one passage key.

    Args:
        passage_key: Server-supplied key the item references, or `None` to omit it.

    Returns:
        The compact item, which states no wording, offset or priority.
    """
    return CompactRequirement(
        skill="skill:csharp",
        mapping_rationale=(
            "The requirement names C# experience for services written in C#, which is reading and "
            "writing C# code on the language's own terms."
        ),
        basis=CompactBasis.EXPLICIT,
        passage_key=passage_key,
        temporary_id="r1",
    )


def _compact_inferred() -> CompactRequirement:
    """Build one valid inferred compact requirement with a labelled basis and no citation.

    Returns:
        The compact item, whose wording and basis are its own and whose priority the server sets.
    """
    return CompactRequirement(
        skill="skill:api-idempotency",
        mapping_rationale=(
            "The inference is that a service other teams depend on survives a retried write, "
            "which is designing a write so a repeat leaves one application of it."
        ),
        basis=CompactBasis.INFERRED,
        text="Retried write requests should be handled idempotently.",
        basis_note="implied by the responsibility for HTTP APIs other teams depend on",
        uncertainty="The advert never names idempotency, retries or duplicate-write handling.",
        temporary_id="r3",
    )


def _offsets(excerpt: str) -> tuple[int, int]:
    """Return the half-open offsets of one excerpt of the synthetic advert.

    Args:
        excerpt: Text to locate in the synthetic advert.

    Returns:
        `(start, end)` in the advert's own code-point space.
    """
    start = ADVERT_TEXT.index(excerpt)
    return start, start + len(excerpt)


def _captured_source() -> CapturedSource:
    """Bind the synthetic advert to its snapshot identifier, as the application does.

    Returns:
        The captured source the job task and the span audit are pinned to.
    """
    return CapturedSource.bind(
        source_id=SNAPSHOT_ID,
        version=1,
        private_input=PrivateInputText.capture(kind="job_text", raw=ADVERT_TEXT),
    )


def test_a_compact_explicit_item_expands_to_the_same_requirements_as_the_verbose_proposal() -> None:
    """The compact fixture expands to exactly the strict proposal the verbose response states."""
    expanded = expand_compact_proposal(_fixture_proposal(), _fixture_context())
    csharp_start, csharp_end = _offsets(PASSAGE_EXCERPTS["p1"])
    distributed_start, distributed_end = _offsets(PASSAGE_EXCERPTS["p2"])
    verbose = JobAnalystProposal(
        requirements=(
            ProposedJobRequirement(
                temporary_id="r1",
                text="C# experience required",
                skill="skill:csharp",
                mapping_rationale=(
                    "The requirement names C# experience for services written in C#, which is "
                    "reading and writing C# code on the language's own terms."
                ),
                basis=RequirementBasis.EXPLICIT,
                priority=RequirementPriority.ESSENTIAL,
                spans=(
                    ProposedJobSpan(
                        start=csharp_start, end=csharp_end, excerpt="C# experience required"
                    ),
                ),
                basis_note=None,
                uncertainty=None,
            ),
            ProposedJobRequirement(
                temporary_id="r2",
                text="Experience with distributed systems is desirable",
                skill="skill:distributed-systems",
                mapping_rationale=(
                    "The requirement names experience with distributed systems, which is reasoning "
                    "about parts of a program that run on separate machines and fail independently."
                ),
                basis=RequirementBasis.EXPLICIT,
                priority=RequirementPriority.DESIRABLE,
                spans=(
                    ProposedJobSpan(
                        start=distributed_start,
                        end=distributed_end,
                        excerpt="Experience with distributed systems is desirable",
                    ),
                ),
                basis_note=None,
                uncertainty=(
                    "The advert does not say which distributed-systems problems the team handles."
                ),
            ),
            ProposedJobRequirement(
                temporary_id="r3",
                text="Retried write requests should be handled idempotently.",
                skill="skill:api-idempotency",
                mapping_rationale=(
                    "The inference is that a service other teams depend on survives a retried "
                    "write, which is designing a write so a repeat leaves one application of it."
                ),
                basis=RequirementBasis.INFERRED,
                priority=RequirementPriority.UNCERTAIN,
                spans=(),
                basis_note="implied by the responsibility for HTTP APIs other teams depend on",
                uncertainty=(
                    "The advert never names idempotency, retries or duplicate-write handling."
                ),
            ),
        ),
        unknowns=(
            "The advert does not state the interview format.",
            "The advert names .NET but not the .NET version.",
        ),
    )

    # Text, offsets, priorities, notes and unknowns have to match field for field: an expansion
    # that "roughly" agreed would pass every later validator while changing what a reviewer reads.
    assert expanded.model_dump() == verbose.model_dump()


def test_the_expander_derives_explicit_text_and_priority_from_the_referenced_passage() -> None:
    """Must and nice-to-have wording derive different priorities the compact item never states."""
    context = _fixture_context()
    proposal = CompactProposal(
        requirements=(
            _compact_explicit("p1"),
            replace(
                _compact_explicit("p2"),
                skill="skill:distributed-systems",
                temporary_id="r2",
            ),
        )
    )
    expanded = expand_compact_proposal(proposal, context)

    assert [requirement.text for requirement in expanded.requirements] == [
        PASSAGE_EXCERPTS["p1"],
        PASSAGE_EXCERPTS["p2"],
    ]
    assert [requirement.priority for requirement in expanded.requirements] == [
        RequirementPriority.ESSENTIAL,
        RequirementPriority.DESIRABLE,
    ]
    # The priorities are the wording's own, not a mapping this test invented.
    assert stated_priority((PASSAGE_EXCERPTS["p1"],)) is RequirementPriority.ESSENTIAL
    assert stated_priority((PASSAGE_EXCERPTS["p2"],)) is RequirementPriority.DESIRABLE

    # A compact item has no slot for a position, a quotation or a priority at all.
    compact_fields = asdict(_compact_explicit("p1"))
    assert {"priority", "start", "end", "excerpt"}.isdisjoint(compact_fields)

    # A re-typed passage is refused, because it is not a passage the server holds.
    retyped = CompactProposal(
        requirements=(replace(_compact_explicit("p1"), text=PASSAGE_EXCERPTS["p1"]),)
    )
    with pytest.raises(CompactExpansionError) as refused:
        expand_compact_proposal(retyped, context)
    assert refused.value.reason is CompactRefusal.UNKNOWN_PASSAGE


def test_an_explicit_item_without_a_known_passage_is_refused() -> None:
    """A missing key and an unknown key are both refused by their closed reason, without text."""
    context = _fixture_context()
    items = (
        replace(_compact_explicit("p1"), passage_key=None),
        replace(_compact_explicit("p1"), passage_key="p9"),
    )
    for item in items:
        with pytest.raises(CompactExpansionError) as refused:
            expand_compact_proposal(CompactProposal(requirements=(item,)), context)
        assert refused.value.reason is CompactRefusal.UNKNOWN_PASSAGE
        assert str(refused.value) == CompactRefusal.UNKNOWN_PASSAGE.value
        # The refusal names a reason only: no excerpt, offset or passage text travels in it.
        assert PASSAGE_EXCERPTS["p1"] not in str(refused.value)

    assert {reason.value for reason in CompactRefusal} == {
        "unknown_passage",
        "foreign_snapshot",
        "passage_for_inference",
        "missing_inference_text",
    }


def test_a_passage_from_another_snapshot_is_refused() -> None:
    """A passage minted against another capture cannot substantiate this context's requirement."""
    context = CompactContext(
        snapshot_id=SNAPSHOT_ID,
        passages={"p1": _passage(PASSAGE_EXCERPTS["p1"], snapshot_id=OTHER_SNAPSHOT_ID)},
    )

    with pytest.raises(CompactExpansionError) as refused:
        expand_compact_proposal(CompactProposal(requirements=(_compact_explicit("p1"),)), context)

    assert refused.value.reason is CompactRefusal.FOREIGN_SNAPSHOT
    assert context.snapshot_id != context.passages["p1"].snapshot_id


def test_an_inferred_item_keeps_its_labelled_basis_and_quotes_nothing() -> None:
    """An inference can carry neither a passage nor a hidden priority, and reaches the model."""
    context = _fixture_context()
    inferred = _compact_inferred()

    with pytest.raises(CompactExpansionError) as cited:
        expand_compact_proposal(
            CompactProposal(requirements=(replace(inferred, passage_key="p1"),)), context
        )
    assert cited.value.reason is CompactRefusal.PASSAGE_FOR_INFERENCE

    for text in (None, "   "):
        with pytest.raises(CompactExpansionError) as missing:
            expand_compact_proposal(
                CompactProposal(requirements=(replace(inferred, text=text),)), context
            )
        assert missing.value.reason is CompactRefusal.MISSING_INFERENCE_TEXT

    expanded = expand_compact_proposal(CompactProposal(requirements=(inferred,)), context)
    requirement = expanded.requirements[0]
    assert requirement.basis is RequirementBasis.INFERRED
    assert requirement.priority is RequirementPriority.UNCERTAIN
    assert requirement.spans == ()
    assert requirement.basis_note == inferred.basis_note
    assert requirement.uncertainty == inferred.uncertainty

    # A missing labelled basis is refused by the strict model's own rule, not by the expander.
    with pytest.raises(ValueError) as unlabelled:
        expand_compact_proposal(
            CompactProposal(requirements=(replace(inferred, basis_note=None),)), context
        )
    assert not isinstance(unlabelled.value, CompactExpansionError)


def test_the_expanded_proposal_passes_the_job_task_span_extractor() -> None:
    """Every expanded span survives the pinned extractor and equals the context passage exactly."""
    captured = _captured_source()
    context = _fixture_context()
    expanded = expand_compact_proposal(_fixture_proposal(), context)
    extractor = job_task(captured.source_id).span_extractor
    assert extractor is not None

    spans = extractor(expanded)
    supplied = {passage.start: passage for passage in context.passages.values()}
    assert len(spans) == len(supplied)
    assert {span.start for span in spans} == set(supplied)
    for proposal in spans:
        verified = captured.verify_span(proposal)
        expected = supplied[verified.start]
        assert verified.snapshot_id == captured.source_id
        assert (verified.start, verified.end) == (expected.start, expected.end)
        # The excerpt is the capture's own slice, never anything the compact proposal retyped.
        assert verified.excerpt == captured.text.text[verified.start : verified.end]
    for requirement in expanded.requirements:
        if requirement.basis is RequirementBasis.EXPLICIT:
            assert requirement.text == requirement.spans[0].excerpt


def test_the_experiment_reports_scripted_byte_savings_not_tokens_or_latency() -> None:
    """The experiment counts both documents in bytes and labels the figure as scripted only."""
    result = run_compact_experiment(CASE_ID, _fixture_proposal(), _fixture_context())

    assert result.case_id == CASE_ID
    assert (result.requirements, result.explicit, result.inferred) == (3, 2, 1)
    assert result.unknowns == 2
    assert result.passages_used == ("p1", "p2")
    assert result.compact_bytes > 0
    assert result.expanded_bytes > 0
    assert result.bytes_saved == result.expanded_bytes - result.compact_bytes
    assert result.bytes_saved > 0
    assert result.savings_basis == "scripted_bytes" == SAVINGS_BASIS
    assert result.scripted is True
    assert result.live_disposition == "unmeasured"
    assert result.unmeasured_reason == "no_live_approval" == UNMEASURED_REASON


def test_the_measured_arm_is_refused_without_a_provider_call() -> None:
    """A measured arm is refused before serialisation, and no socket event is recorded."""
    events: list[str] = []

    def record(event: str, _args: tuple[object, ...]) -> None:
        """Record any socket audit event the refused run would have to raise."""
        if event.startswith("socket."):
            events.append(event)

    sys.addaudithook(record)
    # The proposal would be refused for an unknown passage if the experiment expanded it, so the
    # measured refusal has to happen first for this error to be the one raised.
    unexpandable = CompactProposal(
        requirements=(replace(_compact_explicit("p1"), passage_key="p9"),)
    )
    with pytest.raises(ValueError) as refused:
        run_compact_experiment(CASE_ID, unexpandable, _fixture_context(), measured=True)

    assert not isinstance(refused.value, CompactExpansionError)
    assert "scripted byte proxy" in str(refused.value)
    assert events == []


def test_section_windows_tile_the_document_and_map_local_offsets_back() -> None:
    """Heading windows concatenate to the input, and local offsets map back or are refused."""
    windows = section_windows(ADVERT_TEXT)
    assert windows[0].start == 0
    assert [window.index for window in windows] == list(range(len(windows)))
    assert [window.heading for window in windows] == [
        "Backend Engineer",
        "Responsibilities",
        "Requirements",
    ]
    assert all(
        left.end == right.start for left, right in zip(windows[:-1], windows[1:], strict=True)
    )
    assert "".join(ADVERT_TEXT[window.start : window.end] for window in windows) == ADVERT_TEXT
    assert SECTION_OVERLAP_CODE_POINTS == 0

    for window in windows:
        width = window.end - window.start
        assert local_to_global(window, 0) == window.start
        assert local_to_global(window, width) == window.end
        with pytest.raises(ValueError):
            local_to_global(window, -1)
        with pytest.raises(ValueError):
            local_to_global(window, width + 1)

    preamble = section_windows("Draft advert\n\n## Requirements\nC# experience required.\n")
    assert [window.heading for window in preamble] == [None, "Requirements"]
    headingless = "C# experience required.\n"
    one = section_windows(headingless)
    assert len(one) == 1
    assert (one[0].heading, one[0].start, one[0].end) == (None, 0, len(headingless))


def test_a_claim_across_two_sections_becomes_one_exact_global_span() -> None:
    """An excerpt spanning two windows resolves to one global slice that names both sections."""
    text = (
        "## Responsibilities\n"
        "Design reliable HTTP APIs.\n"
        "## Requirements\n"
        "C# experience required.\n"
    )
    windows = section_windows(text)
    assert len(windows) == 2
    first, second = windows
    excerpt = "Design reliable HTTP APIs.\n## Requirements"

    start = local_to_global(first, text.index(excerpt) - first.start)
    end = local_to_global(second, text.index(excerpt) + len(excerpt) - second.start)

    assert text[start:end] == excerpt
    assert {first.heading, second.heading} == {"Responsibilities", "Requirements"}
    covered = [window for window in windows if window.start < end and window.end > start]
    assert covered == [first, second]


def test_the_candidate_prompt_is_versioned_and_absent_from_the_scripted_manifest() -> None:
    """The candidate prompt names its version, sits outside `tasks/`, and resolves nowhere."""
    source = PROMPT_PATH.read_text(encoding="utf-8")
    header = source.splitlines()[:6]
    assert any(COMPACT_PROMPT_VERSION in line for line in header)
    assert any("advert/job" in line for line in header)
    assert "passage_key" in source
    assert "Never quote text" in source
    assert PROMPT_PATH.is_relative_to(PROMPTS_ROOT / "experiments")
    assert not PROMPT_PATH.is_relative_to(PROMPTS_ROOT / "tasks")

    manifest = load_prompt_manifest()
    assert all(entry.prompt_version != COMPACT_PROMPT_VERSION for entry in manifest.entries)
    assert all(entry.task != "compact-extraction" for entry in manifest.entries)
    assert all("compact" not in entry.response_file for entry in manifest.entries)


def test_the_experiment_imports_no_transport_and_opens_no_socket() -> None:
    """Neither file imports a transport or provider, and the session network guard stays active."""
    module_imports = _imported_modules(MODULE_PATH)
    test_imports = _imported_modules(TEST_PATH)
    assert not [name for name in module_imports if name.startswith("roleward.adapters")]
    assert {name for name in test_imports if name.startswith("roleward.adapters")} == {
        PERMITTED_ADAPTER_IMPORT
    }
    for name in (*module_imports, *test_imports):
        assert not name.startswith(FORBIDDEN_IMPORT_PREFIXES)

    module_source = MODULE_PATH.read_text(encoding="utf-8").lower()
    for marker in CREDENTIAL_MARKERS:
        assert marker not in module_source
    guard_source = CONFTEST_PATH.read_text(encoding="utf-8")
    assert "def network_guard" in guard_source
    assert "autouse=True" in guard_source
    assert "NetworkAccessBlocked" in guard_source


def _imported_modules(path: Path) -> frozenset[str]:
    """Collect every module name one Python file imports.

    Args:
        path: File to parse; never imported or executed, only read.

    Returns:
        Absolute module names of `import` and `from ... import` statements.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return frozenset(modules)
