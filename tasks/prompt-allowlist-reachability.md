# Prompt — retire the `host_not_allowed` refusal on the `brave` search family

**Handoff type:** design-and-proposal first, implementation second. Do not write production code
until the plan in §5 is reviewed, because §3 shows the literal request conflicts with a standing
invariant and the resolution is a decision, not a bug fix.

**Branch:** `milestone-learning-revamp` (or a successor). **Budget:** proposal ≤ 2 h; implementation
2–3 days plus one reviewed rights table.

## 1. Problem statement

The optional `brave` search family discovers sources the product then cannot use. A live Brave
search succeeds and returns usable hits, but every hit outside the extraction host allowlist is
refused with `host_not_allowed` before any request is made, so the resulting source pack lands
`blocked` instead of `ready`.

Reproduced on this machine through the adapter, not through a journey:

```text
$ ROLEWARD_SEARCH_PROVIDER=brave  (credential present in .env)
results: 8  limits: ()
1. alekseialeinikov.com/…            strict=host_not_allowed
2. aws.amazon.com/…                  strict=host_not_allowed
3. developer.mozilla.org/…           strict=OK
4. docs.stripe.com/…                 strict=host_not_allowed
5. …6. …7. …8.                       strict=host_not_allowed
```

Seven of eight discoveries are discarded after a paid search call. The recorded evidence agrees:
[`backend/data/live-search.json`](../backend/data/live-search.json) is a `family: brave` run with 20
discovered, 5 fetched, **5 refusals, 0 selected, 0 captured, `citation: null`**, while the same-day
[`backend/data/live-search-free.json`](../backend/data/live-search-free.json) carries a byte-exact
citation. [`docs/evidence/i5/cp14/live-grounding.md`](../docs/evidence/i5/cp14/live-grounding.md)
also records `provider_family=free` because no Brave credential was present.

## 2. What actually refuses, and why

| Step | Location | Behaviour |
|---|---|---|
| Search | `backend/roleward/adapters/search/composite.py:225` | `build_search_provider("brave")` works with a key; returns 8 hits and no limits |
| Host set | `backend/roleward/engine/ports/extract.py:109` | `BASE_ALLOWED_HOSTS` is a **fixed** frozenset of four providers |
| Optional host | `backend/roleward/engine/ports/extract.py:120` | `OPTIONAL_ALLOWED_HOSTS = {"api.search.brave.com"}` — the search **endpoint**, which serves JSON and never a passage |
| Page hosts | `backend/roleward/adapters/extract/html.py:336` | `EXTRACTION_PAGE_HOSTS` adds exact `stackoverflow.com` / `www.stackoverflow.com` only |
| Refusal | `backend/roleward/adapters/extract/html.py:946` | Raises `ExtractionError(HOST_NOT_ALLOWED, …)` with no socket opened |
| Error mapping | `backend/roleward/engine/ports/extract.py:344` | `HOST_NOT_ALLOWED → ErrorCode.POLICY_REJECTED` |
| Not overridable | `backend/roleward/adapters/extract/html.py` `_merge_rights` | A `rights` override **may not add** a host, only re-mark an already approved one |
| Wiring | `backend/roleward/api/app.py:2484`, `backend/roleward/api/composition.py:1893` | `allow_brave = search_provider is SearchProvider.BRAVE` |

The refusal is therefore **structural**: the allowlist is a fixed set in the engine port, and the
Brave host only widens it by the search endpoint, not by the pages Brave returns.

## 3. The conflict the owner must resolve

The literal request — "remove the refusal path" — collides with three standing constraints:

1. [`AGENTS.md`](../AGENTS.md) non-negotiable boundaries: *"No unrestricted URL fetch"*.
2. D-24 and `backend/roleward/adapters/search/rights.py:402`: every fetchable host needs a reviewed
   publisher, licence, reuse and quota row. Only four providers plus Stack Overflow have one.
3. LKRES §4.3: pinned sources are citation-only, with attribution beside the exact span.

Deleting `HOST_NOT_ALLOWED` would let arbitrary URLs from a paid third-party index be fetched, and
would silently convert an SSRF and licensing control into an open fetch. **Do not do that**, and do
not add a setting, flag or environment variable that bypasses the refusal.

