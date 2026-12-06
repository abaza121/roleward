"""Deterministic, fixture-backed model gateway for tests and `ROLEWARD_LLM_MODE=fixture`.

`ScriptedGateway` is the offline implementation of the `ModelGateway` port (ADR-005). It answers
from committed response fixtures indexed by `backend/roleward/prompts/manifest.json`, so the engine
path — parsing, strict validation, business rules, one bounded repair, usage accounting — runs with
no provider, no network and no key.

Three rules shape this module:

* **Exact resolution.** A response is chosen by the tuple
  `(task, prompt_version, output_schema name, call_index)`. Nothing is matched fuzzily, no nearby
  call index or prompt version is borrowed and a miss raises `MissingFixtureError`, a test-setup
  defect that is not a `ModelGatewayError`. A task whose recorded cases differ only by the attempt
  they judge does not gain a task or schema name per case: `REQUEST_SELECTED_FAMILIES` names the
  request fact that selects the registered case, and a request that states no registered value is
  refused rather than defaulted (ADR-005 amendment).
* **Untrusted text.** Context and fixture text are data (T09). They are never logged, never copied
  into an error and never allowed to change validation or repair behaviour; only closed
  `FailureKind` values leave the validation path. The one exception is a declared repin
  placeholder: the adapter reads the named field from the request context it was given, in fixture
  mode only, and the engine still compares the resolved value exactly (ADR-005 amendment). A
  placeholder that reads a rendered permitted passage states which passage it means by one of that
  passage's own rendered fields: an identifier or the display locator compared exactly, or the
  phrase the cited claim restates, compared as text because the identifier is minted per run. A
  phrase that no rendered passage states, or that several state, is refused rather than resolved to
  a similar passage, and the engine still validates the citation against the stored source text.
* **Honest usage.** A fixture that recorded no usage yields `Usage(unknown=True)` with a null cost;
  zeros are never substituted (T30).

The adapter also implements the D-14 tutor stream for the recorded `tutor` answer. It validates the
whole recorded response first, because it holds the whole answer already, then replays the draft
text as provisional deltas and ends with the one terminal validated result. The replay is
deterministic: fixed-width chunks, no clock, no sleep and no socket. It is deliberately not reported
as provider streaming capability, because replaying a recorded answer is not streaming a generation.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path, PurePosixPath
from typing import Final, Literal, Self, cast

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.notebook import TutorProposal
from roleward.engine.ports.model_gateway import (
    Capabilities,
    FailureKind,
    GenerationLimits,
    ModelGatewayError,
    ModelResult,
    TutorStream,
    TutorStreamEvent,
    TutorStreamResult,
    TutorTextDelta,
)

from .capabilities import SCRIPTED_CAPABILITIES

_LOGGER = logging.getLogger(__name__)

#: Task slugs name a directory under `prompts/tasks/`, so they follow that directory's grammar.
TASK_PATTERN: Final[str] = r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$"

#: Prompt versions are directories `v<n>`; `v0`, `v01` and free text stay out.
PROMPT_VERSION_PATTERN: Final[str] = r"^v[1-9][0-9]*$"

#: Output schema names are Python class names, because the key uses the model's `__name__`.
OUTPUT_SCHEMA_PATTERN: Final[str] = r"^[A-Za-z_][A-Za-z0-9_]*$"

#: Prompt version the offline suite pins. A prompt change adds a version directory and a manifest
#: entry; it is never an in-place edit (ADR-005).
DEFAULT_PROMPT_VERSION: Final[str] = "v1"

#: Committed prompt tree, resolved from this module so no working directory can change it.
PROMPTS_ROOT: Final[Path] = Path(__file__).resolve().parents[2] / "prompts"

#: Manifest file name inside the prompt tree; the manifest is the authoritative index.
MANIFEST_FILENAME: Final[str] = "manifest.json"

#: Prompt asset name inside `tasks/<task>/<version>/`.
PROMPT_FILENAME: Final[str] = "prompt.md"

#: Exact resolution key of one scripted response (plan section 7, ADR-005).
type ResolutionKey = tuple[str, str, str, int]

#: Task slug whose recorded answer the scripted adapter can replay as a D-14 stream.
#:
#: The tutor is the only streamed surface the engine has (ADR-010), and the scripted backend holds
#: one recorded answer per prompt version, so it cannot invent a stream for another task.
STREAM_TASK: Final[str] = "tutor"

#: Width of one replayed delta in code points.
#:
#: Fixed width rather than sentence splitting, so two runs of the same fixture produce the same
#: event sequence on every platform, and so a test can recompute the expected chunk count instead
#: of trusting the adapter. A consumer sees a boundary at 60 code points, which is a replay detail
#: and not a contract.
DELTA_CHARS: Final[int] = 60

#: Semantic rule run after schema validation; it raises `ValueError` to reject a proposal.
#:
#: A rule's message is discarded on purpose: it is authored in code today, but a rule that quotes
#: model text must never be able to leak it into an error or a log record.
type BusinessRule = Callable[[StrictModel], None]

#: Key that declares a repin placeholder for an engine-minted identifier (ADR-005 amendment).
#:
#: The engine mints the `activity:<uuid7>` and `pack:<uuid7>` identifiers a proposal must echo,
#: while a committed response is written before the run exists. A scripted response may therefore
#: write `{"$pin": "<request-field>"}` where such an identifier belongs; this adapter replaces
#: the object with that field's value from the request it was given, and the engine still compares
#: the resolved value exactly. Only the fixture adapter resolves one: the live path and the
#: engine's contract models never read the placeholder.
PIN_KEY: Final[str] = "$pin"

#: Key that selects the one rendered permitted passage a passage-scoped repin placeholder reads.
#:
#: The passage index also mints a `span:<uuid7>` identifier per run, and a lesson cites one passage
#: of the pack it answers from rather than a top-level field. A scripted response therefore writes
#: `{"$pin": "<passage-field>", "$of": {"<passage-field>": "<authored value>"}}` where a
#: passage's identifier belongs: `$of` names one rendered field of a permitted passage and the
#: authored value it must hold, and `$pin` names the field of that same passage to echo. Exactly one
#: passage may answer the selector and the engine still checks every citation it receives, so the
#: resolution names a passage rather than choosing one.
#:
#: A selector names an identifier or the display locator, compared exactly, or the passage's own
#: text, compared as the phrase the cited claim rests on. The text selector is the one that reads a
#: passage's words, and it exists because an identifier is minted: the same reviewed note is one
#: span in the fixture a test seeds and another span in a pack the runtime indexes, while the rule
#: the claim restates is the same text either way. A phrase no passage states, or one several
#: passages state, is refused rather than resolved to a similar passage.
PASSAGE_PIN_KEY: Final[str] = "$of"

#: Fields one rendered permitted passage states.
PASSAGE_FIELDS: Final[tuple[str, ...]] = ("span_id", "snapshot_id", "locator", "excerpt")

#: Passage fields a placeholder may echo: the identifiers and address a proposal can name.
PASSAGE_PIN_FIELDS: Final[tuple[str, ...]] = ("span_id", "snapshot_id", "locator")

#: Passage field that states the passage's words, so it identifies a passage but is never echoed.
PASSAGE_TEXT_FIELD: Final[str] = "excerpt"

#: Section heading the engine opens its permitted-passage block with in the request context.
PASSAGE_SECTION: Final[str] = "permitted_passages:"

#: Grammar of a request field name, because such a name is a rendered context label.
#:
#: A repin placeholder echoes one field by this name and a response family is selected by one, so
#: both rules read the same `name: value` lines the engine rendered.
REQUEST_FIELD_PATTERN: Final[str] = r"^[a-z][a-z0-9_]*$"

#: A rendered request context writes one field per line as `name: value`.
REQUEST_FIELD_SEPARATOR: Final[str] = ": "


@dataclass(frozen=True, slots=True)
class RequestSelectedCase:
    """One recorded case a request fact selects (ADR-005 amendment).

    Attributes:
        value: Exact rendered request value that selects this case, compared as text like a repin
            pin. Expected values are authored, so a refusal may name them; the value the request
            states is never echoed.
        output_schema: Output model class name the case's response is registered under, which is
            part of the exact resolution key.
    """

    value: str
    output_schema: str


@dataclass(frozen=True, slots=True)
class RequestSelectedFamily:
    """Recorded cases of one task, selected by a fact the engine states about the request.

    A prompt version holds one response per exact key, so recording several judgements of several
    attempts would need a task slug, a prompt version or an output-schema name per attempt. This
    states the narrowing factor instead: the case whose `value` equals the field the engine
    rendered answers the request, and the requested schema name is replaced by that case's own
    registered name before resolution. The response is still validated against the schema the
    caller asked for, and the engine still compares every resolved value exactly, so nothing here
    relaxes a check: it only decides which recorded file is read.

    Attributes:
        field: Request field the family is selected by, matching `REQUEST_FIELD_PATTERN`.
        base_schema: Output model class name the engine asks for, which the family replaces with
            the selected case's name. A caller that names one of the case schemas itself is
            resolved exactly as it asked, because that name is already the case selector.
        cases: Every recorded case, in selected-value order and registered under distinct names.
    """

    field: str
    base_schema: str
    cases: tuple[RequestSelectedCase, ...]

    def selected(self, stated: str | None) -> RequestSelectedCase | None:
        """Return the one case the request value selects.

        Args:
            stated: Exact rendered value, or `None` when the request states no such field.

        Returns:
            The single matching case, or `None` when no registered case answers the value.
        """
        return next((case for case in self.cases if case.value == stated), None)

    @property
    def registered_values(self) -> str:
        """Return the authored values a refusal may name.

        Returns:
            The registered values in selected-value order, comma separated.
        """
        return ", ".join(case.value for case in self.cases)


#: Tasks whose recorded cases are selected by a request fact rather than by a schema name.
#:
#: The assessor judges the attempts of one activity against one frozen rubric, so its recorded cases
#: differ only by the attempt they address. The mounted assessment surface always asks for
#: `AssessorProposal`, which is why the registered ordinal must select the case: the attempt
#: ordinal is a fact the engine states about the operation, while assistance cannot decide the
#: family on its own because the first and third attempts are both unassisted. A learner's answer
#: text is never consulted; `_stated_field` reads only the first occurrence of the field, which the
#: engine renders above the answer it did not author. The recorded proposals quote only the frozen
#: rubric's own criterion identifiers and a catalogue skill identifier, so this family has no
#: engine-minted identifier to echo and needs no repin placeholder: it reuses the same request-field
#: reader the lesson family's placeholders use.
REQUEST_SELECTED_FAMILIES: Final[Mapping[str, RequestSelectedFamily]] = {
    "assessor": RequestSelectedFamily(
        field="attempt_number",
        base_schema="AssessorProposal",
        cases=(
            RequestSelectedCase(value="1", output_schema="AssessorProposal"),
            RequestSelectedCase(value="2", output_schema="AssessorAssistedProposal"),
            RequestSelectedCase(value="3", output_schema="AssessorRetryProposal"),
        ),
    ),
}


class MissingFixtureError(LookupError):
    """A required fixture asset is absent: a test-setup defect, never model output.

    Resolution is exact and total (plan section 7). Anything that leaves the key unanswered — no
    manifest entry, no prompt asset, no response file, or no case of a request-selected family for
    the value the request states — raises this error, so a broken fixture set fails loudly rather
    than yielding an empty or plausible result.

    It is deliberately not a `ModelGatewayError`: the runtime facade must let it propagate as a
    defect, because reporting it to a learner as a model failure would hide a broken test fixture
    behind a product-level message.
    """


class PinResolutionError(MissingFixtureError):
    """A scripted response declared a repin placeholder the request cannot answer.

    A placeholder is authored, not generated: the fixture asserts it only for a field the request
    carries, in the one shape the rule defines. A malformed placeholder, an unknown field name or a
    field the request renders twice is therefore a defect in the committed fixture set rather than
    model output. It subclasses `MissingFixtureError` so the runtime facade propagates it as a setup
    defect, exactly as it does for an absent response file.
    """


class ManifestUsage(BaseModel):
    """Usage a fixture recorded for one scripted response.

    Every figure is optional because a provider may report some and omit others, and the record has
    to preserve exactly what was recorded. `unknown` is derived rather than stored so the manifest
    cannot claim known usage alongside a missing cost (T30).

    Attributes:
        input_tokens: Prompt tokens the recorded response reported, or `None` when unreported.
        output_tokens: Completion tokens the recorded response reported, or `None` when unreported.
        cost: Recorded amount as a non-negative decimal; written as a JSON string so the recorded
            value stays exact instead of passing through a binary float.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cost: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)

    def to_usage(self) -> Usage:
        """Convert the recorded figures into the contract `Usage` record.

        Returns:
            The recorded values unchanged, with `unknown=True` when any figure is missing.
        """
        unknown = self.input_tokens is None or self.output_tokens is None or self.cost is None
        return Usage(
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            cost=self.cost,
            unknown=unknown,
        )


