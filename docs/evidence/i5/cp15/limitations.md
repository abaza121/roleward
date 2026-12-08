# Open limitations

Every limitation below is open at the head this pack describes, and each names its consequence for a
tester or an operator. Nothing here is closed by a green test, by this pack or by an intention.

Status labels: **open** means the limitation stands. **owner-gated** means it cannot be closed without
an owner decision recorded somewhere else. **earlier reading** marks a fact that has since changed and
is kept only so a reader is not misled by an older document.

## 1. Hosting and runtime

| # | Limitation | Consequence |
|---|---|---|
| L1 | **No cloud hosting, no domain, no TLS, no certificate.** The API and the shell are a local production shape published on loopback only. | A tester must be on the operator's machine or reach it through a channel the operator sets up by hand. Every byte is plain HTTP. No invite link can be sent, and nothing may be described as a deployment. |
| L2 | **No managed database.** SQLite on a local file or a named Docker volume. No connection pool, replication, failover or point-in-time recovery. | One machine holds everything. A lost volume is a lost beta unless a copy exists; the only copy method is manual ([backup-drill.md](backup-drill.md)). |
| L3 | **No multi-worker.** One API process and one nginx process. The sign-in throttle is per process and in memory. | A second worker would start a fresh sign-in budget, so the throttle is a speed bump, not a control. Global rate limiting is not implemented. |
| L4 | **Authentication is local and modest.** Argon2id credentials, a server-side session with a twelve-hour expiry and a CSRF check; a dev environment flag enables the fixture routes the shell's fixture screen uses. | Not an internet-facing configuration. The `dev` environment value must not be used for anything a stranger can reach. |
| L5 | **The container shape was not exercised by this pack.** B5.09 built no image and started no container. It has since been exercised by the orchestrator: both images built, `migrate` exited 0, `api` and `web` reached healthy, `/healthz` answered and nginx served the shell with the `/api/` forward ([CP14 deploy receipt](../cp14/deploy-image.md)). An earlier reading of this machine found the daemon down; that was true then and is history, not a current fact. | What remains unverified is a browser sign-in through the container pair over plain-HTTP loopback, and anything beyond one machine. The receipt, not this pack, is the container evidence. |
| L6 | **One hard dependency between the two containers.** The shell's `/api/` forward names an `api` service on the compose bridge network. | A shell served from anywhere else has no API behind it. Where the two are addressed is undecided. |

## 2. Retention and deletion

| # | Limitation | Consequence |
|---|---|---|
| L7 | **No purge job.** Nothing deletes journey content on a timer. **pending B5.01.** | Content stays until an operator uses the product's own journey or account deletion, or removes the file. "90 days after the last activity" is an obligation, not behaviour. |
| L8 | **Telemetry has a helper and no caller.** `purge_expired` implements the 30-day value; nothing schedules it. **pending B5.01** for the scheduling. | Event files stay until an operator runs the helper by hand. |
| L9 | **Backup expiry is not implemented.** Nothing schedules a backup and nothing deletes one after 14 days. **pending B5.03.** | A copy outlives the deletion of the account it holds. The 14-day value is an operator manual obligation, and a copy can sit for a month undetected. |
| L10 | **Provider-side purge is not implemented and stays owner-gated. pending B5.01 (owner-gated).** In live mode the configured provider receives the request body; no code calls a provider deletion interface and no provider retention is assumed. | Whether that is acceptable is the owner's decision (D-3, still open). A tester's content sent to a provider cannot be recalled by this build. |
| L11 | **The deployed deletion control is narrower than the policy.** Local journey and account deletion exist and are tested; a backup copy, the operational log stream and any telemetry file must be removed by the operator by hand. | A deletion request is honoured for the live database and manually for everything else. The operator must confirm in writing what was removed. |
| L12 | **The retention status label disagrees across documents.** The data inventory and the `/settings/data` copy call the three values provisional; the sign-off row D-1, ADR-007's status line and the decision index call them approved; ADR-007's decision item 5 calls them provisional. The numbers agree. | A tester may be told either thing by a document that is otherwise accurate. **pending CP15 (owner)** to reconcile the label, the inventory sentence and the page copy in one change. |
| L13 | **No retention value exists for the operational log stream or for account rows.** D-7 is open, and the M5 skill profile falls under the same question. | Those categories stay until manual removal, and no document may claim a value for them. |

