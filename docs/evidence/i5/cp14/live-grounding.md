# I5 live grounding smoke receipt — B5.12

One opt-in live journey: a goal with a missing facet, one search, one extraction and one
cited answer, under the shared integer micro-USD ledger. It is generated from
[live-grounding.json](live-grounding.json) by the run itself and is never edited by hand.

## 1. What ran

| Fact | Value |
|---|---|
| Provider family actually used | `free` |
| Provider family configured | `brave` |
| Model | `zai-org/glm-5.3-flash` |
| Corpus the library was seeded from | `i2-i4` |
| Goal skill (reviewed seed entry) | `skill:background-job-processing` |
| Derived facet the search asked about | `a background job is retried when the worker process crashes` |
| Prepared pack status | `ready` |
| Generated at | `2026-12-07T09:54:32.311494+00:00` |

## 2. The counts

| Step | Counts |
|---|---|
| Queries issued | 1 |
| Hits returned | 10 |
| Duplicate pages deduplicated | 0 |
| Hits dropped by the per-query cap | 19 |
| Provider limits | `mdn:malformed_response` |
| Fetches requested | 1 |
| Fetches that produced a source | 1 |
| Refused fetches | — |
| Passages indexed from the extracted page | 16 |
| Extraction mode | `full` |
| Reuse state | `citation_only` |
| Every paragraph became a span | True |
| Answer committed | True |
| Citations | 3 |
| Citations whose span resolved | 3 |
| Citations that did not resolve | 0 |
| Citation repair used | False |
| Passages in the turn's manifest | 3 |

## 3. The ledger, in integer micro-USD

The readings below are the balance of this run's own owner. The `spend_ledger`
rows are owner-scoped while the $30 cap is the owner's, so this is not a sum over
every developer owner the milestone has spent from.

| Figure | Value |
|---|---|
| Model step skipped | False |
| Skip reason | — |
| Probe tokens (input / output) | 95 / 378 |
| Answer tokens (input / output) | 2794 / 33462 |
| Probe cost | 70 |
| Answer cost | 5829 |
| Total for this run | 5899 |
| Ledger rows appended | 2 |
| Probe findings | — |
| Ledger before: cap | 30000000 |
| Ledger before: opening charge | 433 |
| Ledger before: recorded cost | 10671 |
| Ledger before: unknown-basis rows | 0 |
| Ledger before: total spent | 11104 |
| Ledger before: remaining | 29988896 |
| Ledger after: cap | 30000000 |
| Ledger after: opening charge | 433 |
| Ledger after: recorded cost | 16570 |
| Ledger after: unknown-basis rows | 0 |
| Ledger after: total spent | 17003 |
| Ledger after: remaining | 29982997 |

Every owner's rows in the shared ledger, read after the run. The figures above are
this run's own scope; these are every scope the ledger holds, so the milestone total
is the sum of the recorded costs plus the opening charge once, with each
unknown-basis row charged at the ceiling of the window that priced it.

| Owner | Records | Recorded micro-USD | Unknown-basis rows |
|---|---|---|---|
| `owner-live-grounding` | 8 | 16570 | 0 |
| `owner-prompt-optimization` | 66 | 85275 | 14 |

## 4. The sources, with their rights

| Snapshot | Publisher | Locator | Provenance | Reuse | Rights | Licence | Selected |
|---|---|---|---|---|---|---|---|
| `source:01a24fe9-79af-75d4-84ea-a61792eed223` | Microsoft Learn | `https://learn.microsoft.com/en-us/azure/container-apps/jobs` | live | permitted | pending_review | cc-by-4.0 | True |

## 5. Every stage, and every partial

- `goal`: **ok**
- `search`: **partial** — at least one provider returned nothing usable: mdn:malformed_response
- `extraction`: **ok**
- `answer`: **ok**
- `model_smoke`: **ok**

## 6. What this sample is worth

This is one journey, not a benchmark. It shows that the live path ran once — one facet, one search, one fetched page, one cited answer — and nothing about how often it runs, whether it generalises to other facets or providers, or how it behaves under load.

## 7. What is not in this receipt

No key or key fragment, no bearer header value, no bearer scheme, no prompt text, no
response text and no fetched page text. The run scans both files for each of those
before it reports, and it reports only that the scan passed: it never prints a value.