class ManifestEntry(BaseModel):
    """One indexed response: the exact key, the file it names and the usage it recorded.

    Fields are closed and frozen so a manifest cannot carry production data, a comment-shaped
    instruction or a provider transcript past review.

    Attributes:
        task: Task slug, matching the directory under `prompts/tasks/`.
        prompt_version: Prompt version directory, for example `v1`.
        output_schema: Output model class name the response must satisfy.
        call_index: 0 for the first attempt, 1 for the single permitted repair.
        response_file: Response path relative to the prompt tree; never absolute or escaping.
        usage: Recorded usage, or `None` when the fixture recorded none.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    task: str = Field(pattern=TASK_PATTERN)
    prompt_version: str = Field(pattern=PROMPT_VERSION_PATTERN)
    output_schema: str = Field(pattern=OUTPUT_SCHEMA_PATTERN)
    call_index: int = Field(ge=0)
    response_file: str = Field(min_length=1)
    usage: ManifestUsage | None = None

    @field_validator("response_file")
    @classmethod
    def _relative_inside_prompt_tree(cls, value: str) -> str:
        """Reject a response path that is absolute, escaping or not a manifest-style path.

        Args:
            value: Raw `response_file` value from the manifest.

        Returns:
            The unchanged value when it stays inside the prompt tree.

        Raises:
            ValueError: If the path is empty, absolute, contains `..` or backslashes, or has no
                parts. A manifest path is a repository path written with forward slashes.
        """
        if "\\" in value:
            raise ValueError("response_file must use forward slashes")
        path = PurePosixPath(value)
        if path.is_absolute() or not path.parts or ".." in path.parts:
            raise ValueError("response_file must be a relative path inside the prompts directory")
        return value

    @property
    def key(self) -> ResolutionKey:
        """Return the exact resolution key this entry answers.

        Returns:
            `(task, prompt_version, output_schema, call_index)`.
        """
        return (self.task, self.prompt_version, self.output_schema, self.call_index)


class PromptManifest(BaseModel):
    """The authoritative index of prompt assets and scripted responses (plan section 7).

    Ordering and uniqueness are enforced, not assumed: a manifest that is not sorted by its key, or
    that declares the same key twice, fails validation. Deterministic order keeps diffs reviewable
    and makes "which response answered this key" a dictionary lookup rather than a search.

    Attributes:
        manifest_version: Version of the manifest document shape; only `1` exists.
        description: Short review note explaining the index; JSON has no comments.
        entries: Every indexed response, sorted by `ManifestEntry.key` and unique on it.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    manifest_version: Literal[1]
    description: str = Field(min_length=1)
    entries: tuple[ManifestEntry, ...]

    @model_validator(mode="after")
    def _ordered_and_unique(self) -> Self:
        """Reject duplicate keys and an order a reviewer cannot rely on.

        Returns:
            The validated manifest.

        Raises:
            ValueError: If two entries share a key, or the entries are not sorted by key. Both
                would make the authoritative index ambiguous or its diffs meaningless.
        """
        keys = [entry.key for entry in self.entries]
        if len(set(keys)) != len(keys):
            raise ValueError("manifest entries must have a unique resolution key")
        if keys != sorted(keys):
            raise ValueError(
                "manifest entries must be sorted by "
                "(task, prompt_version, output_schema, call_index)"
            )
        return self


