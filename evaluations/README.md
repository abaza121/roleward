# Evaluation fixtures

`evaluations/` is the reviewed fixture root (D-08, [ADR-003](../docs/decisions/ADR-003-toolchain-and-versions.md)).
Scenario content and gold labels live here so they can never sit on the runtime path by accident:
`backend/tests/fixtures/` holds only unit-level JSON, and nothing under `roleward/**` reads a
scenario at request time.

This directory is data plus one schema. The loader is
[`backend/roleward/dev/fixtures.py`](../backend/roleward/dev/fixtures.py) and the command is
`uv run python -m roleward.dev check-fixtures`.

## Layout

```text
evaluations/
  README.md                        # this file
  manifests/scenario.v1.json       # JSON Schema for one scenario manifest
  manifests/splits.v1.json         # 24 pairing IDs and their locked split
  scenarios/<scenario-id>/         # scenario directories; names are <family>-<nn> at I0
    manifest.json                  # sha256 and bytes per file, synthetic marker, notes
    job.txt                        # synthetic job advert, untrusted text
    candidate.txt                  # synthetic candidate claims, untrusted text
    constraints.json               # preparation constraints, parsed JSON
    review-corrections.json        # reviewer corrections, parsed JSON
    answers/<name>.txt             # one assessment answer per file
    sources/<name>.md              # one source passage per file
    pack.json                      # the scenario's source-pack manifest, validated by E1
    citations.json                 # typed citation records, passages and snapshots
  annotations/<scenario-id>/        # gold labels, never read by the loader or any runtime module
  adversarial/                     # added with the adversarial content
```

Two scenario directories existed at I0: `backend-01`, D2's golden development scenario with every
optional input, and `gameplay-01`, D3's deliberately minimal held-out scenario (job, candidate and
constraints only). The I2–I4 milestone adds a third, `i2-i4`, the synthetic objective corpus behind
lesson, pack and retrieval work: four objective packs (API reliability, idempotency, DI lifetimes,
distributed systems), fifteen exact passages, eight labelled questions covering adequate, missing,
conflicting and version-sensitive cases, and a rights/access state per source. It is a seed, not a
gold benchmark: it is smaller than LKRES §10's 12 packs, 24 questions and three domains, and the
corpus manifest records that honestly rather than implying coverage it does not have. A scenario
does not need every file in the layout: the manifest decides what the set contains, and an absent
optional input is absence, not drift. `adversarial/` appears when its first content lands, because
an empty directory cannot be committed without a placeholder file, and a placeholder would itself
have to be a frozen fixture. Only scenario directories belong directly under `scenarios/`: a stray
file there — `.gitkeep` included — is reported as a problem, not skipped.

`evaluations/inference/` is the paired inference-analysis benchmark registry (INF-C01):
`analysis-manifest.json` names the synthetic analysis cases over these frozen scenarios with their
tuning or held-out split, and `analysis-expectations.json` holds the gold labels, exact span
alternatives, genuine unknowns and prohibited outputs. It is a sibling of `scenarios/`, not a
scenario directory, so `check-fixtures` never parses it as one;
`tests/invariants/test_infer_cases.py` validates both documents, their agreement with the locked
pairings, and every recorded span against the frozen bytes.

## Manifest contract

Every scenario directory has exactly one `manifest.json`. Its shape is
[`manifests/scenario.v1.json`](manifests/scenario.v1.json), and the loader validates that shape
before reading any fixture content:

| Field | Meaning |
| --- | --- |
| `synthetic` | Always the literal `true`. No real person, employer, learner, CV or job advert. |
| `created_at` | RFC 3339 date-time with a timezone offset: when the set was frozen. |
| `notes` | Reviewer note. May be empty; never personal data, a secret or a URL. |
| `files` | Map of canonical scenario-relative POSIX path to `{"sha256": <64 lowercase hex>, "bytes": <integer>}`. At least one entry. |

The manifest is closed: an unknown field, a missing field, a malformed digest, a negative byte
count, a non-synthetic set or a timestamp without a timezone fails the scenario rather than being
ignored. A scenario is identified by its directory name, so the manifest does not name itself and
`manifest.json` is never a `files` entry.

### Freezing rule

**Changing a fixture means updating its manifest in the same commit.** A test recomputes every hash,
so a scenario whose content and manifest disagree fails the default suite as well as
`check-fixtures`. `check-fixtures` never rewrites a manifest: a changed hash stays a reviewed
decision, exactly as `check-migrations` keeps a changed Alembic revision a reviewed decision.

### Hash contract

