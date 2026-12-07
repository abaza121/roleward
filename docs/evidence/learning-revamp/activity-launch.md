# LR-02 — the activity launch boundary

**Status:** settled feasibility record; internal R1 feasibility evidence; owner approval not claimed.
**Base commit:** `fbe7e0919d7ba779c3e4ef58d6c69c94f12f383c` (lane B, branch `lr-b`), clean tree.
**Date:** 2026-12-07.
**Cards:** LR-02 produces this record; LR-05 implements it; LR-09 (lane A) consumes the producer
contract in §3.9.
**Scope:** documentation and feasibility only. No production code, test, fixture or configuration
change is part of this card, and `docs/backlog-status.md` is left to the coordinator.

This record answers one question: **can Notebook open exactly the activity a link names, and refuse
truthfully when it cannot?** The answer is yes with the reads the server already publishes; no
backend change is needed (§6). The defect it removes is real and present at this commit: the
bootstrap chooses an activity by rule, so a link naming a reading would silently teach a different
lesson (§2).

## 1. How this was produced

Read at the base commit, in this order: `useNotebookBootstrap.ts`, `notebookActivities.ts`,
`NotebookPage.tsx`, `api/progress.ts`, `api/plans.ts`, `api/generated.d.ts`, `app/routes.tsx`, the
I5 browser fixture and the two existing notebook test files. The base was then proved sound by
running the acceptance commands (§9) without editing anything. Nothing in this record is inferred
from a design document alone: every claim about current behaviour cites the file and the lines that
implement it.

## 2. What the code does today

### 2.1 The chain

`useNotebookBootstrap` issues five requests in one order
(`frontend/src/features/notebook/useNotebookBootstrap.ts:1-38`, `:363-499`):

1. `GET /api/v1/journeys/{journey_id}/progress` — `readJourneyProgress`
   (`frontend/src/api/progress.ts:318`).
2. `GET /api/v1/journeys/{journey_id}/plans/{plan_version}/activities` — `readJourneyPlanActivities`
   (`frontend/src/api/plans.ts:425`), always pinned to the progress report's own `plan_version`,
   never to a version the client chose (`useNotebookBootstrap.ts:380-389`).
3. `POST /api/v1/journeys/{journey_id}/activities/{activity_id}/prepare` — `prepareSourcePack`
   (`useNotebookBootstrap.ts:421-437`), with the report's `plan_id` and `plan_version` and the
   chosen activity's first objective.
4. `POST .../activities/{activity_id}/lessons` — `materialiseLesson`
   (`useNotebookBootstrap.ts:453-471`), pinned to the pack version the preparation published.
5. `POST /api/v1/journeys/{journey_id}/sessions` — `startOrResumeSession`
   (`useNotebookBootstrap.ts:473-491`), pinned to the lesson version and the same pack.

Every step is idempotent on the server, so a reload repeats the same five calls and receives the same
material. The hook stores nothing in the browser.

### 2.2 The selection rule

The activity is chosen by `selectPlanActivity`
(`frontend/src/features/notebook/notebookActivities.ts:150-176`), in this order:

1. the learner's pick, when the read proves it assessable (`:159-165`);
2. the runtime's recommendation, when it is one of the assessable activities (`:168-174`);
3. the first activity in plan order that carries a rubric (`:176`);
4. otherwise nothing (`:176`).

"Assessable" is `rubric_id` and `rubric_version` both present and non-blank
(`notebookActivities.ts:95-110`), which is what the activities read publishes for an activity the
plan generation froze a rubric for and `null`/`null` for a reading
(`backend/roleward/api/plans.py:829-830`). The lesson route refuses an activity without one with
`422 INVALID_DOCUMENT` (`backend/roleward/engine/runtime/lesson.py:1007-1037`;
`backend/roleward/api/errors.py:162`; stated for this route at `backend/roleward/api/plans.py:38`),
so the rule exists to stop the page reaching that refusal.

### 2.3 The defect this card removes

The page reads **no URL** at this commit: `NotebookPage` and `useNotebookBootstrap` use neither
`useSearchParams` nor `useLocation`, there is no `useSearchParams` anywhere in `frontend/src`, and
`NotebookPage` receives only `journeyId`
(`frontend/src/features/notebook/NotebookPage.tsx:127-129`). The route is mounted under `/app` by
`JourneyRoute` (`frontend/src/app/routes.tsx:429-439`), which resolves the journey from the account's
own list, so the address carries no journey, owner or activity.

Consequences, all of them observed in the code rather than assumed:

- A link that names a reading activity cannot name a reading to this page. Step 1 falls through to
  the first assessable activity in plan order, so the learner is taught a **different** activity,
  with no statement that anything was substituted.
- A link whose activity the consumer's plan no longer schedules cannot be refused, because the page
  has no idea a particular activity was asked for.
- A named activity can be opened only by (a) the runtime recommending it, or (b) the learner
  re-picking it in the drawer after the page has already taught something.