def load_prompt_manifest(prompts_root: Path = PROMPTS_ROOT) -> PromptManifest:
    """Read and validate the manifest that indexes every scripted response.

    Args:
        prompts_root: Directory holding `manifest.json` and `tasks/`.

    Returns:
        The validated manifest.

    Raises:
        MissingFixtureError: If the manifest file is absent.
        pydantic.ValidationError: If the document has an unknown field, an invalid key shape, a
            duplicate key or entries out of the documented order.
    """
    manifest_path = prompts_root / MANIFEST_FILENAME
    if not manifest_path.is_file():
        raise MissingFixtureError(f"prompt manifest not found at {manifest_path}")
    return PromptManifest.model_validate_json(manifest_path.read_bytes())


def _key_text(key: ResolutionKey) -> str:
    """Render an exact resolution key for a setup-error message.

    Args:
        key: `(task, prompt_version, output_schema, call_index)`.

    Returns:
        One line naming every key component, so a broken fixture set is diagnosed without guessing
        which part missed.
    """
    task, prompt_version, output_schema, call_index = key
    return (
        f"task={task!r} prompt_version={prompt_version!r} "
        f"output_schema={output_schema!r} call_index={call_index}"
    )


def _require_strict_model_subclass(output_schema: object) -> None:
    """Reject an output schema that is not a `StrictModel` subclass at run time.

    `generate` is typed for a `StrictModel` subclass, so this cannot fail from typed code; it is a
    programming error in an untyped or reflective caller, and `generate` documents the
    `TypeError`. The guard takes `object` on purpose: checking a value whose static type is already
    `type[StrictModel]` would be a redundant check, while checking at the boundary truly is not.

    Args:
        output_schema: Whatever the caller supplied as the proposal model.

    Raises:
        TypeError: If the value is not a class, or not a `StrictModel` subclass.
    """
    if not isinstance(output_schema, type) or not issubclass(output_schema, StrictModel):
        raise TypeError("output_schema must be a StrictModel subclass")


def _declares_pin(document: Mapping[str, object]) -> bool:
    """Report whether one JSON object carries the repin placeholder marker.

    Args:
        document: A decoded JSON object.

    Returns:
        True when any key starts with `$`. This adapter reserves that prefix for placeholder
        syntax, so a response that writes one declares a placeholder instead of a value that could
        be kept silently.
    """
    return any(key.startswith("$") for key in document)


def _contains_pin(value: object) -> bool:
    """Report whether one decoded response declares a repin placeholder anywhere.

    Args:
        value: JSON-decoded value to inspect, at any depth.

    Returns:
        True when some object in the value carries a `$`-prefixed key. The request context is
        read only for a response that declares one, so every other family is untouched.
    """
    if isinstance(value, dict):
        document = cast("dict[str, object]", value)
        if _declares_pin(document):
            return True
        return any(_contains_pin(item) for item in document.values())
    if isinstance(value, list):
        return any(_contains_pin(item) for item in cast("list[object]", value))
    return False


def _field_lines(context: str) -> Iterator[tuple[str, str]]:
    """Yield the top-level `field: value` pairs one rendered request context carries, in order.

    The adapter reads the request only to answer a declared placeholder or to select a recorded
    case, so it reads what the engine rendered and nothing else: a heading, a list item, an
    indented continuation and a field without a value are not fields. The value is kept exactly as
    rendered — no stripping and no case change — because a resolved pin must equal the engine's
    own text for its exact comparison to pass.

    Args:
        context: Prompt-ready request context the engine rendered. Untrusted text: a value is
            never logged or echoed in an error.

    Yields:
        Every field name and its rendered value, in render order.
    """
    for line in context.splitlines():
        # A heading, a list item and an indented continuation are not top-level fields: a passage
        # excerpt is rendered indented and JSON-quoted precisely so its text cannot open one.
        if not line or line[0] in {" ", "\t", "-", "#"}:
            continue
        name, separator, value = line.partition(REQUEST_FIELD_SEPARATOR)
        if not separator or re.fullmatch(REQUEST_FIELD_PATTERN, name) is None:
            continue
        yield name, value


