"""The Gap Analyst prompt version that offers ADR-017 decision 2's sixth classification.

Decision 2 added `suspected` to the gap vocabulary and to the basis matrix, but the analyst prompt
still told the model the classification "is one of the five classes", so the sixth was unreachable
from a live run: no model can emit a value its prompt never offers. This module is the offline gate
for the prompt version that closes that gap.

* **The sixth class is offered, and only where it is honest.** `v2` enumerates all six classes and
  states that `suspected` belongs on an `inferred_transfer` or `unknown` basis, where the model
  believes the requirement is probably unmet but cannot assert it; the basis/classification table's
  `documented` and `self_reported` bullets are byte-identical to `v1`'s, so neither basis gains a
  class the contract's own matrix refuses.
* **The earlier asset is frozen.** `v1` keeps its five-class wording, because a prompt version is
  never edited in place: a changed prompt is a new directory and a new manifest entry.
* **Registration and selection are separate.** The manifest registers `v2`'s scripted response —
  the `v1` document copied unchanged, because the frozen job's four requirements need no suspicion
  — beside the frozen `v1` entries, and both the live deployment and the recorded run pin select
  `v2`, so a run's provenance names the prompt that ran; `v1` stays registered and readable, and
  the repair tripwire it alone registers is read by the tests that exercise the bounded repair.
* **The prompt and the contract agree.** The bases the prompt permits `suspected` from are read
  back from `GAP_BASIS_CLASSIFICATIONS`, so a later matrix change cannot leave the prompt promising
  a pairing the truthfulness gate refuses.

Every text here is committed prompt prose and synthetic fixture JSON. Nothing opens a socket, calls
a provider or reads a supplied CV, advert or learner datum.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Final, cast

from roleward.adapters.llm.scripted import PROMPTS_ROOT, ScriptedGateway, load_prompt_manifest
from roleward.api.analysis import GAP_PROMPT_VERSION
from roleward.api.app import LIVE_TASK_PROMPT_VERSIONS
from roleward.engine.contracts.gap_analysis import GAP_BASIS_CLASSIFICATIONS, GapBasis
from roleward.engine.contracts.requirements import GapClassification
from roleward.engine.ports.model_gateway import GenerationLimits
from roleward.engine.runtime.gap_analysis import GAP_ANALYST_TASK
from roleward.engine.runtime.gap_proposal import GapAnalystProposal

#: Task slug the Gap Analyst prompt tree lives under.
GAP_TASK: Final[str] = "analyse-gaps"

#: Version this card adds, and the earlier one whose assets stay frozen beside it.
PROMPT_VERSION: Final[str] = "v2"
EARLIER_PROMPT_VERSION: Final[str] = "v1"

#: Output schema name one attempt must satisfy, as the manifest indexes it.
OUTPUT_SCHEMA: Final[str] = GapAnalystProposal.__name__

#: Response file the `backend-01` fixture answers with, relative to the prompt tree.
RESPONSE_FILE: Final[str] = f"tasks/{GAP_TASK}/{PROMPT_VERSION}/response-backend-01.json"

#: Response file the frozen earlier version keeps answering with.
EARLIER_RESPONSE_FILE: Final[str] = (
    f"tasks/{GAP_TASK}/{EARLIER_PROMPT_VERSION}/response-backend-01.json"
)

#: Repair tripwire the single permitted repair reads at the earlier version.
EARLIER_TRIPWIRE_FILE: Final[str] = (
    f"tasks/{GAP_TASK}/{EARLIER_PROMPT_VERSION}/response-backend-01-false.json"
)

#: The four bases, in the order the prompt states them.
BASIS_ORDER: Final[tuple[str, ...]] = (
    GapBasis.DOCUMENTED.value,
    GapBasis.INFERRED_TRANSFER.value,
    GapBasis.SELF_REPORTED.value,
    GapBasis.UNKNOWN.value,
)

#: The same four, as a set, so the membership checks read as set operations.
BASES: Final[frozenset[str]] = frozenset(BASIS_ORDER)

#: Bases the prompt permits `suspected` from, read back from the contract's matrix below.
SUSPECTED_BASES: Final[frozenset[str]] = frozenset(
    basis.value
    for basis, classifications in GAP_BASIS_CLASSIFICATIONS.items()
    if GapClassification.SUSPECTED in classifications
)

#: Budget one scripted resolution is asked with; the fixture is a recorded document.
LIMITS: Final[GenerationLimits] = GenerationLimits(max_output_tokens=256, max_context_tokens=2048)

#: A fixed context the scripted gateway ignores when it resolves a recorded response.
CONTEXT: Final[str] = (
    "catalog_version: 1\nSynthetic context the recorded gap response does not read."
)


def _prompt_path(version: str) -> Path:
    """Return the prompt asset path of one Gap Analyst version.

    Args:
        version: Prompt version directory, for example `v2`.

    Returns:
        The path of that version's `prompt.md`.
    """
    return PROMPTS_ROOT / "tasks" / GAP_TASK / version / "prompt.md"


def _prompt_text(version: str) -> str:
    """Read one Gap Analyst prompt asset.

    Args:
        version: Prompt version directory, for example `v2`.

    Returns:
        The asset's text, read with a fixed encoding so no platform default decides it.

    Raises:
        AssertionError: If the asset is missing, which no registered version may be.
    """
    path = _prompt_path(version)
    assert path.is_file(), f"the {version} prompt asset is missing at {path}"
    return path.read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    """Return one Markdown section of a prompt asset.

    Args:
        text: Prompt asset text.
        heading: Level-two heading the section starts at, without the `## ` marker.

    Returns:
        The section from its heading up to the next level-two heading.

    Raises:
        AssertionError: If the prompt has no such section.
    """
    match = re.search(rf"^## {re.escape(heading)}.*?(?=^## )", text, re.S | re.M)
    assert match is not None, f"the prompt states no {heading!r} section"
    return match.group(0)


def _basis_bullets(text: str) -> dict[str, str]:
    """Return each basis bullet of the four-bases section, keyed by basis value.

    Args:
        text: Prompt asset text.

    Returns:
        Basis value to its bullet, from the bullet marker to the next bullet or blank line.

    Raises:
        AssertionError: If a basis has no bullet, which would leave the table incomplete.
    """
    bullets: dict[str, str] = {}
    for basis in BASIS_ORDER:
        match = re.search(rf"^- `{re.escape(basis)}` — .*?(?=\n\n|\n- )", text, re.S | re.M)
        assert match is not None, f"the prompt states no {basis!r} bullet"
        bullets[basis] = match.group(0)
    return bullets


def _response_document(relative: str) -> Mapping[str, object]:
    """Read one recorded scripted response as parsed JSON.

    Args:
        relative: Response path relative to the prompt tree.

    Returns:
        The response's top-level object.

    Raises:
        AssertionError: If the recorded file is missing or is not a JSON object.
    """
    path = PROMPTS_ROOT / relative
    assert path.is_file(), f"the recorded response is missing at {path}"
    document = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict), "a recorded gap response is one JSON object"
    return cast("Mapping[str, object]", document)


def test_the_v2_prompt_offers_the_sixth_class_beside_the_five_frozen_ones() -> None:
    """The prompt this card adds enumerates all six classes; the earlier asset keeps its five."""
    text = _prompt_text(PROMPT_VERSION)
    earlier = _prompt_text(EARLIER_PROMPT_VERSION)

    assert "- `prompt_version`: `v2`" in text
    assert "- `task`: `analyse-gaps`" in text
    assert "- `output_schema`: `GapAnalystProposal` (output schema version 1)" in text
    assert "- `policy_version`: `gap-policy-v2`" in text

    section = _section(text, "Classification, depth and the fields you may not add")
    assert "one of the six classes" in section
    # Every member of the vocabulary appears in the section that names the classes, so a model
    # reading the prompt can emit any of them.
    for classification in GapClassification:
        assert f"`{classification.value}`" in section, classification.value

    # The earlier asset is frozen: a changed prompt is a new version directory, never an edit.
    earlier_section = _section(earlier, "Classification, depth and the fields you may not add")
    assert "one of the five classes" in earlier_section
    assert GapClassification.SUSPECTED.value not in earlier
    assert "- `prompt_version`: `v1`" in earlier


def test_the_v2_prompt_states_when_suspected_is_the_right_answer() -> None:
    """`suspected` is offered from a transfer or an omission, and never from a claim."""
    text = _prompt_text(PROMPT_VERSION)
    earlier = _prompt_text(EARLIER_PROMPT_VERSION)

    # The bases the prompt permits it from are the contract's own two, so the prose and the
    # truthfulness gate cannot drift apart.
    assert SUSPECTED_BASES == {GapBasis.INFERRED_TRANSFER.value, GapBasis.UNKNOWN.value}
    bullets = _basis_bullets(text)
    for basis in BASES - SUSPECTED_BASES:
        assert GapClassification.SUSPECTED.value not in bullets[basis], basis
    for basis in SUSPECTED_BASES:
        assert GapClassification.SUSPECTED.value in bullets[basis], basis

    # The table's existing pairings are restated, not rewritten: the two bases that cannot reach
    # the sixth class state exactly what the earlier prompt stated.
    earlier_bullets = _basis_bullets(earlier)
    for basis in BASES - SUSPECTED_BASES:
        assert bullets[basis] == earlier_bullets[basis], basis

    # The prompt says it is a request for a check that asserts nothing, not a finding, and names
    # the bases it cannot come from in one sentence a reader cannot misread.
    section = _section(text, "Classification, depth and the fields you may not add")
    assert "No `documented` or `self_reported` basis reaches `suspected`" in section
    assert "`unknown` stays available and stays the default" in section
    assert "never replaces `confirmed_learning_gap`" in section
    assert "a request to verify it" in section


def test_the_manifest_registers_the_v2_response_unchanged_beside_the_frozen_entries() -> None:
    """One new entry, one copied document, and the earlier version's entries untouched."""
    entries = load_prompt_manifest().entries
    registered = {
        entry.key: entry
        for entry in entries
        if entry.task == GAP_TASK and entry.prompt_version == PROMPT_VERSION
    }

    assert set(registered) == {(GAP_TASK, PROMPT_VERSION, OUTPUT_SCHEMA, 0)}
    entry = registered[(GAP_TASK, PROMPT_VERSION, OUTPUT_SCHEMA, 0)]
    assert entry.response_file == RESPONSE_FILE
    assert entry.usage is None

    # The recorded response is the earlier document, unchanged: nothing needed suspicion.
    assert (PROMPTS_ROOT / RESPONSE_FILE).read_bytes() == (
        PROMPTS_ROOT / EARLIER_RESPONSE_FILE
    ).read_bytes()
    assert GapAnalystProposal.model_validate(_response_document(RESPONSE_FILE)) == (
        GapAnalystProposal.model_validate(_response_document(EARLIER_RESPONSE_FILE))
    )

    # The earlier version keeps both recorded responses: the truthful document and the repair
    # tripwire a repaired attempt must be refused by.
    earlier = {
        entry.response_file
        for entry in entries
        if entry.task == GAP_TASK and entry.prompt_version == EARLIER_PROMPT_VERSION
    }
    assert earlier == {EARLIER_RESPONSE_FILE, EARLIER_TRIPWIRE_FILE}


def test_the_recorded_gap_pin_is_the_version_the_live_deployment_calls() -> None:
    """The run's recorded provenance names the prompt a live deployment actually loads.

    `GAP_PROMPT_VERSION` supplies the run pin's `prompt_version` and the reuse fingerprint, so a
    value the live mapping left behind would make the status document name a prompt the deployment
    never loads. The two are stated in different modules because the mapping lives with the
    composition, so this test is what keeps them the same version.
    """
    assert GAP_PROMPT_VERSION == LIVE_TASK_PROMPT_VERSIONS[GAP_ANALYST_TASK.name]
    assert GAP_PROMPT_VERSION == PROMPT_VERSION

    # The version the pin names has the asset the gateway would load, and the scripted gateway
    # resolves that version's recorded response without a test-local override.
    assert _prompt_path(PROMPT_VERSION).is_file()
    result = ScriptedGateway(prompt_version=PROMPT_VERSION).generate(
        GAP_TASK, CONTEXT, GapAnalystProposal, LIMITS
    )
    assert result.prompt_version == PROMPT_VERSION
    assert result.repairs == 0
    assert result.output == GapAnalystProposal.model_validate(_response_document(RESPONSE_FILE))