The drawer's own pick is a *preference*, not an instruction: `chooseActivity` sets
`preferredActivityId` (`useNotebookBootstrap.ts:524-530`) and `selectPlanActivity` falls through when
that pick is not assessable. That is right for a chooser and wrong for a named launch, which is
exactly the distinction this contract draws.

## 3. Settled launch contract v1 — normative

LR-05 implements this section exactly. Where this record settles a detail the card left implicit, the
decision and its reason are in §8.

### 3.1 Intent transport

- **Route:** `/app/journey/notebook`, mounted under `/app` by `JourneyRoute`
  (`frontend/src/app/routes.tsx:431`). The address still names no journey and no owner;
  `JourneyRoute` keeps resolving the journey from the account's own list
  (`frontend/src/app/routes.tsx:136-232`).
- **Search parameters:** `?activity=<activity_id>&plan=<integer plan_version>`. Both are required
  together. There is no router `state`, no browser storage, no module variable and no cookie for
  this intent.
- `activity` must be a non-empty string that starts `activity:` and names at least one character
  after the prefix.
- `plan` must be a positive base-10 integer with no sign, decimal point, exponent or whitespace.
- Four parse outcomes only: `absent`, `valid`, `incomplete`, `malformed`.
- `absent` enters the ordinary Notebook entry unchanged (§3.3 step 3).
- `incomplete` and `malformed` never fall through to the ordinary entry. That page renders the
  region in §3.5 and sends **no bootstrap request of any kind** — not even the progress read.
- The launch intent is neither ownership nor approval. It states *which activity the learner asked
  for*; the progress read remains the only authority on the approved plan and its version.

### 3.2 Parser and producer

A new module `frontend/src/features/notebook/notebookLaunch.ts` owns the intent, and it is the only
place that reads or builds a launch query string. Module surface:

```ts
/** One requested activity launch, as the address carries it. */
export type NotebookLaunchIntent = {
  /** Stored activity identifier the link named, still unvalidated against the plan. */
  readonly activityId: string;
  /** Plan version the link was made against, still unvalidated against the report. */
  readonly planVersion: number;
};

/** The four outcomes of reading a launch out of the address. */
export type LaunchParse =
  | { readonly kind: "absent" }
  | { readonly kind: "valid"; readonly intent: NotebookLaunchIntent }
  | { readonly kind: "incomplete"; readonly missing: "activity" | "plan" }
  | { readonly kind: "malformed"; readonly parameter: "activity" | "plan" };

/** Reads one launch out of a URL's query, without touching the network or storage. */
export function parseNotebookLaunch(searchParams: URLSearchParams): LaunchParse;

/** Builds the one address a producer links to; the only place a launch query is written. */
export function notebookLaunchPath(activityId: string, planVersion: number): string;
```

Normative rules for `parseNotebookLaunch`:

- Presence is `URLSearchParams.has(name)`, so `?activity=&plan=2` is **present** and refuses as
  malformed rather than reading as incomplete.
- More than one occurrence of either name is malformed for that parameter: the producer writes each
  name exactly once, and honouring `get()`'s first value would silently drop the second activity.
- Parameters are checked in the order `activity`, then `plan`. A malformed `activity` is reported
  before a malformed `plan`; `incomplete` is reported only when exactly one name is present.
- Unknown parameters are ignored. The parser validates no journey, owner, UUID or plan state.
- `notebookLaunchPath` builds the query with `URLSearchParams` and returns the absolute in-app path,
  so `:` is written as `%3A`. Parsing a produced path returns the same intent (a round-trip
  property LR-05 asserts).

| Query string | Outcome | Detail |
| --- | --- | --- |
| (neither name) | `absent` | — |
| `?note=1` | `absent` | unknown names are ignored |
| `?activity=activity:a1&plan=2` | `valid` | `activity:a1`, version 2 |
| `?activity=activity%3Aa1&plan=2` | `valid` | decoded once by `URLSearchParams` |
| `?activity=activity:a1&plan=02` | `valid` | version 2; leading zeros compare numerically |
| `?activity=activity:a1&plan=2&from=journey` | `valid` | extra names ignored |
| `?activity=activity:a1` | `incomplete` | `missing: "plan"` |
| `?plan=2` | `incomplete` | `missing: "activity"` |
| `?activity=&plan=2` | `malformed` | `parameter: "activity"`: present and empty |
| `?activity=activity:&plan=2` | `malformed` | `parameter: "activity"`: prefix only |
| `?activity=lesson:1&plan=2` | `malformed` | `parameter: "activity"`: wrong prefix |
| `?activity=activity:a1&plan=` | `malformed` | `parameter: "plan"`: present and empty |
| `?activity=activity:a1&plan=%202` | `malformed` | `parameter: "plan"`: whitespace |
| `?activity=activity:a1&plan=2.0` | `malformed` | `parameter: "plan"`: decimal |
| `?activity=activity:a1&plan=+2` | `malformed` | `parameter: "plan"`: `+` decodes to a space |
| `?activity=activity:a1&plan=0` | `malformed` | `parameter: "plan"`: not positive |
| `?activity=activity:a1&plan=2&activity=activity:b2` | `malformed` | `parameter: "activity"`: repeated |