def _request_fields(context: str) -> Mapping[str, str]:
    """Read the top-level `field: value` lines one rendered request context carries.

    Args:
        context: Prompt-ready request context the engine rendered. Untrusted text: a value only
            ever reaches the proposal field one reviewed fixture placeholder named.

    Returns:
        The rendered fields keyed by name. A field the context does not carry is absent rather
        than defaulted.

    Raises:
        PinResolutionError: If the request renders the same field twice. A committed response
            cannot say which copy it meant, and choosing one would be a silent default.
    """
    fields: dict[str, str] = {}
    for name, value in _field_lines(context):
        if name in fields:
            raise PinResolutionError(
                f"the request renders field {name!r} more than once, so a repin placeholder "
                "cannot name one value"
            )
        fields[name] = value
    return fields


def _stated_field(context: str, name: str) -> str | None:
    """Return the first value the engine rendered for one request field, or `None`.

    A recorded case is selected by a fact the engine states about the operation, so the first
    occurrence is the one that counts: the assessor context states the attempt's ordinal and its
    assistance level above the submitted answer, and the answer is the only part of that context a
    learner writes. A later duplicate line can therefore only be answer or passage text, so
    ignoring it is what stops an answer from choosing which recorded judgement the attempt
    receives. A family whose context does not keep the engine's own facts ahead of the text it did
    not author must not be selected this way.

    Args:
        context: Prompt-ready request context the engine rendered. Untrusted text.
        name: Request field the family is selected by.

    Returns:
        The first rendered value, unchanged, or `None` when the request states no such field.
    """
    for field, value in _field_lines(context):
        if field == name:
            return value
    return None


def _passage_items(context: str) -> tuple[Mapping[str, str], ...]:
    """Read every permitted passage one rendered lesson context states.

    The engine renders one passage per block under `permitted_passages:`: a leading `- name: value`
    line and two-space-indented continuation lines, with each excerpt JSON-quoted so a newline in
    passage text cannot open a field. The block is read only to answer a declared passage
    placeholder, which needs the rendered identifiers, the display locator and, when the fixture
    states the rule its claim rests on, the passage's own words.

    Args:
        context: Prompt-ready request context the engine rendered. Untrusted text: a rendered value
            stays out of every error.

    Returns:
        One mapping of rendered field name to exact rendered value per passage, in render order. A
        context that states no permitted-passage block yields no items, which the caller refuses
        rather than defaulting.

    Raises:
        PinResolutionError: If a passage states one field twice, or states a line that is not a
            `name: value` field. An item a placeholder cannot address unambiguously is a fixture
            defect, not a value to guess at.
    """
    items: list[dict[str, str]] = []
    item: dict[str, str] | None = None
    in_block = False
    for line in context.splitlines():
        if not in_block:
            in_block = line == PASSAGE_SECTION
            continue
        # A blank line, a heading and another unindented field all end the block: the engine writes
        # the closing data sentence after it, and no passage is rendered past that point.
        if not line or line[0] not in {" ", "-"}:
            break
        if line.startswith("- "):
            if item is not None:
                items.append(item)
            item = {}
            _store_passage_field(item, line[2:])
        elif item is not None:
            if not line.startswith("  "):
                break
            _store_passage_field(item, line[2:])
    if item is not None:
        items.append(item)
    return tuple(items)


def _store_passage_field(item: dict[str, str], text: str) -> None:
    """Add one rendered `name: value` passage line to the passage being read.

    Args:
        item: Fields read for this passage so far, which the line joins.
        text: One passage line without its leading `- ` or its indentation.

    Raises:
        PinResolutionError: If the line is not a `name: value` field or repeats a field name. Two
            values for one name would make a placeholder's target ambiguous, and the engine states
            each rendered field once.
    """
    name, separator, value = text.partition(REQUEST_FIELD_SEPARATOR)
    if not separator or re.fullmatch(REQUEST_FIELD_PATTERN, name) is None:
        raise PinResolutionError(
            "a permitted passage renders one `name: value` field per line, and the request states "
            "a line that is not one"
        )
    if name in item:
        raise PinResolutionError(
            f"a permitted passage renders field {name!r} twice, so a repin placeholder cannot "
            "name one value"
        )
    item[name] = value


@dataclass(frozen=True, slots=True)
class _PassagePin:
    """A placeholder that reads one rendered field of one rendered permitted passage.

    Attributes:
        field: Passage field the placeholder echoes, one of `PASSAGE_PIN_FIELDS`.
        selector_field: Rendered passage field the authored selector compares against.
        selector_value: Authored selector value the one selected passage must hold or state.
    """

    field: str
    selector_field: str
    selector_value: str


def _placeholder_target(placeholder: Mapping[str, object]) -> str | _PassagePin:
    """Validate one placeholder object's shape and return what it reads.

    Args:
        placeholder: JSON object the response wrote where an engine-owned value belongs.

    Returns:
        The top-level request field name the placeholder echoes, which matches
        `REQUEST_FIELD_PATTERN`, or the `_PassagePin` naming a passage field and its selector.

    Raises:
        PinResolutionError: If the object declares an unknown key, is not `{"$pin": "<field>"}` or
            `{"$pin": "<passage-field>", "$of": {"<passage-field>": "<value>"}}`, or names a
            field a request cannot render or a passage cannot state. The rule has two shapes and no
            fallback value, a second selector or a non-string name, and no refusal echoes the
            untrusted rendered value it saw.
    """
    if set(placeholder) not in ({PIN_KEY}, {PIN_KEY, PASSAGE_PIN_KEY}):
        raise PinResolutionError(
            f"a repin placeholder declares exactly the {PIN_KEY!r} key, and the "
            f"{PASSAGE_PIN_KEY!r} selector when it reads a permitted passage"
        )
    name = placeholder.get(PIN_KEY)
    if not isinstance(name, str) or re.fullmatch(REQUEST_FIELD_PATTERN, name) is None:
        raise PinResolutionError(
            f"a repin placeholder's {PIN_KEY!r} value must name a request field matching "
            f"{REQUEST_FIELD_PATTERN}"
        )
    if PASSAGE_PIN_KEY not in placeholder:
        return name
    selector = placeholder.get(PASSAGE_PIN_KEY)
    if not isinstance(selector, dict) or len(cast("Mapping[str, object]", selector)) != 1:
        raise PinResolutionError(
            f"a passage repin placeholder's {PASSAGE_PIN_KEY!r} value states exactly one rendered "
            "passage field and the authored value it holds"
        )
    document = cast("Mapping[str, object]", selector)
    selector_field = next(iter(document))
    selector_value = document[selector_field]
    if (
        selector_field not in PASSAGE_FIELDS
        or not isinstance(selector_value, str)
        or not selector_value
    ):
        raise PinResolutionError(
            f"a passage repin placeholder selects one of {', '.join(PASSAGE_FIELDS)} by a "
            "non-empty authored value"
        )
    if name not in PASSAGE_PIN_FIELDS:
        raise PinResolutionError(
            f"a passage repin placeholder echoes one of {', '.join(PASSAGE_PIN_FIELDS)}, and "
            f"{name!r} is not an identifier or address a proposal names"
        )
    return _PassagePin(field=name, selector_field=selector_field, selector_value=selector_value)