## 3. Real personal data

| # | Limitation | Consequence |
|---|---|---|
| L14 | **No real personal data is enabled. D-3…D-7 remain open** ([sign-off checklist](../../../privacy/sign-off-checklist.md)). | No real CV, job advert, assessment answer or other personal data about a real person may be entered. Only synthetic fixtures and the data a tester creates for a test are permitted, and a tester must be told this in writing. |
| L15 | **Live mode sends content to a provider.** `ROLEWARD_LLM_MODE=live` with an operator key sends the job advert, CV text, the learner's turn or answer, and prompt text. Fixture mode is the default and sends nothing. | Even in live mode, only synthetic content may be sent until D-3 is answered and the provider document is attached to the sign-off record. |
| L16 | **The export is metadata-only but not always free of private metadata.** A journey-private upload that a pack linked to an objective can contribute its redacted title and publisher, because no visibility check excludes private sources by kind. | A downloaded note can carry a private upload's redacted title. No locator, source text, excerpt or answer is representable, and no human has reviewed one export (D-5 open). |
| L17 | **No human has reviewed one export.** D-5 is open. | The export is proved by tests, not by a person reading one. |

## 4. Product claims and honesty

| # | Limitation | Consequence |
|---|---|---|
| L18 | **No certification and no hiring probability.** Every readiness statement is preparation coverage with evidence links; there is no percentage, score, prediction or credential. | Nothing in the pack or the product may be quoted as a hiring signal, a pass rate or a qualification. US-15's rule stands: readiness is preparation evidence, not a prediction. |
| L19 | **Completion is never mastery.** A completed activity projects no skill state; assisted success is practice; only an independent unassisted attempt can support a scoped `demonstrated` state, and it is never averaged. | A tester who finishes everything may still show a gap. That is the design, and the copy must not soften it. |
| L20 | **A self-reported level is never evidence.** The M5 profile stores a closed self-reported level and it can prioritise a path and add a `validate` step; it never satisfies a prerequisite and never appears as evidence. | The goal layer's own screens are not in this tree yet (see L21), so this is proved by tests and contracts rather than by a page a tester can open. |
| L21 | **The goal-first layer is not mounted in this tree.** No profile, goal, gap, path or progress route is included among the mounted routers, no `0006` migration exists, and the M5 domain telemetry events are absent. **pending X5.07 / I5.09 / I5.13 and the M5 route cards.** | A reviewer must not follow a runbook step that assumes a goal or path screen, and the analytics allowlist in [operations.md](operations.md) §10b does not yet include the M5 events. |
| L22 | **No certification, badge or share feature exists.** | Nothing to publish, and nothing a tester can mistake for one. |

## 5. Live provider

| # | Limitation | Consequence |
|---|---|---|
| L23 | **The live journey stops at the candidate analysis with `INVALID_MODEL_OUTPUT`.** The last recorded live run committed `create_journey`, `capture_inputs` and `analyse_job` (9,696 in / 43,695 out tokens, 7,914 micro-USD) and then refused `analyse_candidate` with that code, so no plan, lesson, tutor turn or assessment was reached from the live provider. `stopped_at: analyse_candidate` ([the CP14 live journey](../cp14/live-journey.md)). | The live path is proved for one extraction, not for the journey. A tester must not be promised a live run end to end. Settling the candidate prompt/validator mismatch is a prompt or validator decision, not a retry. |
| L24 | **A live call is expensive and must stay bounded.** One large call consumed roughly 30k–32k completion tokens at 5,239–5,553 micro-USD in the recorded sweep, and the provider is a reasoning model whose reasoning channel consumes the completion budget. | A live demo is one reported attempt, never a retry loop. The $30 ledger cap stands, and no live call in the recorded evidence ever reached it — the refusal is proved by offline budget tests. |
| L25 | **A small completion ceiling returns empty content rather than an error** on some synthetic requests. | A "no visible content" outcome must be recorded as an observed limit with its `finish_reason`, not smoothed over and not re-rolled. |
| L26 | **No opt-in live suite for free search exists**, so the committed search demo is the live search proof. | The search path is demonstrated once, not regression-tested live. |

## 6. Corpus, sources and rights