### 3.3 Bootstrap order with an intent

The hook receives the already-parsed `LaunchParse` from the page and issues:

1. `GET progress`, as today. A failure is the existing typed `failed` state with `step: "progress"`
   (`useNotebookBootstrap.ts:277-296`, `:363-372`).
2. `GET plans/{report.plan_version}/activities`, as today, **pinned to the report's version** — never
   to `intent.planVersion`. A failure is `failed` with `step: "activities"`
   (`useNotebookBootstrap.ts:384-392`). The intent reader is untrusted input; pinning a URL-supplied
   version would make the server read a version the client has no authority over, and the freshness
   comparison below would then compare the wrong documents.
3. With a **valid** intent, before any pack, lesson or session request, in this order:
   - `intent.planVersion !== report.plan_version` → `launch_unavailable` with `reason: "stale"`.
   - `document` carries no entry whose `activity_id` equals `intent.activityId` →
     `launch_unavailable` with `reason: "missing"`.
   - that entry exists but `isAssessableActivity` is false → `launch_unavailable` with
     `reason: "unassessable"`.
   - otherwise `chosen` **is that entry**, regardless of the recommendation and regardless of plan
     order, and the existing pack/lesson/session chain runs for it unchanged.
4. A valid intent does **not** require a non-null `next_action`. An activity opens exactly even when
   the runtime recommends nothing at this watermark. The `no_next_action` early return
   (`useNotebookBootstrap.ts:374-378`) therefore applies only when the parse is `absent`; with a
   valid intent it is unreachable.
5. Any progress or activities read failure keeps the existing `failed` state with its step and typed
   code. The intent stays in the address, so the learner's retry names the same target; a valid
   intent is never converted into a silent ordinary entry.
6. With no intent the existing behaviour is unchanged, including the limited-pack stop
   (`useNotebookBootstrap.ts:438-453`) and `selectPlanActivity`'s rule (§2.2). `selectPlanActivity`
   itself is not edited and its `preferredActivityId` member keeps its contract; the page simply
   stops supplying a preferred id (§3.7).
7. A valid intent that reaches the chain may still land on `pack_blocked`, `pack_limited` or a
   `failed` pack/lesson/session step. Those states are unchanged and belong to the intent's activity;
   the limited acceptance still materialises exactly once (`useNotebookBootstrap.ts:301-358`).
8. A valid intent whose chosen activity lists no objective keeps the existing `NO_OBJECTIVE` failure
   with step `activities` and no typed code (`useNotebookBootstrap.ts:409-419`). That is a refused
   document, not a launch refusal, and the intent stays in the address.

### 3.4 The new state

One member is added to `BootstrapState` (`useNotebookBootstrap.ts:90-141`); `failed` is not reused:

```ts
{
  readonly kind: "launch_unavailable";
  readonly reason: "stale" | "missing" | "unassessable";
  readonly intent: NotebookLaunchIntent;
  readonly report: NextActionReport;
  readonly activities: readonly PlanActivityEntry[];
  readonly chosen: AssessableActivity | null;
}
```

`chosen` is **null** for all three reasons in v1: the state exists only where the page refuses to
teach, and a non-null `chosen` beside a refusal would reintroduce the silent substitution this card
removes. The member stays in the shape so a fourth refusal reason can name a proved entry without
changing the state's type, and so the drawer's `PlanActivitiesView` can be written in one shape
(`useNotebookBootstrap.ts:74-87`). LR-05 asserts it is null for every reason it produces.

`incomplete` and `malformed` add **no** state member: the hook returns early from its effect and the
page renders its own region from the parse it already holds (§3.5). The existing `failed` rendering
(`NotebookPage.tsx:370-384`) is untouched.

**The drawer must be openable from a refusal.** In every `launch_unavailable` state the hook also
writes `plan` before it returns — `{ document, chosen: null, recommendedActivityId:
report.next_action?.activity_id ?? null }` — because the panel is rendered from
`PlanActivitiesView` (`useNotebookBootstrap.ts:74-87`) and the chooser writes
`plan.document.plan_version`. Those are the read's own values; nothing is invented to make the
drawer work.

### 3.5 Refusal regions and exact learner copy