def _passage_states_target(item: Mapping[str, str], target: _PassagePin) -> bool:
    """Report whether one rendered passage answers a placeholder's authored selector.

    An identifier or address is compared exactly. A text selector is answered by the passage whose
    own words state the authored phrase, decoded from the JSON-quoted form the engine renders, so a
    phrase that spans a line break in the source is written and compared as the reader sees it.

    Args:
        item: One rendered passage's fields.
        target: Passage field to read and the selector that names the passage.

    Returns:
        True when this passage is the one the selector names.

    Raises:
        PinResolutionError: If the rendered excerpt is not a JSON string. A passage whose text
            cannot be read is a fixture defect, not a passage that fails to match.
    """
    rendered = item.get(target.selector_field)
    if rendered is None:
        return False
    if target.selector_field != PASSAGE_TEXT_FIELD:
        return rendered == target.selector_value
    decoded: object = json.loads(rendered)
    if not isinstance(decoded, str):
        raise PinResolutionError(
            f"a permitted passage renders {PASSAGE_TEXT_FIELD} as a JSON string, and the request "
            "states something else"
        )
    return target.selector_value in decoded


def _rendered_passage(target: _PassagePin, context: str) -> str:
    """Return the exact passage field one placeholder's authored selector names.

    Args:
        target: Passage field to echo and the selector that names the passage.
        context: Prompt-ready request context the engine rendered.

    Returns:
        The selected passage's field value, unchanged.

    Raises:
        PinResolutionError: If the request renders no permitted-passage block, no passage answers
            the authored selector, more than one does, or the selected passage does not render the
            field the placeholder echoes. There is no fallback to the first, the nearest or the
            fixture's own literal value.
    """
    items = _passage_items(context)
    if not items:
        raise PinResolutionError(
            "the response pins a permitted passage, but the request renders no permitted-passage "
            f"block under {PASSAGE_SECTION!r}"
        )
    matches = [item for item in items if _passage_states_target(item, target)]
    if not matches:
        raise PinResolutionError(
            "the response pins a permitted passage by "
            f"{target.selector_field}={target.selector_value!r}, but no permitted passage of the "
            "request answers it"
        )
    if len(matches) > 1:
        raise PinResolutionError(
            f"the request renders {len(matches)} permitted passages that answer "
            f"{target.selector_field}={target.selector_value!r}, so a repin placeholder cannot "
            "name one passage"
        )
    value = matches[0].get(target.field)
    if value is None:
        raise PinResolutionError(
            f"the selected permitted passage does not render field {target.field!r}, so the "
            "placeholder cannot read it"
        )
    return value


def _pinned_text(placeholder: Mapping[str, object], fields: Mapping[str, str], context: str) -> str:
    """Return the exact request text one placeholder names, or refuse when the request lacks it.

    Args:
        placeholder: Validated-shape placeholder object from the response.
        fields: Top-level fields the request rendered.
        context: Prompt-ready request context, read only for a passage placeholder.

    Returns:
        The field's value, unchanged.

    Raises:
        PinResolutionError: If the request does not carry the named field or passage. There is no
            fallback to another field, to the fixture's own literal or to an empty value.
    """
    target = _placeholder_target(placeholder)
    if isinstance(target, _PassagePin):
        return _rendered_passage(target, context)
    value = fields.get(target)
    if value is None:
        raise PinResolutionError(
            f"the response pins request field {target!r}, but the request does not carry it"
        )
    return value


def _resolve_pins(payload: object, context: str) -> object:
    """Replace every declared repin placeholder with the value the request carries.

    Args:
        payload: JSON-decoded response body, before strict schema validation.
        context: Prompt-ready request context the engine rendered.

    Returns:
        The value with each placeholder object replaced by the named request field's exact text. A
        response without a placeholder is returned unchanged, so no other family is affected.

    Raises:
        PinResolutionError: If a placeholder is malformed or ambiguous, or names a field the request
            does not carry.
    """
    if not _contains_pin(payload):
        return payload
    fields = _request_fields(context)

    def repin(value: object) -> object:
        if isinstance(value, dict):
            document = cast("dict[str, object]", value)
            if _declares_pin(document):
                return _pinned_text(document, fields, context)
            return {key: repin(item) for key, item in document.items()}
        if isinstance(value, list):
            return [repin(item) for item in cast("list[object]", value)]
        return value

    return repin(payload)


def _validate[ProposalT: StrictModel](
    output_schema: type[ProposalT],
    response_text: str,
    rule: BusinessRule | None,
    context: str,
) -> ProposalT | FailureKind:
    """Run one response text through the documented validation path.

    The path is parse JSON, resolve any declared repin placeholder from the request, validate the
    strict output model, then apply the task's business rule (plan section 7). Only a closed failure
    kind is reported: the text is untrusted (T09), so no exception message derived from it may reach
    a caller.

    Args:
        output_schema: Strict proposal model the response must satisfy.
        response_text: Raw fixture text standing in for provider output.
        rule: Business rule for the task, or `None` when the task has none.
        context: Prompt-ready request context, read only to answer a declared placeholder.

    Returns:
        The validated proposal, or the kind of the first step that failed.

    Raises:
        PinResolutionError: If a declared placeholder cannot be resolved from the request. It
            propagates rather than becoming a `FailureKind`, because it is a fixture defect.
    """
    try:
        payload: object = json.loads(response_text)
    except ValueError:
        # The decode error is reduced to a kind, so neither its message nor the text propagates.
        return "json_syntax"
    # Resolution runs before schema validation: the placeholder stands where an engine-owned
    # identifier belongs, and the resolved value is what the strict model must accept exactly.
    resolved = _resolve_pins(payload, context)
    try:
        proposal = output_schema.model_validate(resolved)
    except ValidationError:
        # Pydantic's error echoes input values, so it is reduced to a kind and discarded.
        return "schema"
    if rule is None:
        return proposal
    try:
        rule(proposal)
    except ValueError:
        return "business_rule"
    return proposal


def _recorded_usage(entry: ManifestEntry) -> Usage:
    """Return the usage one fixture recorded, or an honest unknown record (T30).

    Args:
        entry: Manifest entry for a consulted call, whose `usage` is optional.

    Returns:
        The recorded figures unchanged, with `unknown` derived from whether any figure is missing,
        or `Usage(unknown=True)` when the fixture recorded no usage at all. Never zeros.
    """
    if entry.usage is None:
        return Usage(unknown=True)
    return entry.usage.to_usage()


