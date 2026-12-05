# CP8 seed pre-review — input to the owner's technical review

Reviewer: Orca read-only review worker (`task_ca9c40b970a6`) on lane `comber`.
Date: 2026-12-05. Base: `447bcab`. No repository file was written by the review.

This is an input to CP8, not the gate. The owner's named technical reviewer decides what
to accept. No cited reference was opened offline; treat the licence and revision notes as
unverified rather than as a licence review.

---

# CP8 pre-review — I1.03 canonical skill seed (input to the human review, not the gate)

Summary: I read the seed, loader, seed tests, IDD §2/§3.2/§3.3/§3.5, LKRES §10, ADR-004 and the CP7
I1 decisions, loaded the committed seed, and ran the 20 seed invariant tests (all pass), touching no
repository file. The mechanical shape, determinism and DI disambiguation are sound — 43 entries, one
ambiguous surface `di` with the right two owners, no duplicate IDs, labels or alias claims — but I
found one false technical claim in a definition, one provenance citation that does not support its
definition, unverifiable OWASP versions, over-generic single-owner aliases, a normalisation rule the
loader implements differently from ADR-004 and `ids.py`, and evidence thinner than applicability for
ten entries. Left for the human reviewer: four fixes before the status flip (reduction definition,
schema-design provenance, the flip procedure across three test assertions, CSRF definition) plus the
lower-risk corrections listed below; no blocker prevents CP8 starting.

Base 447bcab, lane `C:/Users/abaza/orca/workspaces/roleward/comber`. Read: `knowledge_seed.v1.json`,
`runtime/knowledge_seed.py`, `tests/invariants/test_i1_skill_seed.py`, IDD §2/§3.2/§3.3/§3.5,
LKRES §10, ADR-004, `docs/decisions/index.md` (F-03, ambiguous-entities decision),
`migrations/versions/0004_i1_records.py`, `adapters/persistence/sqlite/metadata.py`, and the two
frozen scenarios' `job.txt`/`candidate.txt` (no annotations or held-out labels read).