One region per state: a `section` with `aria-labelledby` its heading, `role="status"` (polite: this
is the answer to the learner's own navigation, not an asynchronous failure), and the settled
sentences below. Nothing here is a substitute lesson, and no region offers a control that would
start a chain for a different activity.

**Link states (`incomplete`, `malformed`) — no request is sent.**

| Detail | Heading | Sentence |
| --- | --- | --- |
| `missing: "plan"` | This link is incomplete | `This link names an activity but no plan version, so Notebook cannot tell which approved plan it was made for.` |
| `missing: "activity"` | This link is incomplete | `This link names a plan version but no activity, so Notebook has nothing to open.` |
| `parameter: "activity"` | This link is incomplete | `The activity reference in this link is not in the form Notebook builds, so nothing was opened.` |
| `parameter: "plan"` | This link is incomplete | `The plan version in this link is not a whole positive number, so nothing was opened.` |

Actions: a button **`Clear the link and open Notebook`** and a link **`Plan`** to
`/app/journey/plan`. Clearing navigates to the current pathname with no query string and
`replace: true`, which removes both parameters and every other one; the entry that follows is the
ordinary entry.

**`launch_unavailable` — the two authorised reads already happened; no write of any kind follows.**

| Reason | Heading | Sentence and facts |
| --- | --- | --- |
| `stale` | This link is out of date | `Your approved plan changed after this link was made.` Then: `The link names plan version {intent.planVersion}; the approved plan is version {report.plan_version}.` Then the activity as `{intent.activityId}`, plus its stored title when the current document publishes that id. |
| `missing` | This activity is not in your approved plan | `The approved plan at version {report.plan_version} schedules no activity with the stored reference {intent.activityId}. The reference is named as it was stored; no title can be read for it.` |
| `unassessable` | This activity has no assessed lesson | `This activity is a reading. Notebook has no assessed lesson for it.` Then the read's own facts for the entry: title, `{activity_id}`, stored `activity_type`, week, minutes. |

Actions, in this order and no others:

- `stale`: **`Open the current recommendation`** — rendered only when `report.next_action` is not
  null; navigates with `replace: true` to `notebookLaunchPath(report.next_action.activity_id,
  report.plan_version)` so the rebuilt address is re-parsed and re-validated by the same rules — then
  **`Open your plan`** (`/app/journey/plan`).
- `missing`: **`Open the current recommendation`** (same rule) when present, **`Choose another
  activity`** (opens the existing drawer), **`Open your path`** (`/app/journey/path`).
- `unassessable`: **`Open your path`**, then **`Choose another activity`**.

When the recommendation action is not rendered, the region states that in words rather than showing
a dead control: `The runtime recommends nothing at this watermark, so there is no current
recommendation to open.`

### 3.6 Request matrix

Reproduced from the card. `GET progress` is step 1, `GET activities` step 2, then the three POSTs.

| Entry state | GET progress | GET activities | POST prepare | POST lesson | POST session |
| --- | --- | --- | --- | --- | --- |
| ordinary, ready | yes | yes | yes | yes | yes |
| ordinary, unassessable recommendation, assessable activity present | yes | yes | yes | yes | yes |
| valid + matching + assessable | yes | yes | yes | yes | yes |
| valid + stale plan | yes | yes | no | no | no |
| valid + activity missing | yes | yes | no | no | no |
| valid + activity unassessable | yes | yes | no | no | no |
| valid + activities read fails | yes | fails | no | no | no |
| valid + progress read fails | fails | no | no | no | no |
| incomplete/malformed | no | no | no | no | no |
| ordinary, no recommendation at all | yes | no | no | no | no |
| valid + matching, no recommendation at all | yes | yes | yes | yes | yes |

The last two rows are the card's matrix reconciled with the code; row 2's wording is the one
decision this section changes, and the reason is recorded in §8 (D1). A refused launch sends **no
write of any kind**: the only requests on a refusal are the two authorised reads, and the page
confirms that from its recorded request list, not from the absence of a rendered lesson.

### 3.7 Back, reload and chooser

- **Reload** repeats the address's intent and revalidates it. Nothing about the launch is remembered
  client-side: the page derives the launch from the query string on every mount.
- **Back** from Notebook returns to Journey. Browser Back *into* Notebook re-parses the address and
  revalidates it, because the intent is in the address and nowhere else.
- **Chooser:** every choice writes the address with `replace: true` —
  `notebookLaunchPath(activityId, plan.document.plan_version)` — and the same validation runs for
  the chosen activity. The ordinary entry's chooser adopts the address this way too, so a chosen
  activity is reload-safe and shareable rather than a page-local preference.
- The version the chooser writes is the activities document's own `plan_version` (which is the
  progress report's, by construction of step 2), never a number the page invented.
- After this change the hook owns no `preferredActivityId` state and exposes no `chooseActivity`:
  the drawer navigates, the address is the single authority, and `selectPlanActivity` is called with
  `preferredActivityId: null`. Deleting that state is what removes the second source of truth for
  the same fact.
- **Clear the link** removes both parameters (and any other) with `replace: true` and enters the
  ordinary entry.
- No route parameter names a journey, an owner, a session or an approval. The launch conveys neither
  ownership nor approval, and `JourneyRoute` keeps resolving the journey from the account's own
  list.
- Without a session no request is issued at all; the existing `No session is presented` notice
  wins over every launch state (`NotebookPage.tsx:230-235`).

### 3.8 Region shape and accessibility

- The link and refusal regions reuse the existing `NotebookPage.module.css` classes
  (`styles.region`, `styles.regionTitle`, `styles.statusLine`, `styles.factTerm`, `styles.mono`,
  `styles.button`, `styles.actions`). No stylesheet change is required or allowed by the LR-05
  allowlist. The `Plan` action is a router `Link` carrying `styles.button`, so it keeps the same
  visible hover and focus ring as the buttons beside it and needs no new class.
- `role="status"` with `aria-labelledby`; no focus move on entering the state, so a screen reader
  announces the settled sentence without stealing focus from the page heading.
- Activity identifiers are rendered in `styles.mono` as stored references and never presented as
  human titles. Stored titles are rendered only where the read published them.
- The region's `Choose another activity` button is the only opener of the drawer in these states:
  the generic `Choose a plan activity` button (`NotebookPage.tsx:387-401`) is suppressed while
  `launch_unavailable` is rendered, so one drawer has one opener per screen.
- Action order in the DOM is the order in §3.5, and each control is a real `button` or `link`, so
  keyboard order matches reading order.

### 3.9 Producer contract for lane A / LR-09

Journey reads; it does not write, and it never builds a launch query by concatenation.

1. Read `GET progress` for the journey the account's own list names.
2. When `next_action` exists, read `GET plans/{report.plan_version}/activities` and find the entry
   whose `activity_id` is `next_action.activity_id`. Compare nothing else: the recommendation's
   title, minutes and objective list are display facts, not identity.
3. Verified assessable (`rubric_id` and `rubric_version` both non-blank): primary **Continue
   learning**, link `notebookLaunchPath(next_action.activity_id, report.plan_version)`.
4. Present but unassessable: the alternate card — stored title, stored minutes, the sentence
   `Notebook has no assessed lesson for this reading.`, primary **Open your path**
   (`/app/journey/path`), secondary **Read it in Notebook** using the same link. The link is offered
   because Notebook must state the refusal itself; the producer does not pre-empt that sentence.
5. Activities read fails: no launch action at all. Primary **Open your plan**
   (`/app/journey/plan`) and a note that the activity could not be verified. A launch is never
   offered for an unverified activity, because the producer would then be promising an exactness it
   has not checked.
6. No `next_action`: **Open your plan**, stating that the plan schedules nothing to continue.

The producer's link helper is imported from `notebookLaunch.ts`; Deadline ordering, visual treatment
and the Journey card itself are LR-09's design, not this card's. Today's Journey card is
`StartLearning`, which generates and approves a plan and then navigates to the bare Notebook path
(`frontend/src/features/journey/StartLearning.tsx:51`, `:416-431`); LR-09 replaces that destination
with the verified launch link and adds the two reads above.

### 3.10 The sign-in round trip

`RequireSession` sends an anonymous visitor to `/signin` recording `from: location.pathname`
(`frontend/src/features/auth/RequireSession.tsx:46`), and `returnPathFrom` returns a same-origin path
verbatim (`frontend/src/features/auth/returnPath.ts:22-30`). A launch address therefore loses its
query string on that round trip: a learner whose session expired between reading the Journey card
and activating the link would sign in, land on the bare Notebook path, and enter the ordinary entry —
the silent substitution this contract exists to remove.

Settled fix, part of LR-05: record `location.pathname + location.search`. No current route reads a
query string, so the change is behaviour-preserving for every existing address and closes the one
place the intent could be dropped without a refusal. `returnPathFrom` already accepts such a value
unchanged and is not edited.

## 4. The plan's §3 state table, mapped

`tasks/plan.md` §3 states four learner states. Each is mapped to the states above and to the exact
copy that renders.

| Plan §3 state | States that render it | Exact copy | Actions |
| --- | --- | --- | --- |
| Approved plan and openable recommendation | ordinary `ready`; valid + matching + assessable `ready` | The page's existing lesson, rubric and conversation regions; no new copy. The ordinary entry teaches the recommendation's activity; a launch teaches the linked activity, even when the runtime recommends another one. | Existing: lesson card, tutor chat, assessment action. |
| Reading without a Notebook lesson, blocked or absent recommendation | `launch_unavailable`/`unassessable`; ordinary `no_assessable_activity`; `pack_blocked`; ordinary `no_next_action` | `This activity is a reading. Notebook has no assessed lesson for it.` (launch) · the existing "No assessed activity in this plan" and "The source pack is blocked" and "No activity is recommended" copy, unchanged | `Open your path` + `Choose another activity`; the existing Path, retry and chooser controls |
| Recommendation changed, read failed or session expired | `launch_unavailable`/`stale`; `launch_unavailable`/`missing`; `failed` (progress or activities); the existing unauthenticated refusal from `RequireSession` | `Your approved plan changed after this link was made.` · `The approved plan at version {n} schedules no activity with the stored reference {id}. …` · the existing failure region with its step and typed code | `Open the current recommendation` when one exists, `Open your plan`, `Choose another activity`, `Open your path`, the existing retry |
| Fresh journey without an approved plan | `failed` with `step: "progress"` and the server's own code (`NOT_FOUND` when no approved version is reportable); no launch is ever produced | The existing failure sentence for the progress step and the typed code; the Journey producer states the plan gap and offers its plan route | Existing retry; `Open your plan` in Journey |

No row of the plan's table requires a state this contract does not have, and no state in this
contract lacks a row. "A launch for a specific activity cannot silently fall through to another" is
enforced three ways: the three refusal reasons send no POST, the region names the exact stored
reference, and no refusal offers a control that teaches a different lesson.

## 5. Fixture evidence

### 5.1 The committed fixture's ids

From `frontend/tests/e2e/fixtures/i5-journey.ts` (read, not modified):

| Value | Exact value | Line |
| --- | --- | --- |
| journey | `journey:01a5b0c0-0000-7000-8000-000000000001` | 77 |
| plan | `plan:01a5b0c0-3000-7000-8000-000000000001` | 524 |
| approved plan version | `2` | 527 |
| assessable activity | `activity:01a5b0c0-4000-7000-8000-000000000001` | 494 |
| its objective | `objective:01a5b0c0-5000-7000-8000-000000000001` | 497 |
| its rubric | `rubric:fixture-review` at `rubric:v3` | 512, 515 |
| reading activity (no rubric) | `activity:01a5b0c0-4100-7000-8000-000000000001` | 785 |
| progress report | `next_action` = the assessable activity, `plan_version` 2, watermark 12 | 801-817 |
| activities read path | `/api/v1/journeys/{journey}/plans/2/activities` | 1209 |

The activities document (`:764-799`) schedules exactly two entries in this order: the exercise with
both rubric members, then the reading with `rubric_id: null` and `rubric_version: null`
(`:785-796`). The table answers the activities read at plan version 2 with that constant document
(`:1902-1905`), the progress read with the constant report (`:1923-1926`), and `POST .../prepare`,
`.../lessons` and `/sessions` for any activity (`:1942-1944`, `:1946-1949`, `:1980-1983`). Any other
request is recorded in `server.unexpected` and answered `501 INTERNAL` (`:1985-1989`), and the
suite's console gate asserts that list is empty (see `i5-journey.spec.ts`, the gate's
`expect(server.unexpected, …).toEqual([])`).