def _summed_tokens(figures: Sequence[int | None]) -> int | None:
    """Sum one token figure across the calls a generation made.

    Args:
        figures: The same figure from every call, in call order.

    Returns:
        The total when every call reported the figure, otherwise `None`; an unreported figure stays
        unknown rather than becoming zero (T30).
    """
    reported = [figure for figure in figures if figure is not None]
    if len(reported) != len(figures):
        return None
    return sum(reported)


def _summed_cost(figures: Sequence[Decimal | None]) -> Decimal | None:
    """Sum the recorded cost across the calls a generation made.

    Args:
        figures: Recorded cost from every call, in call order.

    Returns:
        The exact total when every call recorded a cost, otherwise `None`. A partial total would
        understate spend, so it is reported as unknown instead (T30).
    """
    reported = [figure for figure in figures if figure is not None]
    if len(reported) != len(figures):
        return None
    return sum(reported, Decimal(0))


def _aggregate_usage(reported: Sequence[Usage]) -> Usage:
    """Combine the usage of every call one generation made into one operation-level record.

    Args:
        reported: One `Usage` per call, in call order, including the calls that failed validation.

    Returns:
        A record summing each figure the calls all reported and leaving the rest `None` with
        `unknown=True`.

    Raises:
        ValueError: If no call was reported, which would mean a generation made no request.
    """
    if not reported:
        raise ValueError("a generation must report usage for at least one call")
    input_tokens = _summed_tokens([usage.input_tokens for usage in reported])
    output_tokens = _summed_tokens([usage.output_tokens for usage in reported])
    cost = _summed_cost([usage.cost for usage in reported])
    unknown = input_tokens is None or output_tokens is None or cost is None
    return Usage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost=cost,
        unknown=unknown,
    )


@dataclass(frozen=True, slots=True)
class _Generation[ProposalT: StrictModel]:
    """Internal record of one scripted generation that reached a validated proposal.

    It exists because two callers need different parts of the same run: `generate` returns the
    proposal and its usage, while `stream` also needs the first response text to replay as the
    provisional draft. Both therefore share one validation path and one read of each fixture.

    Attributes:
        output: Parsed and validated proposal.
        reported: Usage of every consulted call, in call order, including failed attempts.
        repairs: Repair calls used, equal to the successful call index.
        responses: Raw response text of every consulted call, in call order. Untrusted text: it is
            only replayed or re-validated, never logged.
    """

    output: ProposalT
    reported: tuple[Usage, ...]
    repairs: int
    responses: tuple[str, ...]


def _provisional_answer_text(response_text: str) -> str:
    """Return the draft answer text a recorded response streams, or empty when it holds none.

    The deltas a consumer shows must be the text the model actually wrote, even when that response
    then fails validation: a provisional answer that was quietly corrected is exactly the case
    ADR-010 warns about. So this reads the response as data rather than validating it, and an
    unparseable response yields no provisional text instead of an error here — validation decides
    what happens next.

    Args:
        response_text: Raw recorded response standing in for provider output. Untrusted text: it is
            never logged, and it is not interpreted as anything but a JSON document.

    Returns:
        The `answer_text` value when the response is a JSON object carrying a non-empty string under
        that name, otherwise an empty string.
    """
    try:
        payload: object = json.loads(response_text)
    except ValueError:
        return ""
    if not isinstance(payload, dict):
        return ""
    # The mapping came from parsed JSON, so its keys are strings; narrowing keeps the lookup typed
    # without asserting anything about the value, which is still untrusted.
    document = cast("dict[str, object]", payload)
    answer = document.get("answer_text")
    return answer if isinstance(answer, str) else ""


def _delta_chunks(text: str) -> tuple[str, ...]:
    """Split one answer into the fixed-width chunks a scripted stream replays.

    The split is by code point and not by byte, so an answer containing non-ASCII text is never cut
    inside a character; and because the width is a module constant, two runs of the same fixture
    produce the same event sequence. Concatenating the chunks always returns `text` exactly.

    Args:
        text: Answer text to split; empty yields no chunk.

    Returns:
        The consecutive chunks, each `DELTA_CHARS` code points wide except possibly the last.
    """
    return tuple(text[start : start + DELTA_CHARS] for start in range(0, len(text), DELTA_CHARS))


class ScriptedTutorStream:
    """Deterministic replay of one recorded tutor answer as the D-14 stream.

    It is built already validated: the gateway resolved and checked the response, so every event
    here comes from the same recorded answer. Iteration yields the provisional deltas and then the
    one terminal result; `close` ends the stream where it is, which is how a dropped connection
    leaves an interrupted draft instead of a final answer. It reads no clock, sleeps not at all,
    opens no socket and keeps no state between iterations, so two runs produce the same events.

    Attributes:
        delta_text: Provisional text the deltas are cut from.
        result: The validated result the terminal event carries.
    """

    def __init__(self, *, delta_text: str, result: ModelResult[TutorProposal]) -> None:
        """Prepare the replay of one validated generation.

        Args:
            delta_text: Draft answer text to stream as provisional deltas; empty for a draft that
                carried no readable answer, which yields deltas for nothing and the result alone.
            result: The validated proposal and its provenance the terminal event carries.
        """
        self._delta_text = delta_text
        self._result = result
        self._closed = False

    @property
    def delta_text(self) -> str:
        """Return the provisional text this stream replays.

        Returns:
            The draft answer text, which may differ from the final answer after a repair.
        """
        return self._delta_text

    @property
    def result(self) -> ModelResult[TutorProposal]:
        """Return the validated result the terminal event will carry.

        Returns:
            The generation's result, before it is emitted.
        """
        return self._result

    def __iter__(self) -> Iterator[TutorStreamEvent]:
        """Yield the provisional deltas and then exactly one terminal validated result.

        Returns:
            An iterator whose deltas come first and whose last value, when the stream was not
            closed, is the single `TutorStreamResult`.
        """
        # A closed stream stays closed: a retry resumes the draft rather than replaying this one.
        if self._closed:
            return
        for ordinal, text in enumerate(_delta_chunks(self._delta_text), start=1):
            # A close during iteration (a disconnect) must stop before the next delta, so the
            # consumer's collected text is a genuine prefix of the provisional answer.
            if self._closed:
                return
            yield TutorTextDelta(ordinal=ordinal, text=text)
        if not self._closed:
            yield TutorStreamResult(result=self._result)

    def close(self) -> None:
        """Stop the stream without producing a terminal result, as a disconnect does."""
        self._closed = True