Evidence: `pytest tests/invariants/test_i1_skill_seed.py` → 20 passed in 0.19 s (Python 3.14.3,
`PYTHONDONTWRITEBYTECODE=1 -p no:cacheprovider`; this worktree has no `.venv`, so a sibling
worktree's pinned interpreter was used read-only). Loader run against the committed bytes; JSON
structure and surface analysis scripted. `git status --porcelain` empty before and after; no
repository file written, no commit, no network command.

Mechanical count: 43 entries (42 `skill:`, 1 `concept:`), backend 16 / CUDA 13 / game 14; 87 aliases
(2 per entry, 3 on ASP.NET Core DI); 129 normalised surfaces (43 labels + 86 aliases); exactly one
ambiguous surface. No duplicate JSON keys, no missing or extra fields, every ID ≤ 39 chars, no
non-ASCII byte in the file.

## Verdicts

| # | Area | Verdict | Entry IDs that drive it |
|---|---|---|---|
| 1 | Shape and status | pass (data) / concern (status flip) | whole document; `skill:aspnet-core-dependency-injection` |
| 2 | DI disambiguation | pass | `skill:dependency-injection`, `skill:constructor-injection`, `skill:aspnet-core-dependency-injection`, `concept:dependency-inversion-principle` |
| 3 | Definition quality | concern | `skill:gpu-reduction-kernel-design`, `skill:csrf-defence`, `skill:relational-schema-design`, `skill:aspnet-core-dependency-injection` |
| 4 | Provenance and licence | concern | `skill:relational-schema-design`, `skill:gameplay-input-buffering`, `skill:session-authentication`, `skill:csrf-defence`, `skill:api-idempotency`, `skill:rest-resource-modelling` |
| 5 | Applicability | concern | `skill:cuda-kernel-launch-configuration`, `skill:gpu-memory-coalescing`, `skill:mixed-precision-numerics`; six Unity/Godot-backed game entries |
| 6 | Aliases | concern | `rollback`, `atomic operations`, `optimistic concurrency control`, `session management`, `spatial partitioning`, both `DI` contexts |
| 7 | Resolver readiness | concern | `normalise_surface`, `shared_entities()`, `canonical_aliases`/`canonical_entries` |
| 8 | Coverage honesty | concern | absent C#/.NET, distributed systems, network-cost profiling, runbooks |

No blocker prevents the CP8 review from starting. Four concerns must be closed before the reviewer
flips `review_status` (fixes 1–4 below); the rest are corrections a reviewer can accept as wording
or provenance debt.

## 1. Shape and status — pass on the data, concern on the flip

The document is coherent: `document`/`version`/`comment`/`change_note` agree with
`knowledge_seed.py`, `review_status` is `pending_review`, and all three domains are declared with a
scope. Every entry carries `id`, `label`, `definition`, `domain`, `applicability`, `alias_contexts`
and `provenance`; the change note's "42 skills and one concept" matches the data exactly; no entry is
misplaced by domain. Nothing in the file is padded to reach the 30–60 bound.

What blocks a reviewer from flipping status cleanly:

- **The flip is not "one document value".** The loader docstring and
  `test_the_contract_status_is_the_documents_review_status` say it is, but three assertions hard-code
  the pre-review status: `test_i1_skill_seed.py:259` (`document["review_status"] ==
  KnowledgeStatus.PENDING_REVIEW.value`), `:289` (`entity.status is PENDING_REVIEW`) and `:530`
  (`catalog.review_status is PENDING_REVIEW`). Flipping the data fails all three, so the CP8 change
  is data plus test edits. I confirmed the seed itself loads and projects `accepted` unchanged when
  flipped in memory, so the code needs no change.
- **No per-entry decision.** `SeedDocument.review_status` is one value projected onto all 43
  entities, so accepting 42 and rejecting one is impossible without deleting the entry. That is a
  real constraint on the review, not a defect.
- **No reviewer or date in the document.** `canonical_entries.reviewed_at` exists in the 0004 schema,
  but the seed JSON has no reviewer/decision field, so the review record will live only in git and
  the database, never in the reviewed file itself.

## 2. DI disambiguation — pass

Verified by loading, not by reading: four separate entries, correctly typed — dependency injection
`technique`, constructor injection `technique`, ASP.NET Core DI `framework_implementation`, and the
Dependency Inversion Principle as a `concept:` with `principle`, which the loader cannot project into
`Skill`. The catalog's only ambiguous surface is `di`, with exactly two owners
(`skill:aspnet-core-dependency-injection` and `skill:dependency-injection`) whose contexts and senses
differ, so resolution defers rather than merging. The DIP definition explicitly contrasts itself with
DI ("a different question from how an object receives its collaborators"), and constructor injection
is separated from DI by "required collaborators as constructor arguments". Nothing collapses.

Two limits a reviewer should know:

- The phrase **"dependency injection"** used in a .NET sense cannot be recorded as ambiguous: the
  loader rejects an alias that normalises to another entry's label, and a label belongs to one entry.
  So a .NET requirement saying "dependency injection" resolves unambiguously to the generic
  technique, and only the bare `DI` form surfaces the ambiguity.
- "Four DI senses" in the `change_note` is four DI-related entries across three `sense` values. The
  typing is right; the wording overstates the count of distinct sense values.

## 3. Definition quality — concern

Thirty-nine of 43 definitions are specific, in the repository's own voice and distinguishable from
their neighbours. Good examples: `concept:dependency-inversion-principle`,
`skill:constructor-injection`, `skill:http-conditional-requests`, `skill:lag-compensation`'s
sibling `skill:network-lag-compensation`, `skill:network-state-synchronisation`,
`skill:transaction-isolation`, `skill:game-loop-timing` versus `skill:fixed-timestep-physics`,
`skill:shared-memory-tiling`. I found no marketing language and no passage that reads as a copied
taxonomy line, though that claim is not machine-verifiable (see "could not verify").

Defects:

- **`skill:gpu-reduction-kernel-design`** — "so synchronisation and memory traffic grow with the
  logarithm of the data rather than with the thread count." The number of tree steps and barriers is
  logarithmic; global memory traffic is linear in the input (each element is read once) and shared
  memory traffic is not logarithmic either. As written the definition teaches something false.
- **`skill:csrf-defence`** — the definition describes only a synchroniser-token check ("a value that
  the authorised page could read"), while the label claims the defence area, which also covers
  `SameSite` cookie policy and origin checks. Either the definition should name the class of defences
  and the token as one of them, or the label should narrow.
- **`skill:relational-schema-design`** — "each fact is stored once" (normalisation) is asserted with
  no basis in the cited reference (see area 4); it is accurate as a definition but unsupported as
  written.
- **`skill:aspnet-core-dependency-injection`** — "letting the framework construct controllers,
  middleware and hosted services". Controllers and hosted services are constructed from the
  container; conventional middleware is constructed once at startup from the root provider and takes
  scoped services through `InvokeAsync` parameters. Worth a wording fix, low risk.

## 4. Provenance and licence — concern

Structure is uniform and complete: publisher, reference, version, licence and `permission_basis` on
all 43 entries; `retrieved_on` null everywhere, consistent with the offline milestone and the
module's own rule. Bases split 31 documentation / 5 book / 4 open licence / 3 specification. I found
no entry that claims a redistribution right it does not have — every licence is "citation only" or a
named open licence, and nothing reproduces text. Problems, in order of severity:

- **`skill:relational-schema-design`** cites "PostgreSQL Documentation, Data Definition". That chapter
  documents DDL, keys and constraints; it establishes the "relationships enforced by the database"
  half of the definition and nothing about normalisation. The claim needs a reference that discusses
  normal forms (a database-design text), or the definition must drop "each fact is stored once".
- **`skill:gameplay-input-buffering`** cites "Game Feel: A Game Designer's Guide to Virtual
  Sensation, input and responsiveness" — "input and responsiveness" is a topic, not a chapter or
  section, so the reference cannot be opened to the claimed passage.
- **`skill:session-authentication` and `skill:csrf-defence`** state `version: "Cheat sheet at time of
  review"` with `retrieved_on: null`. The reviewed revision of the OWASP cheat sheet is therefore
  unidentifiable, which is the one thing a provenance record must fix. Same class, lower risk:
  `skill:network-state-synchronisation`/`skill:network-lag-compensation` ("Article as published on
  the community wiki", no date) and `skill:client-side-prediction` ("Article series", no date).
- **`skill:api-idempotency`** anchors an "idempotency keys" alias in RFC 9110 §9.2.2, which defines
  idempotent methods and says nothing about request keys (that is an IETF Internet-Draft). Either
  drop the alias or cite the basis that establishes it.
- **`skill:rest-resource-modelling`** cites RFC 9110 §9 (method definitions) for resource modelling;
  the citation supports safety/repeatability of methods but not the resource-shaped-API claim.
- **`publisher` field semantics drift**: `skill:dependency-inversion-principle` and
  `skill:gameplay-input-buffering` record the author where the others record the imprint, and
  `skill:save-state-serialisation` records "Godot Engine documentation" (the reference) as publisher.
  Cosmetic, but it weakens a field a reviewer is meant to check.
- **`permission_basis` classification** is consistent for books, specifications and open licences, but
  the four web-article entries (`skill:dependency-injection`, `skill:fixed-timestep-physics`,
  `skill:client-side-prediction`, and the Valve pair) sit in `documentation_reference` while the
  magazine column is `book_reference`. Defensible; the reviewer should confirm the rule rather than
  discover it entry by entry.

## 5. Applicability — concern

Nine entries carry a version range; all satisfy the loader rule that a range needs a technology. Five
are feature-anchored and correct in kind: unified memory `CUDA 6+`, graph capture `CUDA 10+`,
ASP.NET Core `6+ (net6.0)`, and the three RFC 9110 ranges. Not stale in a misleading way: PostgreSQL
17, Unity 6, Godot 4.x and ASP.NET Core 8 are current enough that no resolver decision turns on them.

Concerns:

- **Arbitrary floors.** `skill:cuda-kernel-launch-configuration`, `skill:gpu-memory-coalescing` and
  `skill:mixed-precision-numerics` all claim "CUDA 11 and later" with no feature that starts at 11;
  coalescing and launch configuration are not version-dependent. A resolver filtering by `CUDA 10`
  would wrongly report the skill as inapplicable. `skill:mixed-precision-numerics` also cites a
  CUDA 8-era article while claiming 11+, so applicability and provenance disagree. Either drop these
  three ranges or state the change that justifies them.
- **Evidence narrower than applicability.** 22 entries have no technology qualifier, yet ten rest on
  one product's documentation only: the six Unity/Godot-backed game entries
  (`skill:frame-budget-profiling`, `skill:object-pooling-allocation-control`,
  `skill:animation-state-machine-authoring`, `skill:level-of-detail-management`,
  `skill:asset-streaming-and-memory-budget`, `skill:save-state-serialisation`) plus
  `skill:concurrency-fundamentals` (Java Tutorials), `skill:background-job-processing` (RabbitMQ) and
  `skill:relational-schema-design` (PostgreSQL). The references are instances of the practice, not
  evidence that the practice generalises; that is acceptable for a reviewed citation, but a reviewer
  should accept it knowingly rather than assume each entry has domain-wide support.
- **`skill:aspnet-core-dependency-injection`** version range `6+` against a reference of "ASP.NET Core
  8 documentation" is fine, but the reviewer should confirm the floor is the reviewed version rather
  than the documented one.

## 6. Aliases — concern

87 aliases, all with a context and a `Sense`, no duplicate normalised surface except `di`, no alias
taking another entry's label, no entry repeating its own label (all four rules verified by loading).
Seven aliases are single-token (`DI` ×2, `DIP`, `ECS`, `LOD`, `rollback`, `broadphase`). The
problems are semantic, not mechanical:

- **Generic aliases with one owner resolve confidently wrong.** The catalog's index is keyed by
  surface only; domain is reachable through `by_id` but is not part of the index, and `rollback`
  (game netcode) would answer a backend requirement about transaction/savepoint rollback,
  `atomic operations` (CUDA) a database atomicity requirement, `optimistic concurrency control`
  (`skill:http-conditional-requests`) a relational or in-memory concurrency requirement,
  `session management` (`skill:session-authentication`) a database or game-session requirement,
  `spatial partitioning` (`skill:broad-phase-collision-detection`) a storage-partitioning
  requirement, and `memory budgeting` (`skill:asset-streaming-and-memory-budget`) a server budget.
  These six are the ones I would ask the reviewer to narrow or scope, because they are the aliases
  most likely to attach the wrong skill to a real requirement without reporting ambiguity.
- **Circular contexts on `DI`.** `skill:dependency-injection`'s context is "…where the composition
  technique, not a product container, is meant" and `skill:aspnet-core-dependency-injection`'s is
  "…where the framework container is meant". Each restates the intended meaning, which is the answer
  the resolver is trying to find; the ASP.NET context at least names the product. The ambiguity
  report is still correct (two owners, different senses), so this is a context-quality problem for
  I1.13 rather than a data conflict.
- **Substring hazards.** A normalised substring matcher would map the label "ASP.NET Core dependency
  injection" onto "dependency injection" and treat "DIP" as containing "DI". Whole-surface, token-
  boundary matching is required in I1.13 and should be stated as a resolver rule.
- **`skill:gpu-profiling-with-nsight-compute`** claims the tool name "Nsight Compute" as an alias of
  a skill, while IDD §3.2 models tools as `Technology`. Consistent with the `Sense.TOOL` member, but
  it is a namespace a later technology vocabulary will want.

## 7. Resolver readiness — concern

What I1.13 already has: a deterministic normaliser (`normalise_surface`), a surface index that
includes labels as well as aliases (129 keys), a stable ambiguity report (one surface: `di`, owners
sorted by ID, each with context and sense), and identifier lookup.

What it does not have, or has inconsistently:

- **Normalisation rule mismatch.** The loader applies NFKC → `casefold` → whitespace collapse
  (`knowledge_seed.py:131`). ADR-004:42, `metadata.py:270` and the 0004 migration comment (:118) all
  say "NFKC, ASCII lowercase, collapsed whitespace", and `contracts/ids.py:88` actually uses
  `.lower()`. So the repository documents one rule, implements it twice differently, and the loader's
  own docstring argues for the third variant. All current surfaces are ASCII (zero non-ASCII bytes),
  so today the keys coincide and no data is wrong; a future alias containing `ß`, a Greek final
  sigma or `İ` would produce different keys in the loader and in `ids.py`. I1.13 must not choose by
  accident: make one function authoritative, and correct the three comments.
- **Context and sense are dropped on projection.** `_project` (`knowledge_seed.py:473`) reduces
  aliases to their text, so `Skill`/`Concept` lose the context and sense that make deferral
  explainable. The catalog keeps them; anything built from `shared_entities()` does not.
- **The 0004 schema has nowhere structured to put them.** `canonical_aliases` is
  (alias, canonical_id, catalog_version, status, note, created_at) — no context, sense or domain;
  `canonical_entries` has no domain or applicability column. Its alias comment says the value is
  "stored already normalised … by the seed loader", but the loader hands on display text, so a naive
  adapter would store "ETag validation" into a column documented as a normalised key. Either I1.13
  writes `normalise_surface(text)` and puts context/sense/domain into `note`/`provenance` JSON, or a
  later migration owns those fields. That decision belongs in I1.13, but CP8 should know the reviewed
  data is richer than the table that will hold it.
- **The ambiguity report is not persisted.** It is derivable from ≥2 alias rows sharing a key, but
  without context/sense columns the shortlist cannot be explained from the database.

## 8. Coverage honesty — concern

Per domain: backend 16, CUDA 13, game 14; no entry looks like padding — each is a distinct practice,
mechanism or framework facility, and the CUDA set in particular is coherent rather than quota-filling.
Against the two frozen scenarios I read:

- **backend-01** asks for reliable HTTP API design (covered by `skill:rest-resource-modelling`,
  `skill:api-idempotency`, `skill:http-conditional-requests`, `skill:http-retry-with-backoff`),
  C#/.NET (not covered at all — the seed contains no "C#" and no ".NET" outside "ASP.NET"), and
  runbooks/incident operation (not covered). Concurrency, SQL, sessions, CSRF and logging are
  covered. The gap that matters is C#: the Engine Spec reference scenario explicitly says "seed
  canonical C#, concurrency and API design concepts", and `SeedEntry.id` accepts only `SkillId` or
  `ConceptId`, so a technology can never be seeded by this card. CP8 should record that C# will be
  resolved by a `Technology` node later, not by this seed.
- **gameplay-01** asks for replication and authority (`skill:network-state-synchronisation`), tick
  order (only elapsed-time handling in `skill:game-loop-timing`), object lifecycle
  (`skill:object-pooling-allocation-control`), and network-cost/bandwidth profiling (not covered —
  `skill:frame-budget-profiling` is CPU/GPU via the Unity Profiler, and "bandwidth" appears only
  inside an alias context). The scenario is Unreal; no game entry names Unreal, and six of fourteen
  game entries cite a single engine's manual.
- **CUDA** is the thinnest evidence base for *use*: neither committed scenario exercises it, so 13 of
  43 entries (30%) will be reviewed for accuracy but never exercised by the frozen fixture. Honest,
  if stated; not padded.
- `Skill.level_descriptors` is empty on all 42 skills, and the seed has no field to carry it, so the
  canonical set cannot yet distinguish depth. Consistent with the card's scope; a limitation for
  curriculum work, not a CP8 defect.

## Required fixes before CP8, ordered by risk

1. `skill:gpu-reduction-kernel-design`: correct the definition — logarithmic synchronisation steps,
   linear global traffic; do not ship the current claim.
2. `skill:relational-schema-design`: replace the "Data Definition" citation with a reference that
   supports normalisation, or drop "each fact is stored once" from the definition.
3. Status flip: record the CP8 procedure (data value, three test assertions at `:259`, `:289`,
   `:530`, document-wide acceptance, reviewer of record) so the gate does not turn into an ad-hoc
   code edit. Nothing in the loader needs to change for `accepted`.
4. `skill:csrf-defence`: widen the definition to its label, or narrow the label.
5. `skill:session-authentication` and `skill:csrf-defence`: replace "Cheat sheet at time of review"
   with an identifiable revision or date; do the same for the Valve and Gambetta entries' versions
   while there.
6. `skill:gameplay-input-buffering`: cite a chapter/section of *Game Feel*, not a topic.
7. `skill:api-idempotency`: drop the "idempotency keys" alias or cite the basis that defines it.
8. `skill:cuda-kernel-launch-configuration`, `skill:gpu-memory-coalescing`,
   `skill:mixed-precision-numerics`: drop the unjustified `CUDA 11+` ranges (or state the change);
   reconcile `skill:mixed-precision-numerics`'s range with its CUDA 8-era reference.
9. `skill:rest-resource-modelling`: cite a reference that covers resource modelling, not only method
   definitions.

## Nice-to-have, kept separate from the required list

- Scope the six generic aliases (`rollback`, `atomic operations`, `optimistic concurrency control`,
  `session management`, `spatial partitioning`, `memory budgeting`) by domain or technology, or
  accept them with a written resolver rule that a bare generic surface defers.
- Rewrite the two `DI` contexts as observable cues rather than restatements of the intended sense.
- Reuse one normalisation helper across `ids.py` and the seed loader, and align ADR-004, the 0004
  comment and `metadata.py` with whichever wins.
- Make `publisher` mean publisher consistently (author versus imprint versus reference).
- Decide the classification rule for web articles (`documentation_reference` versus
  `book_reference`) so a reviewer does not re-litigate it per entry.
- Add similarity and cross-entry checks to the invariant suite: definitions pairwise distinct, no
  definition near-duplicating another, no provenance `reference` shorter than a named section.
- Plan a `Technology` seed arm (C#, .NET, Unreal, Unity) and `level_descriptors`; neither is in this
  card's shape.

## Could not verify

- No cited reference was opened (offline; `retrieved_on` is null on all 43 entries). Section numbers,
  article dates, OWASP/Unity/Godot/NVIDIA page titles and the "no excerpt reproduced" claim are
  plausible but unconfirmed; so is licence wording beyond what the JSON states. Do not treat this
  memo as a licence review.
- I did not run the full suite, ruff, mypy or Pyright; only the 20 seed invariant tests, because this
  worktree has no environment and installing one would use the network. So I can confirm the seed
  tests pass and the analyzer's mechanics, not the repository's overall gate.
- I did not read `evaluations/annotations/`, held-out labels, `pack.json`, `citations.json` or
  manifests, per the task. Scenario coverage is judged from `job.txt` and `candidate.txt` only.
- I1.13 is unbuilt, so resolver-readiness findings come from reading `0004`/`metadata.py` and running
  the loader, not from an end-to-end resolution run.