### 5.2 What the committed fixture can prove at the HTTP boundary, unmodified

| Case | URL | Why it works without a fixture change |
| --- | --- | --- |
| matching | `?activity=activity:01a5b0c0-4000-7000-8000-000000000001&plan=2` | the report's version is 2 and the document names that activity with a rubric |
| unassessable | `?activity=activity:01a5b0c0-4100-7000-8000-000000000001&plan=2` | that id is present in the same document with null rubric members |
| missing | any well-formed id absent from the document, e.g. `activity:01a5b0c0-4200-7000-8000-000000000001` | "missing" is decided against the full document the plan read already answers; no per-activity request exists to 404 |
| stale | `?activity=activity:01a5b0c0-4000-…&plan=3` | step 2 asks for the report's version 2, which the table answers; the mismatch is compared client-side |

So all four launch outcomes are provable in a browser against this fixture, and the gate's empty
`server.unexpected` is itself the assertion that a refused launch sent nothing the table did not
expect. The card lists missing id, stale plan version, failed activities read and no `next_action` as
the cases LR-05's unit tests must synthesise. The first two are additionally provable end to end
here, because the fixture answers the read at the report's own version; the last two need a fixture
state (a flag or a different constant) that this card does not add and that LR-05 does not own.
Two limits on that evidence are real and are not claimed away:

- `signInAt` compares `url.pathname` with the target it was given (`i5-journey.spec.ts:203-210`), so
  it accepts a bare path only, even though the application itself returns to the launch address once
  §3.10 is fixed. A spec that visits an intent URL must sign in at `/app/journey/notebook` first and
  then `page.goto` the intent URL, or extend that helper. That is a spec-side change in lane E's
  file, outside LR-05's allowlist; LR-05's proof lives in its unit tests.
- The fixture proves request counts for one page session. It does **not** prove that the mounted
  route table preserves an intent across a full reload, and this card makes no such claim.

### 5.3 What needs a new answer in the LR-05 unit tests

The notebook unit tests answer HTTP through `stubFetch` (`frontend/src/test/apiStubs.ts:142-162`), a
scripted table keyed by exact URL and method that rejects an unlisted request. There is no MSW in
this repository: `msw` is in neither `package.json` nor any import under `frontend/src` or
`frontend/tests`, so "MSW handler" in the card means "one more answer in that table". The suite
already overrides answers per path (`NotebookPage.test.tsx:1044-1075`), so each new case is a
variant, not a new mechanism:

| Case | What LR-05 adds |
| --- | --- |
| missing id | an `answers.activities` variant whose document omits the intent's id |
| stale plan version | an intent whose `plan` differs from the report's version (or an `answers.progress` variant pinned to another version); no fixture change |
| failed activities read | `answers.activities: () => jsonResponse(404, failureBody("NOT_FOUND", …))` |
| no `next_action` | `answers.progress: () => ok(report with next_action: null)` — asserted twice: ordinary entry stops with `no_next_action`, valid intent runs all five requests |
| unassessable | an `answers.activities` document that keeps the named entry with null rubric members (the existing `planActivities()` fixtures already build both kinds) |
| incomplete/malformed | a router entry with the defective query; assert the rendered region **and** an empty recorded request list |