class ScriptedGateway:
    """Deterministic model gateway that answers from the committed prompt manifest.

    The gateway is stateless between calls: it reads the manifest once, resolves one response per
    attempt and returns a validated proposal. It has no store here, so an invalid result can never
    be committed by this adapter; the engine's change-set path is the only write route (ADR-002).

    Attributes:
        prompts_root: Absolute prompt tree the gateway resolves against.
        prompt_version: Pinned prompt version; part of every resolution key.
    """

    def __init__(
        self,
        prompts_root: Path = PROMPTS_ROOT,
        prompt_version: str = DEFAULT_PROMPT_VERSION,
        business_rules: Mapping[str, BusinessRule] | None = None,
    ) -> None:
        """Load the manifest and pin the prompt version this gateway resolves.

        The prompt version is a constructor argument because `generate` has no prompt-version
        parameter (Engine Spec section 2.2) yet resolution is keyed on it: the deployment pins the
        version, exactly as it pins the model, and the operation run records the resolved one.

        Args:
            prompts_root: Directory holding `manifest.json` and `tasks/`; defaults to the committed
                `roleward/prompts` tree.
            prompt_version: Prompt version to resolve, for example `v1`.
            business_rules: Semantic rules keyed by task slug, each run after schema validation.

        Raises:
            MissingFixtureError: If the manifest is absent.
            ValueError: If `prompt_version` is not a `v<n>` version string.
            pydantic.ValidationError: If the manifest document is malformed, unordered or holds a
                duplicate key.
        """
        if re.fullmatch(PROMPT_VERSION_PATTERN, prompt_version) is None:
            raise ValueError(
                f"prompt_version {prompt_version!r} must match {PROMPT_VERSION_PATTERN}"
            )
        self._prompts_root = prompts_root.resolve()
        self._prompt_version = prompt_version
        self._business_rules: Mapping[str, BusinessRule] = dict(business_rules or {})
        manifest = load_prompt_manifest(self._prompts_root)
        self._entries: Mapping[ResolutionKey, ManifestEntry] = {
            entry.key: entry for entry in manifest.entries
        }

    def capabilities(self) -> Capabilities:
        """Return the static capability record for the fixture-backed backend.

        Returns:
            `SCRIPTED_CAPABILITIES`, whose `probed` field is False because the record is a
            declaration rather than a measurement against a live provider.
        """
        return SCRIPTED_CAPABILITIES

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Replay the recorded tutor answer as the D-14 provisional-then-final stream.

        The recorded response is validated before the stream is returned, because this adapter holds
        the whole answer already: there is no provider to wait on and no partial response to
        interpret. The deltas are still provisional by contract — the terminal
        `TutorStreamResult` is the only value a caller may commit — and a consumer that closes the
        stream early keeps an interrupted draft rather than a final answer (ADR-010). The static
        capability record keeps `supports_streaming=False`, because replaying a recorded answer is
        not streaming a generation and claiming otherwise would overstate what this backend tested.

        Args:
            task: Task slug; only `tutor` has a recorded stream, because it is the engine's one
                streamed surface.
            context: Prompt-ready engine context. Untrusted data (T09): never logged or echoed, and
                read only to answer a repin placeholder a recorded answer declares (ADR-005
                amendment); text inside it cannot change the stream or any other validation.
            limits: Generation budget; `max_repairs` bounds the validation attempts exactly as it
                does for `generate`.

        Returns:
            A stream that yields the recorded draft as fixed-width deltas and then exactly one
            validated result.

        Raises:
            NotImplementedError: When the task is not `tutor`, because no recorded stream exists
                and the tutor transport itself is S4-02's work.
            MissingFixtureError: If no entry, prompt asset or response file answers the exact key.
            ModelGatewayError: `ErrorCode.INVALID_MODEL_OUTPUT` when the response and the single
                permitted repair both fail the validation path, so no terminal result exists.
        """
        if task != STREAM_TASK:
            raise NotImplementedError(
                f"the scripted gateway has no recorded stream for task {task!r}; the tutor stream "
                "contract is S4-02 and the recorded streamed task is 'tutor'"
            )
        generation = self._generate(task, TutorProposal, limits, context)
        # The deltas come from the first consulted response, so a repaired answer can differ from
        # the provisional text exactly as ADR-010 warns; only the terminal result is authoritative.
        provisional = _provisional_answer_text(generation.responses[0])
        return ScriptedTutorStream(
            delta_text=provisional,
            result=self._result(task, generation.output, generation.reported, generation.repairs),
        )

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Return the validated proposal recorded for the exact resolution key.

        Args:
            task: Fixture task slug, for example `contract-probe`.
            context: Prompt-ready engine context. Untrusted data (T09): it is never logged or
                echoed, and it is read only to answer a repin placeholder a recorded response
                declares (ADR-005 amendment). Resolving one reproduces a value the prompt already
                stated, and the engine still compares it exactly, so no context text can relax a
                check.
            output_schema: Strict proposal model the response must satisfy; its `__name__` is part
                of the resolution key.
            limits: Generation budget. `max_repairs` bounds the attempts; the token limits are
                recorded for the caller, because the offline gateway never tokenises and never
                truncates a fixture — a truncated fixture would no longer be the recorded output.

        Returns:
            The parsed proposal with its prompt and model version, the usage reported by every
            consulted call, and the number of repair calls used.

        Raises:
            MissingFixtureError: If no entry, prompt asset or response file answers the exact key.
            PinResolutionError: If a response declares a repin placeholder the request cannot
                answer; that is a fixture defect, not model output.
            ModelGatewayError: `ErrorCode.INVALID_MODEL_OUTPUT` when the response and the single
                permitted repair both fail the validation path.
            TypeError: If `output_schema` is not a `StrictModel` subclass, which is a programming
                error in the calling engine code rather than model output.
        """
        # A bad request type is a programming error, so it is rejected before any fixture is read.
        _require_strict_model_subclass(output_schema)
        generation = self._generate(task, output_schema, limits, context)
        return self._result(task, generation.output, generation.reported, generation.repairs)

    def _generate[ProposalT: StrictModel](
        self,
        task: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
        context: str,
    ) -> _Generation[ProposalT]:
        """Run the documented validation path for one exact key, with at most one repair.

        Shared by `generate` and `stream` so a streamed answer is validated by the same code, with
        the same logging and the same redaction, as a non-streamed one. Only closed failure kinds
        and the key reach the log and the error, never the response text (T09).

        Args:
            task: Fixture task slug; selects the business rule and the error details.
            output_schema: Strict proposal model the response must satisfy.
            limits: Generation budget; `max_repairs` bounds the attempts.
            context: Prompt-ready request context, read only to resolve a declared placeholder or
                to select the recorded case the request names.

        Returns:
            The validated proposal, the usage of every consulted call, the repair count and the
            raw response text of each consulted call in call order.

        Raises:
            MissingFixtureError: If no entry, prompt asset or response file answers an exact key, or
                if a request-selected family records no case the request states.
            PinResolutionError: If a declared placeholder cannot be resolved from the request.
            ModelGatewayError: When every permitted attempt fails validation.
        """
        rule = self._business_rules.get(task)
        reported: list[Usage] = []
        responses: list[str] = []
        failure_kinds: list[FailureKind] = []
        # The recorded case is selected once per generation: the repair call continues with the same
        # case's next call index, so the attempt the request states cannot change mid-generation.
        recorded_case = self._recorded_case(task, output_schema.__name__, context)
        # Index 0 is the first attempt and index 1 the single permitted repair; index 2 is
        # never read, which is why the manifest can index an unreachable tripwire response.
        for call_index in range(limits.max_repairs + 1):
            entry = self._entry(task, recorded_case, call_index)
            reported.append(_recorded_usage(entry))
            response_text = self._response_text(entry)
            responses.append(response_text)
            outcome = _validate(output_schema, response_text, rule, context)
            if isinstance(outcome, StrictModel):
                return _Generation(
                    output=outcome,
                    reported=tuple(reported),
                    repairs=call_index,
                    responses=tuple(responses),
                )
            failure_kinds.append(outcome)
        # Only closed failure kinds and the key reach the log and the error, never the text.
        self._log_failure(task, output_schema.__name__, failure_kinds)
        raise ModelGatewayError(
            ErrorCode.INVALID_MODEL_OUTPUT,
            f"model output for task {task!r} did not satisfy {output_schema.__name__} after "
            f"{len(failure_kinds)} attempt(s) at prompt version {self._prompt_version!r}",
            details={
                "task": task,
                "prompt_version": self._prompt_version,
                "output_schema": output_schema.__name__,
                "attempts": len(failure_kinds),
                "failure_kind": failure_kinds[-1],
            },
        )

    def _result[ProposalT: StrictModel](
        self,
        task: str,
        output: ProposalT,
        reported: Sequence[Usage],
        repairs: int,
    ) -> ModelResult[ProposalT]:
        """Build the successful result and record one safe log line.

        Args:
            task: Fixture task slug.
            output: Validated proposal.
            reported: Usage of every call this generation made, in call order.
            repairs: Repair calls used, equal to the successful call index.

        Returns:
            The result carrying the aggregated usage.
        """
        usage = _aggregate_usage(reported)
        _LOGGER.info(
            "model_gateway.generate task=%s prompt_version=%s output_schema=%s repairs=%d "
            "usage_unknown=%s",
            task,
            self._prompt_version,
            output.__class__.__name__,
            repairs,
            usage.unknown,
        )
        return ModelResult(
            output=output,
            prompt_version=self._prompt_version,
            model_version=SCRIPTED_CAPABILITIES.model,
            usage=usage,
            repairs=repairs,
        )

    def _log_failure(
        self, task: str, output_schema: str, failure_kinds: Sequence[FailureKind]
    ) -> None:
        """Record one safe log line for a generation that exhausted its attempts.

        Args:
            task: Fixture task slug.
            output_schema: Output model class name.
            failure_kinds: Failure kind per attempt, in call order. Only these closed values are
                logged; no prompt, context or model text is ever attached to a record.
        """
        _LOGGER.warning(
            "model_gateway.generate_invalid task=%s prompt_version=%s output_schema=%s attempts=%d "
            "failure_kinds=%s",
            task,
            self._prompt_version,
            output_schema,
            len(failure_kinds),
            ",".join(failure_kinds),
        )

    def _recorded_case(self, task: str, output_schema: str, context: str) -> str:
        """Return the registered output-schema name whose recorded case this request selects.

        Args:
            task: Fixture task slug the caller asked for.
            output_schema: Output model class name the caller asked for.
            context: Prompt-ready request context the engine rendered. Untrusted text.

        Returns:
            The caller's own name for a task that selects no case, or the selected case's own
            registered name when the caller asked for a request-selected family's base schema.

        Raises:
            MissingFixtureError: If the family records no case for the value the request states, or
                if the request states none at all. Refusing is the rule: the alternative would
                judge an attempt with a recorded judgement written for another attempt.
        """
        family = REQUEST_SELECTED_FAMILIES.get(task)
        # A caller that names one of the case schemas asks for that case explicitly, which is how
        # the I4.02 probe suite resolves the rejection cases; only the family's own base name
        # selects a case from the request.
        if family is None or output_schema != family.base_schema:
            return output_schema
        stated = _stated_field(context, family.field)
        if stated is None:
            raise MissingFixtureError(
                f"task {task!r} selects its recorded cases by request field {family.field!r}, but "
                f"the request states no such field at prompt version {self._prompt_version!r}; "
                f"registered values are {family.registered_values} under {self._prompts_root}"
            )
        case = family.selected(stated)
        if case is None:
            raise MissingFixtureError(
                f"no fixture response for task {task!r} prompt_version "
                f"{self._prompt_version!r} selects request field {family.field!r} at a registered "
                f"value under {self._prompts_root}; registered values are "
                f"{family.registered_values}"
            )
        return case.output_schema

    def _entry(self, task: str, output_schema: str, call_index: int) -> ManifestEntry:
        """Resolve one response by its exact key, without any fallback.

        Args:
            task: Fixture task slug.
            output_schema: Output model class name.
            call_index: Attempt index the caller needs.

        Returns:
            The entry that answers this exact key.

        Raises:
            MissingFixtureError: If no entry has this key. There is no nearest match, no other
                prompt version and no other call index to borrow (ADR-005).
        """
        key: ResolutionKey = (task, self._prompt_version, output_schema, call_index)
        entry = self._entries.get(key)
        if entry is None:
            raise MissingFixtureError(
                f"no fixture response for {_key_text(key)} under {self._prompts_root}"
            )
        return entry

    def _response_text(self, entry: ManifestEntry) -> str:
        """Read the recorded model text for one entry after checking both of its assets exist.

        Args:
            entry: Manifest entry selected for the exact key.

        Returns:
            The response file content, unparsed: parsing belongs to the validation path.

        Raises:
            MissingFixtureError: If the prompt asset or the response file is absent. A manifest
                that points at nothing is a broken fixture set, not model output.
        """
        prompt_path = (
            self._prompts_root / "tasks" / entry.task / entry.prompt_version / PROMPT_FILENAME
        )
        if not prompt_path.is_file():
            raise MissingFixtureError(
                f"missing prompt asset for {_key_text(entry.key)}: {prompt_path}"
            )
        # The response is read only after both assets exist, so a broken index cannot look valid.
        response_path = self._prompts_root / entry.response_file
        if not response_path.is_file():
            raise MissingFixtureError(
                f"missing response file for {_key_text(entry.key)}: {response_path}"
            )
        return response_path.read_text(encoding="utf-8")