`sha256` and `bytes` describe the file **exactly as stored**: binary read, no newline translation,
no decoding, no normalisation, so `bytes` is a byte count and not a character count. This is
stricter than `check-migrations`, which normalises CRLF because a revision is Python source; a
fixture's annotated spans and citation offsets are only meaningful over the bytes a reviewer
hashed.

A repository-level `.gitattributes` rule pins `evaluations/**` to `-text`, so a Windows checkout with
`core.autocrlf=true` keeps the committed bytes; `git check-attr text -- <path>` reports `unset` for a
fixture. The same file pins `*.json` to `text eol=lf`, which keeps the committed JSON Schema stable
across platforms. A checkout that still rewrites a fixture's bytes fails the hash check rather than
silently verifying a different file.

### File-set rule

Both directions are checked:

- a file the manifest lists but that is absent fails, naming the file and the scenario;
- a file present but not listed fails the same way. **Dotfiles are not exempt.** If a scenario
  needs `.gitkeep` or any other placeholder, it must be listed and hashed like any other file;
  otherwise it is drift. The loader silently skips nothing.

### Path-safety rule

A manifest entry is rejected when it is empty, absolute (POSIX or a Windows drive), uses a
backslash, carries a control character, is not canonical (`''`, `.` or `..` component), names the
manifest itself, names an `annotations` component, or resolves outside the scenario directory or
outside `evaluations/scenarios/`. Lexical rules are applied before any file is opened, and
containment is checked on the resolved path. A symbolic link anywhere inside a scenario is rejected,
because the hashed bytes would otherwise live outside the reviewed tree.

## Typed inputs

`load_scenario` returns `ScenarioInputs`, whose text and JSON values come from the bytes that were
verified:

| Path | Typed as |
| --- | --- |
| `job.txt` | `str`, untrusted text. An instruction inside an advert stays data. |
| `candidate.txt` | `str`, untrusted self-report text. |
| `constraints.json` | `JourneyConstraints` when the document matches B3's journey contract, otherwise parsed JSON plus a note explaining why. |
| `review-corrections.json` | Parsed JSON; the corrections file is a scenario-level collection, not one contract record. |
| `pack.json` | `LessonSourcePack` (E1): status, coverage facets, selected snapshots and unresolved facets. |
| `citations.json` | Closed `CitationManifest`: `citations` (`Citation`), `passages` (`SourceSpan`, keyed by span ID because the E1 span model carries no identifier field) and `snapshots` (`SourceSnapshot`). |
| `answers/<name>.txt` | `str`, keyed by `<name>`. |
| `sources/<name>.md` | `str`, keyed by `<name>`. |

A manifest entry outside that table is listed in `unknown_entries` and never loaded: a new input
shape is added to the loader deliberately, not through a fixture arriving unnoticed. Unknown files
are only reachable at all when the manifest lists them, because an unlisted file already fails.

`constraints.json` validates as `JourneyConstraints` when it carries the journey shape, for example:

```json
{
  "mode": "career_transition",
  "starts_on": "2026-01-05",
  "duration_weeks": 8,
  "week_capacity_minutes": [600, 600, 600, 600, 600, 600, 600, 600],
  "total_cap_minutes": 4800
}
```

A fixture that carries another representation is still valid: the parsed JSON is kept as
`constraints_document` and `constraints_note` records the reason the contract did not apply.

## Read-only and label isolation

The loader opens scenarios for reading only: it never writes, creates, moves or deletes a file, and
it reads nothing outside `evaluations/scenarios/`. `annotations/` and `adversarial/` are outside its
reach, and any manifest entry naming `annotations` is rejected before a file is opened. Annotations
are read only by evaluation tests and reviewer tooling, and the model never sees them.

Isolation is proved, not asserted, by `tests/invariants/test_label_isolation.py`. It scans every
module under `backend/roleward/` for a path into the annotations tree — a path join, an `open`, a
`glob` or a `read_text` whose argument names the directory — and passes on the loader's rejection
rule, which names `annotations` without building a path. It also checks that verifying and loading
the real tree opens no file under `evaluations/annotations/`, using an audit hook on `open` with a
positive control that the hook sees a real annotation read, and that the loader still rejects an
`annotations` manifest entry, here for the held-out scenario.

## Split registry

`manifests/splits.v1.json` enumerates all 24 job/profile pairings of Engine Spec §8.1 — three
families × two job variants × four candidate profiles — with one locked assignment each. Fixture
content lands over several milestones; the registry exists so the assignment cannot drift while it
does.