The fixture answers `prepare`, `lessons` and `sessions` by suffix or exact path rather than by
activity (`:1942-1949`, `:1980-1983`), so an e2e run cannot distinguish a write for the intent's
activity from a neighbour's by URL; LR-05's unit tests assert the request body's `activity_id` for
that distinction, and the refused cases assert an empty write list entirely.

## 6. Contract-gap statement

### 6.1 Server reads — none missing

The evidence:

- `NextActionReport` publishes `plan_id`, `plan_version`, `watermark` and `next_action`
  (`frontend/src/api/generated.d.ts:5024-5037`), which supplies the only authoritative plan pin and
  the recommendation's identity (`activity_id`, `title`, `minutes`, `objective_ids`, `evidence_ids`,
  `reason`). It publishes no rubric, which is why the second read exists.
- `PlanActivitiesDocument` publishes `plan_id`, `plan_version` and one entry per scheduled activity
  with `activity_id`, `week`, `title`, `activity_type`, `objective_ids`, `minutes`, `deliverable`,
  `rationale`, `depends_on` and both rubric members, or `null` for both
  (`frontend/src/api/generated.d.ts:6052-6067`, `:6166-6198`;
  `backend/roleward/api/plans.py:829-830`). That is exactly the three facts a launch must prove:
  presence, identity and assessability.
- The lesson route's own refusal for an activity without a rubric
  (`backend/roleward/engine/runtime/lesson.py:1007-1037`) is what makes the launch's third reason
  truthful rather than a client convention.
- The progress route accepts a `plan_version` pin (`frontend/src/api/progress.ts:93-100`,
  `:296-301`), which this contract deliberately does not use: the report's own version is the
  authority.
- `GET /plans` lists current plan versions and `GET /plans/{version}` reads one version's document.
  Neither is needed by this contract; a later card that wants to name the moved version in the stale
  copy can read the collection then.

No backend scope is widened, no endpoint is added, and the Path fallback is not needed. The one
capability this contract does not have — telling the learner *which* later version replaced the one
the link named — is a copy opportunity, not a truthfulness gap, because the stale sentence states
the link's version and the approved version it was compared with.

### 6.2 Client transport — one finding, one line

Not a server-read gap, and recorded so it is not discovered during LR-05: the sign-in round trip
drops the query string (§3.10), so an expired session would turn a named launch into the ordinary
entry. The fix is one expression in `RequireSession.tsx` and is part of LR-05's allowlist in §7. No
backend scope, no new route and no new read are involved.

## 7. Proposed LR-05 allowlist

Production:

- `frontend/src/features/notebook/notebookLaunch.ts` (new: the intent, the parse, the producer).
- `frontend/src/features/notebook/useNotebookBootstrap.ts` (launch-driven order, the one new state,
  removal of `preferredActivityId`/`chooseActivity`).
- `frontend/src/features/notebook/NotebookPage.tsx` (the parse from the address, the four regions,
  the actions, the drawer writing the address, suppression of the duplicate chooser opener).
- `frontend/src/features/auth/RequireSession.tsx` (one expression: `from` records
  `location.pathname + location.search`; a shared auth file, so review it with the shell owner).

Tests:

- `frontend/src/features/notebook/notebookLaunch.test.ts` (new: parse table from §3.2, producer
  round-trip).
- `frontend/src/features/notebook/NotebookPage.test.tsx` (extend: the request matrix of §3.6, the
  four regions and their copy, chooser address adoption, reload-safety of a chosen activity,
  retained intent through a failed read).

Explicitly **not** in LR-05, and unchanged by it:

- `frontend/src/features/notebook/notebookActivities.ts` and its test — `selectPlanActivity` and
  `isAssessableActivity` keep their contract and their coverage.
- `frontend/tests/e2e/fixtures/i5-journey.ts`, `frontend/tests/e2e/i5-journey.spec.ts` (lane E).
- `frontend/src/features/journey/**` (lane A / LR-09).
- Every `frontend/src/api/**` module, every backend file, the stylesheet and any configuration.

## 8. Decisions recorded, and open questions

These are settled for LR-05. D1 is the one that revises the card's own wording; it is called out
because LR-05's tests will encode it.