| # | Limitation | Consequence |
|---|---|---|
| L27 | **The corpus is synthetic and hand-written, not a reviewed gold benchmark.** `evaluations/manifests/corpus.i2-i4.v1.json` records 12 packs, 24 labelled questions, 27 passages and 3 domains, and its own coverage statement says it "is still a synthetic hand-written corpus rather than a reviewed gold benchmark". | No retrieval, extraction or citation metric measured over it is a claim about the open web. Nothing here says the product finds the right source for a real role. |
| L28 | **The rights registry is incomplete.** Source snapshots carry an access state (`available` / `unavailable`) and a reuse policy (`permitted` / `metadata_only`), and the pack stores that state; a per-provider rights and quota registry with attribution and refresh policy is **pending B5.07**, and the optional Brave credential alias is part of it. | A source whose reuse is unclear is stored as metadata only rather than quoted, and a provider whose terms have not been recorded cannot be relied on. Which licence attaches to a fetched page is a recorded state, not a reviewed permission. |
| L29 | **The source corpus and its labels are partial.** A missing human support judgement leaves one benchmark metric honestly unmeasured, and the benchmark's own findings record the gap. | The corpus cannot demonstrate grounding quality in general; a tester must be told the source set is small and synthetic. |
| L30 | **Operational URL acquisition and the document scanner are not merged.** URL intake beyond the fixture path and a fail-closed scanner port are **pending B5.05 / B5.06**. | A learner cannot paste a live URL and expect acquisition to behave as documented, and no deployed scanner verdict exists. PDF handling stays preview-only on synthetic input. |
| L31 | **Search is request-budgeted and degrades honestly.** A 429, a timeout or a parse failure becomes `limited`, never a fabricated source, and the free provider family is the only one guaranteed. | A tester may see `limited` mode with named unresolved facets. That is a correct outcome, not a bug. |

## 7. Interface and accessibility

| # | Limitation | Consequence |
|---|---|---|
| L32 | **No in-product feedback control, chat widget or third-party embed.** | A tester reports through the channel the owner sets at invitation ([operations.md](operations.md) §9). Nothing in the product collects a report. |
| L33 | **Deployed QA is local only.** Accessibility and layout checks ran locally (axe at zero violations, keyboard and 375 px passes per the recorded suite) with no hosted environment, no cross-browser device lab and no real screen-reader session recorded for this milestone. **pending G5.04 / CP15.** | A tester's own device, browser and assistive technology are unverified. A reported accessibility problem must be treated as new information, not as a regression of a proven pass. |
| L34 | **One operator, no on-call.** | Nobody else can stop the process or restore a copy. A beta with a real tester must not run while the operator is unreachable. |
| L35 | **A UI naming discrepancy stands.** The server names the download `journey-export-plan-v{n}.md` while the page copy calls it `obsidian.md`; the recorded finding is open and the copy or the name must be reconciled. | A tester downloading the note gets a filename that differs from the button's wording. |

## 8. What no limitation above means

- **None of these is a defect report.** Each is a recorded position: the build documents what it does
  not do rather than implying that it does.
- **Nothing here is closed by this pack.** The pack records the state; closing an item needs its card
  or its owner decision.
- **A green test run is not a sign-off.** Nothing in this document may be quoted as a compliance claim.

## 9. Every `pending` item in this pack, with its card

| Item | Card |
|---|---|
| Retention purge job (90-day journey content) | **B5.01** |
| Telemetry purge scheduling | **B5.01** |
| The three retention values in validated settings | **B5.01** |
| Provider-side purge | **B5.01** (owner-gated) |
| Backup command, restore drill command, 14-day expiry | **B5.03** |
| M5 domain telemetry events and their allowlist rows | **X5.07** (not in this tree) |
| M5 profile, goal, gap, path and progress routes and views | **I5.09 / I5.13 / W5.12–W5.14** (not in this tree) |
| Operational URL acquisition | **B5.05** |
| Fail-closed document scanner | **B5.06** |
| Search rights registry, quotas and the Brave alias | **B5.07** |
| Retention status label reconciled across ADR-007, the inventory and the page | **CP15 (owner)** |
| Deployed/hosted QA, cross-device accessibility | **G5.04 / CP15** |
| Cloud hosting, TLS, domain, managed database, multi-worker | **CP15 (owner)** |
| Real-data enablement (D-3…D-7) | **CP15 (owner)** |
| End-to-end live journey | **B5.12 / CP14–CP15** |