The reachable alternatives, in the order this prompt recommends them:

- **A. Extend the reviewed allowlist (recommended).** Add a small, explicit set of hosts that Brave
  realistically returns for engineering topics — candidate set to be justified, not assumed:
  `docs.python.org`, `developer.mozilla.org` (present), `docs.djangoproject.com`, `react.dev`,
  `kubernetes.io`, `postgresql.org`, `docs.aws.amazon.com`, `learn.microsoft.com` (present),
  `docs.github.com`. Each needs rights, selector profile and reuse row. This keeps the invariant,
  makes Brave useful, and is a data change plus review rather than a policy break.
- **B. Constrain the query so Brave returns allowlisted hosts.** Cheapest. Investigate whether
  `site:` restriction through `PublicSearchQuery` keeps Brave useful while guaranteeing the host set.
  Note the port's field allowlist (`engine/ports/search.py:135`) means this is a policy-version
  change if it needs a new field.
- **C. Downgrade the outcome instead of the control.** Let an allowlist refusal mark the source
  `metadata-only` (already a supported rights state) rather than refusing the extraction and
  blocking the pack. Turns a hard refusal into a coverage loss with an honest `limited` pack. Needs
  care: `docs*.no` text must not be invented.
- **D. Keep Brave off.** If A–C are not worth it, document that `brave` is index-only-and-uncitable
  and default everyone to `free`, removing the misleading configuration shape.

## 4. Ground rules for any option

- Never weaken the exact-host match to suffix, wildcard or registrable-domain matching.
- Never remove the `allow_brave` narrow-only constructor flag or let `_merge_rights` add hosts.
- Keep the HTTPS-only rule, the global-unicast address check, the 2 MiB / 30 s caps and the
  no-redirect-following behaviour untouched.
- Hosts are added to a reviewed table with rights, not to a literal in the adapter.
- Preserve the `HOST_NOT_ALLOWED` code, its safe message and its `POLICY_REJECTED` mapping for hosts
  that genuinely remain outside the table. Every review needs a negative control.
- Update every consumer of the allowlist and the generated OpenAPI/`generated.d.ts` if a contract
  field changes.
- No real CVs, candidate data or credentials in fixtures or tests.

## 5. Deliverable 1 — the proposal (stop here for review)

Write `docs/decisions/ADR-017-search-allowlist-reachability.md` (status `proposed`) containing:

1. The measured loss rate per option, from a bounded live run or the recorded `brave` receipt.
2. Which hosts are proposed, with the rights row that would authorise each, and the source that
   justifies including it.
3. Cost and coverage effect on `LessonSourcePackStatus` (`ready` / `limited` / `blocked`), using
   synthetic fixtures only.
4. The privacy and SSRF argument for why the chosen option keeps the boundary intact.
5. What the option deliberately does not fix.

Then update `tasks/plan.md`, `tasks/todo.md` and `docs/backlog-status.md` with the cards, and seek
explicit approval. Do not proceed to §6 before that approval is recorded.

## 6. Deliverable 2 — implementation, after approval

Follow [`AGENTS.md`](../AGENTS.md) delivery workflow. Scope by the approved option only.

**Tests that must exist and pass, offline:**

- A reviewed host is fetched and pinned with correct attribution and exact spans.
- An unreviewed host is still refused with `HOST_NOT_ALLOWED` and no socket is opened
  (**negative control** — this is the test that proves the refusal path was not deleted).
- A host that differs only by subdomain is refused, proving no suffix matching crept in.
- `_merge_rights` still rejects a host outside the set.
- The pack state for a fixture with only allowlisted sources is `ready`, not `blocked`.
- A rights row is missing → metadata-only, no invented excerpt.

**Commands and evidence to record:**

```bash
cd backend
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy roleward
```

Plus one bounded opt-in live receipt showing a `ready` pack with a byte-exact citation from a
reviewed host, spend recorded against the ledger cap, and the `free` composite unchanged as a
regression control. Do not claim a pass for anything not actually run.

## 7. Report back

Modified files, tests actually run and their results, the live receipt path, limitations, and every
decision needing owner review. If a host's licence cannot be established, say so and leave it out
rather than guessing — an uncited source is worse than a missing one.