- **D1 — matrix row 2 wording.** The card's row reads "ordinary, no recommendation but assessable
  activity". A null `next_action` stops the bootstrap before the activities read today
  (`useNotebookBootstrap.ts:374-378`) and a committed test asserts that no pack is prepared in that
  state (`NotebookPage.test.tsx:1429-1438`), while the card's own rule that the ordinary entry is
  unchanged forbids altering that stop. Both cannot hold. Settled reading: the row describes an
  ordinary entry whose recommendation exists but is itself unassessable while the plan schedules an
  assessable activity — the documented fall-through of §2.2, five requests. The literal "no
  recommendation at all" case is its own row, unchanged: progress only, then `no_next_action`.
  LR-05 asserts both rows separately.
- **D2 — duplicates and empty values.** A repeated `activity` or `plan` is malformed; a present but
  empty value is malformed rather than incomplete. Presence is `has()`, so an empty value is a
  stated value and refusing it is honest.
- **D3 — `activity:` with nothing after the prefix** is malformed. A prefix-only reference cannot
  name an activity, and accepting it would surface as a misleading "missing" reason.
- **D4 — leading zeros.** `plan=02` is valid and compares as 2. The card admits any positive base-10
  integer, and a version spelled with a zero is unambiguous; the parser is not a canonicaliser.
- **D5 — unknown parameters** are ignored by the parser. Clear navigates to the bare pathname, which
  drops them with the two launch parameters rather than leaving a half-cleared address.
- **D6 — `chosen` is null** in every v1 refusal (§3.4).
- **D7 — no state member for link defects.** `incomplete`/`malformed` keep the hook in `idle` and
  render from the page's parse, so `BootstrapState` grows by exactly one member.
- **D8 — the recommendation action is rendered, not disabled.** A disabled control with no visible
  reason is worse than a stated absence; the region says the runtime recommends nothing.
- **D9 — the recommendation action replaces** the address (`replace: true`) so Back does not return
  to the refused link and loop.
- **D10 — the chooser navigates.** The hook loses `preferredActivityId` and `chooseActivity`; the
  drawer writes the address and the address is the only authority. `selectPlanActivity` is untouched
  and is still called with `preferredActivityId: null`.
- **D11 — one opener.** The generic chooser button is suppressed while a launch region is on screen.
- **D12 — the intent survives a failure.** A failed read keeps the address, so `restart` retries the
  same target and a reload revalidates it.
- **D13 — the parser does not validate the identifier's shape** beyond the `activity:` prefix, and
  never trims. Trimming would accept an address the producer never writes and would make two
  spellings of one id compare equal.
- **D14 — the activities read is pinned to the report's version, never the intent's.** See §3.3
  step 2; this is also why the committed fixture proves the stale case without a new answer.
- **D15 — the sign-in return path preserves the query.** `RequireSession` records the full target
  rather than the pathname, because otherwise the one navigation the intent cannot survive is a
  session expiry, and it would resolve to a silently different activity (§3.10).

Open questions — none of them blocks LR-05:

1. **A non-reading activity without a frozen rubric.** The settled sentence is
   `This activity is a reading. Notebook has no assessed lesson for it.`, which is exact for the
   fixture's reading and imprecise for a hypothetical exercise the generation froze no rubric for.
   Recommendation: keep the sentence verbatim in v1 (it is the settled copy) and let the region's
   fact line print the read's own `activity_type` beside it, so the stored type is stated next to the
   sentence. A copy pass in LR-15 can split the sentence on `activity_type` if the product wants it.
2. **Naming the version that replaced a stale link.** `GET /plans` already lists current versions.
   Recommendation: do not add the read in v1; the stale sentence already states both the link's
   version and the approved one, and an extra read on a refusal path costs a request for a nicety.
3. **An e2e launch scenario.** The fixture supports all four outcomes (§5.2) but `signInAt` is
   pathname-only. Recommendation: lane E adds a launch scenario when it next touches
   `i5-journey.spec.ts`; LR-05's proof is its unit suite, and this card does not ask E to change a
   file.

## 9. Verification at the base commit

Run from `frontend/` in the lane worktree, before any edit:

| Command | Result |
| --- | --- |
| `npm run test -- --run src/features/notebook/notebookActivities.test.ts src/features/notebook/NotebookPage.test.tsx` | **2 files, 46 tests passed**, no skipped and no deleted tests |
| `npm run typecheck` | **passed**, no diagnostics |

The second acceptance command in the card names `notebookLaunch.test.ts`, which does not exist at
this base; the run above substitutes the existing `NotebookPage.test.tsx` exactly as the card
instructs. `git status --porcelain` was empty when this card started; the card's single commit adds
this file and nothing else, which `git show --name-only HEAD` confirms and `git status --porcelain`
confirms is clean afterwards.

The existing selection coverage this card must not weaken is:
`notebookActivities.test.ts:73-153` (six cases: recommendation, plan-order fall-through, an honoured
pick, an ignored pick, nothing assessable, the rubric a reading does not have) and
`NotebookPage.test.tsx:1996-2134` (a reading recommendation teaches the first assessable activity,
a plan with no rubric is announced before any pack, another assessable activity opens its own pack,
objective and rubric). Every one of them remains valid under this contract, because
`selectPlanActivity` is unchanged and the ordinary entry keeps its rule.