| Field | Meaning |
| --- | --- |
| `version` | Registry version, `1` today. The file name carries it: `splits.v1.json`. |
| `locked_at` | RFC 3339 date-time with a timezone offset: when the split was locked. |
| `split_rule` | The rule in prose, so an assignment can be judged without reading the tests. |
| `families` | Family slug to its label, its two job variants (with `A`/`B`) and its four profile labels. |
| `entries` | The 24 pairings, sorted by `pairing_id`, each naming its family, job, job variant, profile and one assignment, plus the scenario that carries content when one does. |
| `assignments_hash` | `sha256` of the frozen content, with the prose stating exactly what was hashed. |

A pairing identifier reads `<family>.<job>.profile-<index>`, for example
`backend.api-senior.profile-2`, so the entry's other fields are visible in the identifier and a
transposed entry fails the lint test instead of moving a pairing between groups.

Per family, job variant A against profiles 1 and 2 is `dev`, job variant B against profiles 3 and 4
is `heldout`, and the remaining cross-group pairings are `exploratory`: six, six and twelve. Two
pairings carry content at I0 — `backend.api-senior.profile-2` (`scenarios/backend-01`) and
`gameplay.unreal-multiplayer.profile-3` (`scenarios/gameplay-01`, minimal and unlabelled). The rest
arrive with I1-03 and L5-01; a pairing without content is planned, not missing.

### Freezing and versioning

The recorded digest is `sha256` over canonical JSON of the registry document with `locked_at` and
`assignments_hash` removed: UTF-8, object keys sorted, entries in stored (sorted) order, no
insignificant whitespace, no ASCII escaping. `locked_at` records when the lock happened rather than
what was locked; everything else, including `split_rule` and `families`, is covered.

`tests/invariants/test_splits.py` recomputes that digest, and it also pins version 1's digest as a
literal outside the registry. The two gates catch different mistakes: the recomputation catches an
edit that left the hash alone, and the pin catches a self-consistent edit that rewrote the
registry's own hash while keeping version 1. **A changed assignment is a new version**: a new
`splits.v2.json` with its own `version`, `locked_at` and digest, plus its own pinned digest in that
test. The v1 file is never edited, and a v2 must not restate v1's assignments differently.

## Reviewer protocol

A fixture is only useful if the reviewer's judgement is recorded somewhere the runtime cannot reach
and disagreement survives. Those records live in `annotations/<scenario-id>/`; this section is the
process that produces them.

### Who annotates

One technical reviewer per scenario, who knows the target role family well enough to judge its
requirements, prerequisite order and assessment answers. A second reviewer grades the held-out
assessment examples independently where feasible, and adjudication happens before any result is
reported (Engine Spec §8.1). At I0 one scenario is annotated, `backend-01`; the minimal held-out
`gameplay-01` is deliberately unlabelled, because a held-out pairing must exist without development
content. Annotations are JSON, have no schema version of their own yet, and are never hashed by a
scenario manifest: a label is review evidence, not fixture content.

### What is labelled

| File | Content |
| --- | --- |
| `requirements.json` | Requirements with exact spans, a `basis` that marks each one explicit or inferred, the mapped skill, the priority, the review status, and the statements deliberately excluded from the requirement set. |
| `gaps.json` | Gap classification per requirement — `supported`, `unknown`, `transferable_needs_validation` or `confirmed_learning_gap` — with the spans and the rationale, keeping an unstated requirement *unknown* rather than a confirmed gap. |
| `rubric.json` | Rubric criteria as statements, and the expected outcome per answer (`met`, `partially_met`, `insufficient_evidence`) and per criterion (`met`, `not_met`), with the assistance level recorded separately. |
| `expected-evidence.json` | The acceptable claim-to-requirement mapping, the permitted passage with its exact spans, the citations, and the evidence expectations. |
| `notes.json` | Reviewer notes: untrusted-content labels, coverage questions, version-conflict pairs, open items and the span convention. |

Also recorded, in those files: alternatives wherever a mapping or a label has more than one
acceptable reading, permitted prerequisite edges with their direction (never an inferred edge
presented as a requirement), and the supporting and irrelevant passages for a requirement or an
answer so retrieval can be scored against them.

Spans are zero-based code-point offsets into the UTF-8-decoded fixture text with an exclusive end,
the convention Engine Spec §3.2 fixes, and every span is resolved against the frozen bytes by a
test: an offset is reviewable only while it stays exact.

### How disagreement is recorded

Never as a forced single truth. A contested label keeps the acceptable alternatives and a reviewer
note saying why they differ; adjudication, when needed before reporting, is recorded in
`notes.json` with both positions and the decision. A test that resolves spans does not adjudicate
meaning: two acceptable mappings can both be valid, and the annotation says so.

