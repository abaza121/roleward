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
  manifests/splits.v1.json         # added by D3: 24 pairing IDs and their locked split
  scenarios/<scenario-id>/         # added by D2: the first scenario directory
    manifest.json                  # sha256 and bytes per file, synthetic marker, notes
    job.txt                        # synthetic job advert, untrusted text
    candidate.txt                  # synthetic candidate claims, untrusted text
    constraints.json               # preparation constraints, parsed JSON
    review-corrections.json        # reviewer corrections, parsed JSON
    answers/<name>.txt             # one assessment answer per file
    sources/<name>.md              # one source passage per file
    pack.json                      # the scenario's source-pack manifest, parsed JSON
  annotations/<scenario-id>/        # added by D2: gold labels, never read by the loader
  adversarial/                     # added with the adversarial content
```

`evaluations/scenarios/`, `evaluations/annotations/` and `evaluations/adversarial/` appear when
their first content lands, because an empty directory cannot be committed without a placeholder
file, and a placeholder would itself have to be a frozen fixture. Until then `check-fixtures`
reports zero scenarios and exits 0. Only scenario directories belong directly under `scenarios/`:
a stray file there — `.gitkeep` included — is reported as a problem, not skipped.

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
| `pack.json` | Parsed JSON; the source-pack contract arrives with E1. |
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
are read only by evaluation tests and reviewer tooling, and the model never sees them; D3 adds the
source scan that proves no runtime module references them.

D3 also owns the split registry and the reviewer protocol. Neither exists yet; this file describes
the freezing mechanism only.

## Commands

```bash
cd backend
uv run python -m roleward.dev check-fixtures
uv run python -m roleward.dev check-fixtures --evaluations-root /path/to/evaluations
uv run pytest tests/invariants/test_fixtures_frozen.py -q
```

`check-fixtures` verifies every scenario directory under `scenarios/`, prints one JSON summary line
and exits non-zero on drift:

```json
{"command": "check-fixtures", "problems": [], "scenarios": 0, "status": "clean"}
```

`scenarios` counts the scenario directories found, `problems` holds one message per drifted
scenario or stray file with the scenario name and file path, and `status` is `"clean"` or
`"drift"`. `--evaluations-root` checks a copy of the tree, which is how a reviewer inspects a
candidate change without touching the repository.

## What D2 and D3 add

- **D2 — golden scenario content:** `scenarios/backend-01/` with the job, candidate, constraints,
  corrections, three answers, source passages and `pack.json`, plus its `manifest.json`, and
  `annotations/backend-01/` with the gold labels. D2 also adds the `.gitattributes` rule above.
- **D3 — splits and review protocol:** `manifests/splits.v1.json` with all 24 pairing IDs and their
  locked assignment, a minimal held-out scenario, the label-isolation test, and the reviewer
  protocol section of this file.