### What the model may see

Fixture content only: the job advert and candidate text, the constraints, the answers, the sources
and the pack. Never `annotations/`, never an adjudicated answer and never a gold rubric outcome.
Held-out gold labels are not used in retrieval, prompts or memory (Engine Spec §8.1), and the
loader's rejection rule plus the isolation tests are what keep that true.

### How splits are locked

`locked_at` and `assignments_hash` record the lock, and the tests above enforce it. Tuning happens
on `dev` pairings only; held-out cases run after prompts and policies freeze, and a change to the
dataset itself is a new registry version rather than a quiet edit (Engine Spec §8.2 step 7). A
held-out pairing is never converted into a development one by editing the registry.

### How a scenario is retired

Retirement removes content; it never edits it in place. Record the reason first — in the scenario's
`notes.json` and the commit message — then delete the scenario directory and its annotations in one
commit, and change the registry's content link only through a new registry version. The pairing
keeps its assignment, because the split is about the job and the candidate profile, not about which
scenario file currently represents them. If only the labels are wrong, correct the annotations and
say what changed; if the content itself is wrong, retire the scenario id and add a new one, and
never reuse an id. A frozen manifest is never rewritten to make a stale file look current.

### Reviewer checklist

Every annotation change is signed by the commit that makes it; the reviewer works through this list
first:

- [ ] every requirement carries an exact span and a `basis`; an inference is labelled as one
- [ ] excluded statements are listed, including any injected instruction treated as data
- [ ] acceptable mappings recorded, with alternatives where more than one reading is defensible
- [ ] prerequisite edges are permitted and directed, and no inferred edge is presented as knowledge
- [ ] gap classifications keep `unknown` distinct from `confirmed_learning_gap`
- [ ] rubric outcomes recorded per answer and criterion, with assistance level separate
- [ ] supporting and irrelevant passages named for the requirements that need them
- [ ] no real person, employer, URL, secret or personal data anywhere in the fixture or the labels
- [ ] `uv run python -m roleward.dev check-fixtures` reports zero problems
- [ ] `uv run pytest tests/invariants/test_label_isolation.py -q` passes

## Commands

```bash
cd backend
uv run python -m roleward.dev check-fixtures
uv run python -m roleward.dev check-fixtures --evaluations-root /path/to/evaluations
uv run python -m roleward.dev hash-pack --scenario backend-01
uv run pytest tests/invariants/test_fixtures_frozen.py -q
uv run pytest tests/invariants/test_manifest_determinism.py -q
uv run pytest tests/invariants/test_splits.py tests/invariants/test_label_isolation.py -q
```

`check-fixtures` verifies every scenario directory under `scenarios/`, prints one JSON summary line
and exits non-zero on drift:

```json
{"command": "check-fixtures", "problems": [], "scenarios": 2, "status": "clean"}
```

`scenarios` counts the scenario directories found, `problems` holds one message per drifted
scenario or stray file with the scenario name and file path, and `status` is `"clean"` or
`"drift"`. `--evaluations-root` checks a copy of the tree, which is how a reviewer inspects a
candidate change without touching the repository.

`hash-pack` reprints a scenario's deterministic source-pack hash and exits non-zero when the stored
digest disagrees with the recomputed one:

```json
{"command": "hash-pack", "hash": "79fe8546…", "pack": "pack:01a24276-…", "problems": [], "status": "clean"}
```

The hash is the canonical payload hash — C2's canonical JSON encoder over `LessonSourcePack` with no
timestamp, absolute path or platform separator — so it is identical across processes, platforms and
input order, and one changed byte changes it. The stored file is that canonical byte string plus
exactly one trailing newline, which is what `manifest.json` hashes; the command never rewrites a file,
so re-sealing a changed pack stays a reviewed edit.

## Provenance

- **D2 — golden scenario content:** `scenarios/backend-01/` with the job, candidate, constraints,
  corrections, three answers, source passages and `pack.json`, plus its `manifest.json`, and
  `annotations/backend-01/` with the gold labels. D2 also adds the `.gitattributes` rule above.
- **D3 — splits and review protocol:** `manifests/splits.v1.json` with all 24 pairing IDs and their
  locked assignment, the minimal held-out `scenarios/gameplay-01/`, the split and label-isolation
  tests, and the split registry and reviewer protocol sections of this file.

E2 adds source passages and deterministic manifests to these scenarios. It must keep every existing
manifest entry hashing the same bytes (or update the manifest in the same commit), must not change
the split registry, and must not add labels: annotations stay reviewer-only.
