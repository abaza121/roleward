import AxeBuilder from "@axe-core/playwright";
import { expect, test as base } from "@playwright/test";
import type { Locator, Page, Route } from "@playwright/test";
import type { components } from "../../src/api/generated";
import {
  ACTIVITY,
  ACTIVITY_ID,
  JOB_SNAPSHOT_ID,
  JOURNEY_ID,
  LESSON,
  LESSON_VERSION,
  NOTEBOOK_DOCUMENT,
  OBJECTIVE_ID,
  PACK_ID,
  PACK_VERSION,
  PLAN_VERSION,
  PROGRESS_REPORT,
  SESSION_ID,
  SESSION_START,
  createI5Server,
  installI5Routes,
} from "./fixtures/i5-journey";
import type { I5Server, RecordedRequest } from "./fixtures/i5-journey";

/** Component schemas the generated document publishes, read as one alias. */
type Schemas = components["schemas"];

/**
 * The redesigned learner journey as one reproducible browser story, recorded at both viewports.
 *
 * **What this file is.** Every revamp card owns its unit and route tests, and none of them states the
 * whole story a reviewer can re-run: a returning learner lands on Journey, sees the recommended
 * activity and its planned effort before scrolling, opens exactly that activity in one keyboard
 * activation, reads one stored passage with its exact span, and meets the narrow path from Journey
 * through Notebook to Progress without a sideways pan. This suite drives that story from the shared
 * I5 fixture (`fixtures/i5-journey.ts`), which answers the whole goal layer at the HTTP boundary, so
 * the run needs no backend, no database, no provider and no port 8000. The fixture is imported, never
 * edited: `i5-journey.spec.ts` and `i5-mobile.spec.ts` stay the regression control.
 *
 * **State, not screenshots.** The two captures are a visual record and prove nothing on their own;
 * every behavioural claim below is an assertion, and each assertion is preceded by a comment naming
 * the layer it rests on:
 *
 * - `browser UI` — the rendered page, its accessible names, focus, layout and console. Proves what a
 *   reader met in Chromium and nothing about a server.
 * - `stub server` — a document the shared fixture answered, or one this file's own stub leg served
 *   over it (`§0` below), plus the request log the fixture recorded. Proves the request the browser
 *   sent and the document it read, never persistence, authorization or a live model run.
 * - `unit-covered elsewhere` — a decision another test already proves, named here so this file does
 *   not restate it as its own evidence.
 *
 * **Two fixture gaps, served here rather than hidden.** The shared fixture's lesson declares no
 * citation and its session start reports no resumable turn, so the citation leg (§4) and the session
 * restoration leg (§2) serve those two documents from a spec-local stub layer registered over the
 * shared table. Both documents are built from the fixture's own pins — `JOB_SNAPSHOT_ID` at version
 * 1, `PACK_ID` at `PACK_VERSION`, lesson `LESSON_VERSION`, plan `PLAN_VERSION` — and nothing else in
 * this run is overridden. `docs/evidence/learning-revamp/browser.md` records the same gap; a fixture
 * export that supplies either document would let both layers be deleted.
 *
 * **No claim beyond the browser.** A stub-backed assertion is never a live model run, a live search,
 * a persistence proof or a CP14/CP15 signoff. The evidence document lists what stays unverified.
 */

/* ------------------------------------------------------------------------------------------------
 * §0 The scenario's fixed facts, read from the shared fixture rather than restated.
 * ---------------------------------------------------------------------------------------------- */

/** The viewport the phone captures and phone legs use, matching CP14's phone set. */
const PHONE = { label: "375x812", width: 375, height: 812 } as const;

/** The viewport the desktop captures and desktop legs use, matching CP14's desktop set. */
const DESKTOP = { label: "1280x800", width: 1280, height: 800 } as const;

/** The first extra width the revamp plan asks a reviewer to look at, measured and not captured. */
const REVIEW_390 = { label: "390x812", width: 390, height: 812 } as const;

/** The second extra width the revamp plan asks a reviewer to look at, measured and not captured. */
const REVIEW_1440 = { label: "1440x900", width: 1440, height: 900 } as const;

/** Address of the resume surface, which is where the story starts. */
const JOURNEY_PATH = "/app/journey";

/** Address of the ordinary Notebook entry, which the recommendation's launch also names. */
const NOTEBOOK_PATH = "/app/journey/notebook";

/** Address of the progress dashboard, the story's third surface. */
const PROGRESS_PATH = "/app/journey/progress";

/** The existing destination the stale-recommendation state offers. */
const PLAN_PATH = "/app/journey/plan";

/** The one filled action a verified recommendation offers. */
const LAUNCH_LABEL = "Continue learning";

/** The action the unverified state offers instead of a launch. */
const PLAN_LABEL = "Open your plan";

/**
 * The planned effort line the recommendation card renders for the fixture's exercise.
 *
 * Both documents pin the same 50 minutes — the progress report's `next_action.minutes` and the plan's
 * scheduled activity — and the stored type is `exercise`, so the card's line is one fixed sentence.
 */
const PLANNED_EFFORT = "50 min planned · Exercise";

/** The notebook header's eyebrow, which repeats the same planned minutes and stored type. */
const NOTEBOOK_EYEBROW = `Notebook · ${PLANNED_EFFORT}`;

/** The state sentence the card renders when the activities read cannot verify the recommendation. */
const UNVERIFIED_STATE = "This activity could not be verified against your approved plan.";

/**
 * The runtime's reason for recommending the activity, which the card prints verbatim.
 *
 * It is pinned as a literal rather than read back from the report, so a fixture that silently
 * changed its reason would fail here instead of passing against its own edited document.
 */
const RECOMMENDATION_REASON =
  "It is the next schedulable activity for this objective, and it is not completed.";

/** The sentence the first-start card states before its one click, which is the approval. */
const APPROVAL_SENTENCE = /This click is the approval/u;

/** Sentence a new session opens with, which the shared fixture's session start reports. */
const NEW_SESSION_SENTENCE =
  "This session is new. Your messages and the tutor's answers appear here as they commit.";

/** The journey's one progress read, which every recommendation claim is pinned to. */
const PROGRESS_API = `/api/v1/journeys/${JOURNEY_ID}/progress`;

/** The journey's session start, which opens the activity a launch named. */
const SESSIONS_API = `/api/v1/journeys/${JOURNEY_ID}/sessions`;

/** The journey's notebook read, which lists the sources the rail's citation list names. */
const NOTEBOOK_API = `/api/v1/journeys/${JOURNEY_ID}/notebook`;

/** The stored span the citation leg reads, invented like every other identifier in the fixture. */
const SPAN_ID = "span:01a5b0c0-b000-7000-8000-000000000001";

/** The address one citation's own passage is read from. */
const PASSAGE_API = `/api/v1/journeys/${JOURNEY_ID}/passages/${SPAN_ID}`;

/** The stored advert snapshot the citation leg's marker names, pinned by the fixture itself. */
const CITATION_SNAPSHOT: Schemas["SourceSnapshot"] = {
  schema_version: 1,
  id: JOB_SNAPSHOT_ID,
  version: 1,
  kind: "job_posting",
  title: "Pasted job advert (synthetic)",
  publisher: null,
  locator: `paste:${JOB_SNAPSHOT_ID}`,
  access_state: "available",
  reuse_policy: "metadata_only",
  extraction_status: "extracted",
  content_hash: "6".repeat(64),
  fetched_at: "2026-12-11T08:02:00Z",
  applicability: "the job this journey targets",
  visibility: "journey_private",
};

/** The passage the citation quotes, which is the advert requirement the fixture's goal points at. */
const PASSAGE: Schemas["PassageExcerpt"] = {
  schema_version: 1,
  span_id: SPAN_ID,
  snapshot_id: JOB_SNAPSHOT_ID,
  source_version: 1,
  locator: "Requirement 1, paragraph 2",
  text: "Build deterministic fixtures for every browser check.",
  content_hash: "7".repeat(64),
  created_at: "2026-12-11T08:04:00Z",
};

/** The one validated citation the citation leg's lesson declares for that span. */
const LESSON_CITATION: Schemas["Citation"] = {
  schema_version: 1,
  pack_id: PACK_ID,
  pack_version: PACK_VERSION,
  snapshot_id: JOB_SNAPSHOT_ID,
  span_id: SPAN_ID,
  claim_start: 0,
  claim_end: 24,
  display_locator: PASSAGE.locator,
  validation: "validated",
  support: "supported",
};

/** The pinned lesson as the citation leg serves it: the fixture's lesson with its one citation. */
const LESSON_WITH_CITATION: Schemas["Lesson"] = { ...LESSON, citations: [LESSON_CITATION] };

/** The notebook read as the citation leg serves it: the fixture's document naming that source. */
const NOTEBOOK_WITH_SOURCE: Schemas["NotebookDocument"] = {
  ...NOTEBOOK_DOCUMENT,
  sources: [
    {
      schema_version: 1,
      snapshot: CITATION_SNAPSHOT,
      selected: true,
      excluded: false,
      available: true,
    },
  ],
};

/** Title the stale recommendation publishes, which no activity of the approved plan carries. */
const STALE_TITLE = "Review a retired passage before publishing";

/** The turn an earlier visit committed, which the session start restores in the launch leg. */
const STORED_TURN: Schemas["TutorTurn"] = {
  schema_version: 1,
  session_id: SESSION_ID,
  index: 1,
  role: "tutor",
  text: "A synthetic stored answer about one passage, committed before this visit.",
  assistance: "unassisted",
  citations: [],
};

/** The session start the launch leg serves: the fixture's own session, restored with its turn. */
const RESUMED_SESSION_START: Schemas["SessionStartResult"] = {
  ...SESSION_START,
  resumed: true,
  resumption: "open",
  last_turn: STORED_TURN,
  session: {
    ...SESSION_START.session,
    last_turn: { schema_version: 1, event_id: "event:01a5b0c0-d000-7000-8000-000000000001", index: 1 },
  },
};

/** The recommendation the stale leg serves: a different activity, at the plan version it still names. */
const STALE_RECOMMENDATION: Schemas["NextActionReport"] = {
  ...PROGRESS_REPORT,
  next_action: {
    schema_version: 1,
    activity_id: "activity:01a5b0c0-4fff-7000-8000-0000000000ff",
    title: STALE_TITLE,
    minutes: 70,
    reason: "This activity was recommended before the approved plan changed.",
    objective_ids: [OBJECTIVE_ID],
    evidence_ids: [],
  },
};

/* ------------------------------------------------------------------------------------------------
 * §1 The console gate, which no test may opt out of.
 * ---------------------------------------------------------------------------------------------- */

/** Console text Chromium prints for one failed resource, as the gate parses it. */
const RESOURCE_FAILURE_PATTERN =
  /^Failed to load resource: the server responded with a status of (\d{3}) \((.+)\)$/;

/** One status-and-path pair a test provokes on purpose and therefore tolerates. */
type ToleratedRefusal = {
  /** Status the answer carried, as the browser prints it. */
  readonly status: string;
  /** Path the answer was for, matched against the request's own pathname. */
  readonly path: RegExp;
};

/** The progress read's documented absence, which only the first-start test provokes. */
const MISSING_RECOMMENDATION: ToleratedRefusal = { status: "404", path: /\/progress$/u };

/** Console and page-error text observed during one test, with its provocations. */
type ConsoleGate = {
  /** Every console error and uncaught page error the browser reported. */
  readonly errors: string[];
  /** The refusals this test provoked; empty until a test adds one. */
  readonly tolerated: ToleratedRefusal[];
};

/** Everything one run must find empty before it may be called clean. */
type RunDefects = {
  /** Answered 4xx/5xx statuses the flow did not deliberately provoke, as `status METHOD path`. */
  readonly refused: readonly string[];
  /** Requests no branch of the fixture table described. */
  readonly unanswered: readonly string[];
  /** Console errors and uncaught page errors the browser reported. */
  readonly reported: readonly string[];
};

/**
 * Reports whether one console message is an answer this run expects rather than a defect.
 * @param text Message text the browser reported.
 * @param url Location the message points at, or an empty string when it names none.
 * @param tolerated The refusals this test provoked.
 * @returns True when the message matches one tolerated status-and-path pair.
 */
function isToleratedRefusal(
  text: string,
  url: string,
  tolerated: readonly ToleratedRefusal[],
): boolean {
  const match = RESOURCE_FAILURE_PATTERN.exec(text);
  if (match === null || url === "") {
    return false;
  }
  const path = new URL(url).pathname;
  const status = match[1];
  return tolerated.some((entry) => status === entry.status && entry.path.test(path));
}

/**
 * Reports whether an answered status and path is one this run tolerates.
 * @param status Status the stub answered with.
 * @param path Path the stub answered.
 * @param tolerated The refusals this test provoked.
 * @returns True when the pair matches one tolerated entry.
 */
function isToleratedStatus(
  status: number,
  path: string,
  tolerated: readonly ToleratedRefusal[],
): boolean {
  return tolerated.some((entry) => String(status) === entry.status && entry.path.test(path));
}

/**
 * Builds the defect list of one finished run from the gate and the fixture's own records.
 *
 * An answered 4xx or 5xx is a defect the console gate cannot see when the browser does not log it, so
 * the recorded statuses are a second source rather than a duplicate: a page that silently consumed a
 * refusal would pass a console-only gate.
 * @param gate The console messages the page reported and the refusals it provoked.
 * @param server The fixture state the run drove.
 * @returns The three lists, each empty for a clean run.
 */
function defectsOf(gate: ConsoleGate, server: I5Server): RunDefects {
  return {
    refused: server.answered
      .filter((entry) => entry.status >= 400 && !isToleratedStatus(entry.status, entry.path, gate.tolerated))
      .map((entry) => `${String(entry.status)} ${entry.method} ${entry.path}`),
    unanswered: [...server.unexpected],
    reported: [...gate.errors],
  };
}

/**
 * Attaches the console gate and the shared fixture table before a test's page is used.
 *
 * The fixture is automatic, so no test can opt out of the clean-console rule, of the answered-status
 * rule or of the requirement that every request it made was described by a table. A test that
 * provokes a documented refusal adds it to `gate.tolerated` and nowhere else, so the tolerance is one
 * test wide instead of a standing hole in the gate.
 * @param page The browser page under test.
 * @param gate Mutable message list and tolerance list, asserted when the test finishes.
 * @param server The fixture state this test drives.
 * @param runTest Playwright's fixture callback that runs the test body.
 */
async function preparePage(
  page: Page,
  gate: ConsoleGate,
  server: I5Server,
  runTest: (value: ConsoleGate) => Promise<void>,
): Promise<void> {
  page.on("console", (message) => {
    if (message.type() !== "error") {
      return;
    }
    const location = message.location().url;
    if (isToleratedRefusal(message.text(), location, gate.tolerated)) {
      return;
    }
    gate.errors.push(`console: ${message.text()} (${location})`);
  });
  page.on("pageerror", (error) => {
    gate.errors.push(`page error: ${error.message}`);
  });
  await installI5Routes(page, server);
  await runTest(gate);
  expect(defectsOf(gate, server), "this run reported a defect the gate forbids").toEqual({
    refused: [],
    unanswered: [],
    reported: [],
  });
}

/** The extended fixture whose every page is console-gated and answered by the I5 table. */
const test = base.extend<{ consoleGate: ConsoleGate; server: I5Server }>({
  // The story starts on the resume surface, so the session route answers a signed-in session and
  // the guards pass; signing in through the form is `i5-journey.spec.ts`'s leg, not this one's.
  // eslint-disable-next-line no-empty-pattern -- Playwright passes no fixture this callback reads
  server: async ({}, use) => {
    // eslint-disable-next-line react-hooks/rules-of-hooks -- Playwright's fixture callback
    await use(createI5Server());
  },
  consoleGate: [
    async ({ page, server }, use) => {
      await preparePage(page, { errors: [], tolerated: [] }, server, use);
    },
    { auto: true },
  ],
});

/* ------------------------------------------------------------------------------------------------
 * §2 The spec-local stub layer, registered over the shared table.
 * ---------------------------------------------------------------------------------------------- */

/** One answer the spec-local layer serves instead of the shared table's. */
type Override = {
  /** Reports whether this override answers one request. */
  readonly match: (method: string, path: string) => boolean;
  /** The status and JSON document the request is answered with. */
  readonly reply: (method: string, path: string) => { readonly status?: number; readonly json: unknown };
};

/**
 * Parses one JSON request body, or reports that there was none.
 * @param route The intercepted request.
 * @returns The parsed body, or undefined for a request that carried none.
 */
function jsonBodyOf(route: Route): Record<string, unknown> | undefined {
  const text = route.request().postData();
  if (text === null || text.trim() === "") {
    return undefined;
  }
  try {
    const parsed: unknown = JSON.parse(text);
    return typeof parsed === "object" && parsed !== null && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : undefined;
  } catch {
    return undefined;
  }
}

/**
 * Registers the spec-local stub layer on one page, after the shared table.
 *
 * Playwright runs route handlers newest first, so a handler registered here is asked before
 * `installI5Routes`' catch-all and `route.fallback()` hands every request it does not own back to the
 * shared table. Each answer is recorded in the fixture's own `answered` log, so the gate's
 * answered-status rule sees an overridden 4xx exactly as it would see a table-served one.
 * @param page The browser page under test.
 * @param server The fixture state this test drives.
 * @param overrides The answers this test serves over the shared table.
 */
async function installStubLayer(
  page: Page,
  server: I5Server,
  overrides: readonly Override[],
): Promise<void> {
  await page.route("**/api/v1/**", async (route) => {
    const method = route.request().method();
    const path = decodeURIComponent(new URL(route.request().url()).pathname);
    for (const override of overrides) {
      if (!override.match(method, path)) {
        continue;
      }
      const reply = override.reply(method, path);
      const status = reply.status ?? 200;
      const record: RecordedRequest = { method, path, status, body: jsonBodyOf(route) };
      server.answered.push(record);
      await route.fulfill({ status, json: reply.json });
      return;
    }
    await route.fallback();
  });
}

/**
 * Builds the one override that answers a journey read with a document this test chose.
 * @param path Exact path the override answers.
 * @param json The document the read is answered with.
 * @returns The override, matching one `GET` on that path.
 */
function readOverride(path: string, json: unknown): Override {
  return {
    match: (method, requestPath) => method === "GET" && requestPath === path,
    reply: () => ({ status: 200, json: envelope(json) }),
  };
}

/**
 * Builds the documented `NOT_FOUND` answer a journey read publishes for an absent record.
 * @param message Safe message the route publishes.
 * @returns The failure envelope with no details and no retry.
 */
function notFound(message: string): unknown {
  return {
    schema_version: 1,
    status: "failed",
    result: {
      schema_version: 1,
      code: "NOT_FOUND",
      message,
      details: {},
      retryable: false,
    },
  };
}

/**
 * Wraps a payload in the success envelope every operation route answers with.
 * @param result Payload the route documents.
 * @returns The enveloped document.
 */
function envelope(result: unknown): unknown {
  return { schema_version: 1, status: "complete", result };
}

/* ------------------------------------------------------------------------------------------------
 * §3 Reading the rendered journey.
 * ---------------------------------------------------------------------------------------------- */

/**
 * Reads one definition-list fact of a region.
 *
 * The selector matches the exact term text, so a value is read from the fact it belongs to rather
 * than from the first definition list on the page.
 * @param scope Region that owns the definition list.
 * @param label Term text exactly as the region renders it.
 * @returns The definition that follows the term.
 */
function factValue(scope: Locator, label: string): Locator {
  return scope
    .locator(`dt:text-is("${label}")`)
    .first()
    .locator("xpath=following-sibling::dd[1]");
}

/**
 * Reads the recommendation card, which is the region its own title labels.
 * @param page The browser page under test.
 * @returns The card region, already asserted visible.
 */
async function recommendationCard(page: Page): Promise<Locator> {
  const card = page.getByRole("region", { name: ACTIVITY.title });
  await expect(card).toBeVisible();
  return card;
}

/**
 * Opens the resume surface and waits until its reads have settled on the recommendation.
 * @param page The browser page under test.
 * @returns The recommendation card.
 */
async function openJourney(page: Page): Promise<Locator> {
  await page.goto(JOURNEY_PATH);
  await expect(page.getByRole("heading", { level: 1, name: "Journey", exact: true })).toBeVisible();
  return recommendationCard(page);
}

/**
 * Reports whether one locator's element comes before another in the document.
 *
 * Document order is the structural fact the resume surface promises: the recommendation is above the
 * availability form rather than beside it.
 * @param page Page the two elements belong to.
 * @param first Element expected earlier in document order.
 * @param second Element expected later in document order.
 * @returns True when the browser reports `first` preceding `second`.
 */
async function precedes(page: Page, first: Locator, second: Locator): Promise<boolean> {
  return page.evaluate(
    ([earlier, later]) =>
      earlier !== null &&
      later !== null &&
      (earlier.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0,
    [await first.elementHandle(), await second.elementHandle()] as const,
  );
}

/**
 * Asserts that the rendered page has no axe violation at any impact level.
 * @param page The browser page under test.
 * @param state Name of the state being audited, used in the report and in the failure message.
 */
async function audit(page: Page, state: string): Promise<void> {
  const results = await new AxeBuilder({ page }).analyze();
  const found = results.violations.map(
    (violation) =>
      `${violation.id} (${violation.impact ?? "unknown"}): ${violation.help}, ` +
      `${String(violation.nodes.length)} node(s)`,
  );
  test.info().annotations.push({
    type: "axe",
    description: `${state}: ${String(results.violations.length)} violation(s)`,
  });
  expect(found, `axe reported violations on ${state}`).toEqual([]);
}

/** What one rendered page measures at one width. */
type WidthMeasurement = {
  /** The document's own scroll width, read with every disclosure open. */
  readonly scrollWidth: number;
  /** The document's client width at this viewport. */
  readonly clientWidth: number;
  /** Visible controls inside the main landmark that sit outside the viewport. */
  readonly outside: readonly string[];
  /** Visible controls inside the main landmark that cannot take focus. */
  readonly unfocusable: readonly string[];
  /** Elements still running a transition or an animation under the reduced-motion preference. */
  readonly moving: readonly string[];
  /** Number of elements the motion scan read. */
  readonly scanned: number;
};

/**
 * Measures the page it is handed, in the browser.
 *
 * A closed disclosure keeps its controls out of the tab order and gives them no box, which is
 * deliberate behaviour rather than a keyboard defect, so each closed disclosure under the main
 * landmark is opened for the scan and restored afterwards. A control inside its own horizontal
 * scroll container is reachable by scrolling that box, so only the document width has to prove it
 * fits. The motion scan reads computed durations on every element, so a rule that re-enables motion
 * inside a reduced-motion block is caught here.
 * @param page The browser page under test.
 * @returns The document width, the offending controls and every moving element.
 */
async function measureWidths(page: Page): Promise<WidthMeasurement> {
  return page.evaluate(() => {
    /**
     * Reports whether one control sits inside a horizontally scrollable ancestor.
     * @param control The control being measured.
     * @returns True when an ancestor scrolls sideways, which contains its overflow legitimately.
     */
    const inScroller = (control: Element): boolean => {
      let parent = control.parentElement;
      while (parent !== null) {
        const overflow = getComputedStyle(parent).overflowX;
        if (overflow === "auto" || overflow === "scroll") {
          return true;
        }
        parent = parent.parentElement;
      }
      return false;
    };
    const main = document.querySelector("main");
    const outside: string[] = [];
    const unfocusable: string[] = [];
    const wasClosed: HTMLDetailsElement[] = [];
    if (main === null) {
      outside.push("the page rendered no main landmark");
    } else {
      for (const disclosure of main.querySelectorAll("details")) {
        if (!disclosure.open) {
          disclosure.open = true;
          wasClosed.push(disclosure);
        }
      }
      for (const control of main.querySelectorAll("button, a[href], input, select, textarea")) {
        if (!(control instanceof HTMLElement)) {
          continue;
        }
        const rect = control.getBoundingClientRect();
        if (rect.width === 0 && rect.height === 0) {
          continue;
        }
        const name = `${control.tagName.toLowerCase()}#${control.id === "" ? "-" : control.id}`;
        if (inScroller(control)) {
          continue;
        }
        if (rect.left < -1 || rect.right > window.innerWidth + 1) {
          outside.push(
            `${name} [${String(Math.round(rect.left))}, ${String(Math.round(rect.right))}]`,
          );
        }
        if (!control.hasAttribute("disabled")) {
          control.focus();
          if (document.activeElement !== control) {
            unfocusable.push(name);
          }
        }
      }
    }
    const moving: string[] = [];
    let scanned = 0;
    for (const element of document.querySelectorAll("body, body *")) {
      scanned += 1;
      const style = getComputedStyle(element);
      const transitions = style.transitionDuration.split(",").map((value) => value.trim());
      const animations = style.animationDuration.split(",").map((value) => value.trim());
      const animated =
        style.animationName !== "none" && animations.some((value) => value !== "" && value !== "0s");
      if (transitions.some((value) => value !== "" && value !== "0s") || animated) {
        moving.push(`${element.tagName.toLowerCase()} class=${element.className.slice(0, 40)}`);
      }
    }
    // The width is read with every disclosure open, because that is the widest state the page can
    // render; only then is the page left the way the reader had it.
    const scrollWidth = document.documentElement.scrollWidth;
    const clientWidth = document.documentElement.clientWidth;
    for (const disclosure of wasClosed) {
      disclosure.open = false;
    }
    return {
      scrollWidth,
      clientWidth,
      outside,
      unfocusable,
      moving: [...new Set(moving)],
      scanned,
    };
  });
}

/**
 * Waits until the document's scroll width is stable across two consecutive frames.
 *
 * Waiting for the heading alone is not enough: a page renders its heading before the reads below it,
 * so a measurement could run against a page whose tables have not arrived.
 * @param page The browser page under test.
 */
async function settled(page: Page): Promise<void> {
  await expect
    .poll(
      async () => {
        const first = await page.evaluate(() => document.documentElement.scrollWidth);
        await page.evaluate(
          () =>
            new Promise<void>((resolve) => {
              requestAnimationFrame(() => {
                requestAnimationFrame(() => {
                  resolve();
                });
              });
            }),
        );
        return first === (await page.evaluate(() => document.documentElement.scrollWidth));
      },
      { timeout: 15_000 },
    )
    .toBe(true);
}

/**
 * Asserts one state fits the width it was rendered at, keeps every control reachable and runs no
 * motion while the reduced-motion preference is on.
 *
 * The preference is re-read on every state rather than once at the start, so a page that lost it —
 * through a navigation that reset the emulation, for example — fails where it happened.
 * @param page The browser page under test.
 * @param state Name of the state being measured, used in the failure messages.
 * @param heading Accessible name of the `h1` that proves the state has settled.
 * @param viewport The width the assertion is written for.
 * @returns The measurement, so a receipt can quote it.
 */
async function expectFits(
  page: Page,
  state: string,
  heading: string,
  viewport: { readonly label: string; readonly width: number; readonly height: number },
): Promise<WidthMeasurement> {
  await expect(page.getByRole("heading", { level: 1, name: heading, exact: true })).toBeVisible();
  const widths = await measureWidths(page);
  expect(
    widths.scrollWidth,
    `${state} scrolled sideways at ${viewport.label}: ${String(widths.scrollWidth)} > ${String(
      widths.clientWidth,
    )}`,
  ).toBeLessThanOrEqual(widths.clientWidth);
  expect(widths.outside, `${state} placed a control outside the ${viewport.label} viewport`).toEqual(
    [],
  );
  expect(widths.unfocusable, `${state} hid an enabled control from the keyboard`).toEqual([]);
  expect(widths.moving, `${state} still animated under a reduced-motion preference`).toEqual([]);
  expect(widths.scanned, `${state} scanned nothing for motion`).toBeGreaterThan(10);
  expect(
    await page.evaluate(() => matchMedia("(prefers-reduced-motion: reduce)").matches),
    "the reduced-motion preference did not reach the page",
  ).toBe(true);
  test.info().annotations.push({
    type: "width",
    description:
      `${state} at ${viewport.label}: scrollWidth=${String(widths.scrollWidth)}, ` +
      `clientWidth=${String(widths.clientWidth)}, scanned=${String(widths.scanned)}, ` +
      "moving=0, outside=0, unfocusable=0",
  });
  return widths;
}

/* ------------------------------------------------------------------------------------------------
 * §4 Test 1: the recommendation and its planned effort are readable before scrolling.
 * ---------------------------------------------------------------------------------------------- */

test("test_the_journey_shows_the_recommended_activity_and_its_planned_time_before_scrolling", async ({
  page,
}) => {
  test.setTimeout(90_000);

  for (const viewport of [PHONE, DESKTOP]) {
    // Arrange: the approved plan recommends one activity and the journey is read at this width.
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    const card = await openJourney(page);

    // browser UI: the card's own heading is the recommended activity, fully inside the first
    // viewport, so a returning learner reads which activity it is without scrolling.
    const title = card.getByRole("heading", { level: 2, name: ACTIVITY.title });
    await expect(title).toBeVisible();
    await expect(title).toBeInViewport({ ratio: 1 });

    // browser UI: the planned minutes are labelled as planned and are inside the same viewport.
    const effort = card.getByText(PLANNED_EFFORT, { exact: true });
    await expect(effort).toBeVisible();
    await expect(effort).toBeInViewport({ ratio: 1 });

    // browser UI: exactly one action is offered by the card, and it is the launch.
    const actions = card.getByRole("link");
    await expect(actions).toHaveCount(1);
    const launch = card.getByRole("link", { name: LAUNCH_LABEL });
    await expect(launch).toBeVisible();
    await expect(launch).toBeInViewport({ ratio: 1 });
    await expect(card.getByRole("button")).toHaveCount(0);

    // browser UI: the card is above the availability form, which is a disclosure at this state.
    expect(await precedes(page, card, page.getByText("Edit study time", { exact: true }))).toBe(true);

    // stub server: the card's own words come from the report the progress route published.
    await expect(card.getByText(RECOMMENDATION_REASON, { exact: true })).toBeVisible();

    test.info().annotations.push({
      type: "first-viewport",
      description: `${viewport.label}: the recommendation title, planned effort and one launch are in the first viewport`,
    });
  }
});

/* ------------------------------------------------------------------------------------------------
 * §5 Test 2: one keyboard activation opens exactly the named activity.
 * ---------------------------------------------------------------------------------------------- */

test("test_one_keyboard_activation_opens_the_named_activity_in_the_notebook", async ({
  page,
  server,
}) => {
  test.setTimeout(90_000);
  // stub server: the shared fixture's session start records no resumable turn, so this leg serves
  // the fixture's own session with the turn an earlier visit committed (§0 of the module comment).
  await installStubLayer(page, server, [
    {
      match: (method, path) => method === "POST" && path === SESSIONS_API,
      reply: () => ({ status: 200, json: envelope(RESUMED_SESSION_START) }),
    },
  ]);
  await page.setViewportSize({ width: DESKTOP.width, height: DESKTOP.height });

  // Arrange: the journey recommends one activity, and its launch names that activity and version.
  const card = await openJourney(page);
  const launch = card.getByRole("link", { name: LAUNCH_LABEL });
  const href = await launch.getAttribute("href");
  // browser UI: the producer's address carries the recommendation's own activity and plan version.
  expect(href).toBe(
    `${NOTEBOOK_PATH}?activity=${encodeURIComponent(ACTIVITY_ID)}&plan=${String(PLAN_VERSION)}`,
  );

  // Act: one key activation on the focused launch, with no pointer involved.
  await launch.focus();
  await expect(launch).toBeFocused();
  await page.keyboard.press("Enter");

  // browser UI: the notebook's top-level heading is the activity the launch named.
  await expect(page.getByRole("heading", { level: 1, name: ACTIVITY.title })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1, name: ACTIVITY.title })).toHaveCount(1);
  const address = new URL(page.url());
  expect(address.pathname).toBe(NOTEBOOK_PATH);
  expect(address.searchParams.get("activity")).toBe(ACTIVITY_ID);
  expect(address.searchParams.get("plan")).toBe(String(PLAN_VERSION));
  // browser UI: the header repeats the recommendation's planned minutes and stored type.
  await expect(page.getByText(NOTEBOOK_EYEBROW, { exact: true })).toBeVisible();

  // browser UI: the pinned lesson and pack are the fixture's own records, in the one disclosure.
  const details = page.locator("details").filter({ hasText: "Lesson details" }).first();
  await details.locator("summary").click();
  await expect(factValue(details, "Lesson version")).toHaveText(String(LESSON_VERSION));
  await expect(factValue(details, "Pack")).toContainText(`${PACK_ID} at version ${String(PACK_VERSION)}`);
  await expect(factValue(details, "Objective")).toContainText(OBJECTIVE_ID);

  // stub server: every session start this visit sent named that activity, lesson and pack.
  const starts = server.answered.filter(
    (entry) => entry.method === "POST" && entry.path === SESSIONS_API,
  );
  expect(starts.length, "the launch opened one session").toBeGreaterThanOrEqual(1);
  for (const start of starts) {
    expect(start.body).toMatchObject({
      activity_id: ACTIVITY_ID,
      lesson_version: LESSON_VERSION,
      pack: { pack_id: PACK_ID, version: PACK_VERSION },
    });
  }

  // browser UI: the recorded session came back with the exchange it stored, not a blank one.
  await expect(page.getByText(STORED_TURN.text)).toBeVisible();
  await expect(
    page.getByText(
      "Your previous session was resumed: the last committed turn at index 1 came from the session's own record.",
    ),
  ).toBeVisible();
  await expect(page.getByText(NEW_SESSION_SENTENCE)).toHaveCount(0);

  // browser UI: the plan's other scheduled activity was not opened in its place.
  await expect(
    page.getByRole("heading", { level: 1, name: "Read the reviewed evidence policy" }),
  ).toHaveCount(0);
});

/* ------------------------------------------------------------------------------------------------
 * §6 Test 3: the launch writes no plan change and preserves the approval.
 * ---------------------------------------------------------------------------------------------- */

test("test_the_launch_writes_no_plan_change_and_preserves_the_approval", async ({
  page,
  server,
}) => {
  test.setTimeout(90_000);

  // Arrange: the journey recommends the approved plan's activity, and the launch is read first.
  const card = await openJourney(page);
  const launch = card.getByRole("link", { name: LAUNCH_LABEL });
  const href = await launch.getAttribute("href");
  expect(href).toContain(`plan=${String(PLAN_VERSION)}`);

  // Act: the named activity is opened, and the dashboard behind it is read afterwards.
  await launch.click();
  await expect(page.getByRole("heading", { level: 1, name: ACTIVITY.title })).toBeVisible();
  await settled(page);
  await page.goto(PROGRESS_PATH);
  await expect(page.getByRole("heading", { level: 1, name: "Progress" })).toBeVisible();

  // browser UI: the dashboard's own pin still names the approved version and the same plan.
  const pinned = page.getByRole("region", { name: "What this recommendation is pinned to" });
  await expect(factValue(pinned, "Plan version")).toHaveText(String(PLAN_VERSION));
  await expect(factValue(pinned, "Plan")).toHaveText(PROGRESS_REPORT.plan_id);
  await expect(factValue(pinned, "Journal watermark")).toHaveText(
    String(PROGRESS_REPORT.watermark),
  );

  // stub server: the fixture's write log holds no approval, goal, target or path write at all.
  expect(server.approvals, "the launch approved nothing").toEqual([]);
  expect(server.goalWrites, "the launch wrote no goal").toEqual([]);
  expect(server.targetRevisions, "the launch revised no target").toEqual([]);
  expect(server.pathChanges, "the launch previewed or applied no path change").toEqual([]);
  const planWrites = server.answered.filter(
    (entry) => entry.method !== "GET" && entry.path.includes("/plans"),
  );
  expect(planWrites, "the launch sent no plan mutation").toEqual([]);

  // browser UI: the card was never re-approved or replaced behind the reader: a second visit to the
  // resume surface still recommends the same activity at the same version.
  const again = await openJourney(page);
  await expect(again.getByRole("heading", { level: 2, name: ACTIVITY.title })).toBeVisible();
  await expect(again.getByRole("link", { name: LAUNCH_LABEL })).toHaveAttribute("href", href ?? "");
});

/* ------------------------------------------------------------------------------------------------
 * §7 Test 4: one citation opens its exact passage and returns focus on close.
 * ---------------------------------------------------------------------------------------------- */

test("test_a_citation_opens_its_exact_passage_and_returns_focus_on_close", async ({
  page,
  server,
}) => {
  test.setTimeout(90_000);
  // stub server: the shared fixture's lesson declares no citation, so this leg serves the lesson
  // with one validated citation, the notebook read naming that source, and the stored passage.
  await installStubLayer(page, server, [
    {
      match: (method, path) => method === "POST" && path === SESSIONS_API,
      reply: () => ({
        status: 200,
        json: envelope({ ...SESSION_START, lesson: LESSON_WITH_CITATION }),
      }),
    },
    readOverride(NOTEBOOK_API, NOTEBOOK_WITH_SOURCE),
    readOverride(PASSAGE_API, PASSAGE),
  ]);
  await page.setViewportSize({ width: DESKTOP.width, height: DESKTOP.height });

  // Arrange: the notebook is open on the activity the plan recommends.
  await page.goto(NOTEBOOK_PATH);
  await expect(page.getByRole("heading", { level: 1, name: ACTIVITY.title })).toBeVisible();
  const rail = page.getByRole("complementary", { name: "Sources and your notes" });
  const citations = rail.getByRole("region", { name: "Citations in this activity" });
  await expect(citations).toBeVisible();

  // browser UI: the one marker names the published source and the citation's own locator.
  const markerName = `Source 1: ${CITATION_SNAPSHOT.title}, ${LESSON_CITATION.display_locator ?? ""}`;
  const marker = citations.getByRole("button", { name: markerName });
  await expect(marker).toBeVisible();
  // browser UI: the lesson card itself prints no second copy of the passage.
  const lesson = page.getByRole("region", { name: "Lesson" });
  await expect(lesson.getByText(PASSAGE.text)).toHaveCount(0);

  // Arrange: the reading position is recorded before the drawer opens.
  await marker.scrollIntoViewIfNeeded();
  const readingPosition = await page.evaluate(() => window.scrollY);

  // Act: one key activation opens the inspector for that citation's own span.
  await marker.focus();
  await expect(marker).toBeFocused();
  await page.keyboard.press("Enter");
  const inspector = page.getByRole("dialog", { name: "Source inspector" });
  await expect(inspector).toBeVisible();

  // stub server: the excerpt is the stored passage the fixture's span read returned, verbatim.
  const excerpt = inspector.getByText(PASSAGE.text, { exact: true });
  await expect(excerpt).toBeVisible();
  // browser UI: its facts are the stored row's own, one at a time.
  await expect(factValue(inspector, "Passage locator")).toHaveText(PASSAGE.locator);
  await expect(factValue(inspector, "Span identifier")).toHaveText(SPAN_ID);
  await expect(factValue(inspector, "Snapshot version")).toContainText(
    `${JOB_SNAPSHOT_ID} at version 1`,
  );
  await expect(factValue(inspector, "Passage content hash")).toHaveText(PASSAGE.content_hash);
  await expect(factValue(inspector, "Source")).toHaveText(CITATION_SNAPSHOT.title);
  await expect(factValue(inspector, "Access state")).toContainText("available");
  await expect(factValue(inspector, "Rights")).toContainText("metadata_only");
  await expect(factValue(inspector, "Notebook selection")).toContainText("selected");
  await expect(factValue(inspector, "Citation validation")).toContainText("validated");
  await expect(factValue(inspector, "Citation validation")).toContainText("supported");

  // Act: Escape closes the drawer.
  await page.keyboard.press("Escape");

  // browser UI: the drawer left the document, focus returned to the marker that opened it, and the
  // page behind never moved, so the reader is where they were reading.
  await expect(inspector).toHaveCount(0);
  await expect(marker).toBeFocused();
  expect(await page.evaluate(() => window.scrollY)).toBe(readingPosition);

  // stub server: the passage read was scoped to the citation's own span and asked nothing else.
  const passageReads = server.answered.filter((entry) => entry.path === PASSAGE_API);
  expect(passageReads.map((entry) => entry.method)).toEqual(["GET"]);
});

/* ------------------------------------------------------------------------------------------------
 * §8 Test 5: the narrow path never pans sideways and stays accessible.
 * ---------------------------------------------------------------------------------------------- */

test("test_the_narrow_journey_from_journey_to_progress_never_pans_sideways", async ({ page }) => {
  test.setTimeout(180_000);

  // Arrange: a small phone in portrait, with the reader asking for less motion.
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.setViewportSize({ width: PHONE.width, height: PHONE.height });

  // Assert: the resume surface fits, keeps its controls reachable, runs no motion and audits clean.
  const card = await openJourney(page);
  await expect(card.getByRole("heading", { level: 2, name: ACTIVITY.title })).toBeVisible();
  await settled(page);
  await expectFits(page, "the journey page", "Journey", PHONE);
  await audit(page, "the journey page at 375 px with reduced motion");

  // Act and assert: the recommendation opens the notebook at this width, inside the same viewport.
  await card.getByRole("link", { name: LAUNCH_LABEL }).click();
  await expect(page.getByRole("heading", { level: 1, name: ACTIVITY.title })).toBeVisible();
  await expect(page.getByRole("region", { name: "Lesson" })).toBeVisible();
  await settled(page);
  await expectFits(page, "the notebook page", ACTIVITY.title, PHONE);
  await audit(page, "the notebook page at 375 px with reduced motion");

  // browser UI: at this width the rail is a labelled drawer rather than a second column.
  await expect(page.getByRole("button", { name: "Open the sources and your notes" })).toBeVisible();
  await expect(page.getByRole("complementary", { name: "Sources and your notes" })).toHaveCount(0);

  // Act and assert: the story's third surface fits and audits at the same width.
  await page.goto(PROGRESS_PATH);
  await expect(page.getByRole("region", { name: "What this recommendation is pinned to" })).toBeVisible();
  await settled(page);
  await expectFits(page, "the progress page", "Progress", PHONE);
  await audit(page, "the progress page at 375 px with reduced motion");

  // browser UI: no identifier travelled in the address and nothing was stored by the walk.
  expect(new URL(page.url()).search).toBe("");
  expect(new URL(page.url()).hash).toBe("");
  expect(await page.evaluate(() => Object.keys(window.localStorage))).toEqual([]);
});

/* ------------------------------------------------------------------------------------------------
 * §9 Test 6: a missing recommendation explains itself and offers no launch.
 * ---------------------------------------------------------------------------------------------- */

test("test_a_missing_recommendation_explains_the_state_and_offers_the_existing_destination", async ({
  page,
  server,
  consoleGate,
}) => {
  test.setTimeout(90_000);
  // The documented absence is provoked here and tolerated here, so the gate stays strict for every
  // other test in this file.
  consoleGate.tolerated.push(MISSING_RECOMMENDATION);
  // stub server: the progress read answers the `NOT_FOUND` a journey without an approved plan returns.
  await installStubLayer(page, server, [
    {
      match: (method, path) => method === "GET" && path === PROGRESS_API,
      reply: () => ({
        status: 404,
        json: notFound("No approved plan version is reportable for this journey."),
      }),
    },
  ]);
  await page.setViewportSize({ width: DESKTOP.width, height: DESKTOP.height });

  // Arrange and act: the resume surface is opened on a journey with no approved plan to report.
  await page.goto(JOURNEY_PATH);
  await expect(page.getByRole("heading", { level: 1, name: "Journey", exact: true })).toBeVisible();

  // browser UI: the first-start card states the approval and offers its one action.
  const start = page.getByRole("region", { name: "Start learning" });
  await expect(start).toBeVisible();
  await expect(start.getByText(APPROVAL_SENTENCE)).toBeVisible();
  await expect(start.getByRole("button", { name: "Start learning" })).toBeEnabled();

  // browser UI: nothing is recommended and no launch is offered anywhere on the page.
  await expect(page.getByText("Next activity", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("link", { name: LAUNCH_LABEL })).toHaveCount(0);
  await expect(page.getByRole("region", { name: ACTIVITY.title })).toHaveCount(0);
  // browser UI: the availability form is present rather than collapsed behind a plan's disclosure.
  await expect(page.getByText("Edit study time", { exact: true })).toHaveCount(0);
  await expect(page.getByLabel("Hours per week")).toBeVisible();

  // stub server: the page asked for the plan's activities for no version at all, because the
  // progress read proved there is none to ask about.
  const activityReads = server.answered.filter((entry) => entry.path.includes("/plans/"));
  expect(activityReads).toEqual([]);
});

/* ------------------------------------------------------------------------------------------------
 * §10 Test 7: a changed recommendation never opens a different activity silently.
 * ---------------------------------------------------------------------------------------------- */

test("test_a_changed_recommendation_never_opens_a_different_activity_silently", async ({
  page,
  server,
}) => {
  test.setTimeout(90_000);
  // stub server: the progress read names an activity the approved plan no longer schedules, at the
  // plan version the report itself still carries.
  await installStubLayer(page, server, [readOverride(PROGRESS_API, STALE_RECOMMENDATION)]);
  await page.setViewportSize({ width: DESKTOP.width, height: DESKTOP.height });

  // Arrange and act: the resume surface is opened on that report.
  await page.goto(JOURNEY_PATH);
  await expect(page.getByRole("heading", { level: 1, name: "Journey", exact: true })).toBeVisible();

  // browser UI: the card states the recommended title, then that it could not be verified against
  // the approved plan; the reasons are the reads' own.
  const card = page.getByRole("region", { name: STALE_TITLE });
  await expect(card).toBeVisible();
  await expect(card.getByRole("heading", { level: 2 })).toHaveText(STALE_TITLE);
  await expect(card.getByText(UNVERIFIED_STATE, { exact: true })).toBeVisible();
  await expect(card.getByText("70 min planned")).toBeVisible();

  // browser UI: the only action is the existing Plan destination, and no launch is offered.
  await expect(card.getByRole("link")).toHaveCount(1);
  const plan = card.getByRole("link", { name: PLAN_LABEL });
  await expect(plan).toBeVisible();
  await expect(plan).toHaveAttribute("href", PLAN_PATH);
  await expect(page.getByRole("link", { name: LAUNCH_LABEL })).toHaveCount(0);

  // stub server: no session, pack or lesson was requested for the stale activity at all.
  expect(
    server.answered.filter((entry) => entry.path === SESSIONS_API),
    "no session was started for the stale activity",
  ).toEqual([]);
  expect(
    server.answered.filter((entry) => entry.path.includes("/prepare") || entry.path.includes("/lessons")),
    "no pack or lesson was requested for the stale activity",
  ).toEqual([]);

  // browser UI: the existing destination the state names is reachable and is the plan page.
  await plan.click();
  await expect(page.getByRole("heading", { level: 1, name: "Plan" })).toBeVisible();
});

/* ------------------------------------------------------------------------------------------------
 * §11 The captures and the review widths.
 * ---------------------------------------------------------------------------------------------- */

/** The Node globals this file reads, declared because the application types carry no Node ambient. */
declare const process: {
  readonly env: Record<string, string | undefined>;
  readonly cwd: () => string;
};

/** The subset of `node:fs/promises` the capture writes call. */
type FileSystemPromises = {
  /** Creates a directory, including its parents, when `recursive` is set. */
  mkdir(path: string, options: { readonly recursive: boolean }): Promise<void>;
  /** Reports whether a path exists and is reachable. */
  access(path: string): Promise<void>;
  /** Reads one file's metadata, of which only the byte size is used. */
  stat(path: string): Promise<{ readonly size: number }>;
  /** Writes UTF-8 text, replacing any file at that path. */
  writeFile(path: string, data: string, encoding: "utf8"): Promise<void>;
};

/** The subset of `node:path` the capture writes call. */
type PathModule = {
  /** Joins path segments with the platform separator. */
  join(...parts: readonly string[]): string;
  /** Resolves segments against the working directory. */
  resolve(...parts: readonly string[]): string;
  /** Returns the parent of a path. */
  dirname(path: string): string;
};

/** The one `node:child_process` member the manifest reads the commit with. */
type ExecFile = (
  file: string,
  args: readonly string[],
  options: { readonly cwd: string },
  callback: (error: Error | null, stdout: string) => void,
) => void;

/** The environment variable that turns the capture writes on. */
const CAPTURE_ENV_VAR = "E2E_CAPTURE";

/** Path segments of the revamp's screens directory, below the repository root. */
const SCREENSHOT_PARTS = ["docs", "evidence", "learning-revamp", "screens"] as const;

/** Segments that identify the repository root by walking up from the working directory. */
const ROOT_MARKER = ["docs", "evidence", "learning-revamp"] as const;

/** Name of the manifest file inside the screens directory. */
const MANIFEST_FILE = "manifest.json";

/** One surface the story records and measures. */
type Surface = {
  /** Short ASCII slug used in the capture file name. */
  readonly slug: string;
  /** Address the surface answers at. */
  readonly path: string;
  /** Accessible name of the `h1` that proves the surface has settled. */
  readonly heading: string;
  /** Region that proves the surface's own reads have arrived. */
  readonly settledRegion: string;
};

/** The resume surface, which is both the story's start and the plan's 1440 px review subject. */
const JOURNEY_SURFACE: Surface = {
  slug: "journey",
  path: JOURNEY_PATH,
  heading: "Journey",
  settledRegion: ACTIVITY.title,
};

/** The notebook surface, whose top-level heading is the activity the session opened on. */
const NOTEBOOK_SURFACE: Surface = {
  slug: "notebook",
  path: NOTEBOOK_PATH,
  heading: ACTIVITY.title,
  settledRegion: "Lesson",
};

/** The progress surface, which is the story's last page. */
const PROGRESS_SURFACE: Surface = {
  slug: "progress",
  path: PROGRESS_PATH,
  heading: "Progress",
  settledRegion: "What this recommendation is pinned to",
};

/** The three surfaces of the story, in the order the learner meets them. */
const SURFACES: readonly Surface[] = [JOURNEY_SURFACE, NOTEBOOK_SURFACE, PROGRESS_SURFACE];

/** One signed-in route of the full experience capture, named by its slug and path. */
interface FullSurface {
  readonly slug: string;
  readonly path: string;
}

/** Every signed-in route the shared I5 fixture answers, in navigation order. */
const FULL_SURFACES: readonly FullSurface[] = [
  { slug: "onboarding", path: "/app/onboarding" },
  { slug: "journey", path: "/app/journey" },
  { slug: "goal", path: "/app/journey/goal" },
  { slug: "inputs", path: "/app/journey/inputs" },
  { slug: "review", path: "/app/journey/review" },
  { slug: "plan", path: "/app/journey/plan" },
  { slug: "path", path: "/app/journey/path" },
  { slug: "notebook", path: "/app/journey/notebook" },
  { slug: "assessment", path: "/app/journey/assessment" },
  { slug: "progress", path: "/app/journey/progress" },
  { slug: "readiness", path: "/app/journey/readiness" },
  { slug: "export", path: "/app/journey/export" },
  { slug: "data-privacy", path: "/app/settings/data" },
];

/** Directory the full-experience captures are written under. */
const FULL_SCREENSHOT_PARTS: readonly string[] = [
  "docs",
  "evidence",
  "learning-revamp",
  "screens",
  "full",
];

/** One image the full-experience capture wrote, with its page and viewport. */
interface FullCapture {
  readonly page: string;
  readonly path: string;
  readonly viewport: string;
  readonly file: string;
  readonly bytes: number;
}

/** Images the full-experience capture wrote in this run. */
const fullCaptures: FullCapture[] = [];


/** One written image, as the manifest records it. */
type CaptureEntry = {
  /** Slug of the surface the image shows. */
  readonly page: string;
  /** Address the surface answered at. */
  readonly path: string;
  /** Viewport label, `widthxheight`. */
  readonly viewport: string;
  /** File name below the screens directory. */
  readonly file: string;
  /** Size of the written PNG in bytes. */
  readonly bytes: number;
};

/** Every capture written during this run, collected so the manifest is written once and last. */
const captures: CaptureEntry[] = [];

/** The commit the captures were taken at, read once and reused. */
let commitOfRun: string | null = null;

/**
 * Reports whether this run was asked to write screenshots.
 * @returns True when `E2E_CAPTURE` holds the documented `1`.
 */
function captureRequested(): boolean {
  return process.env[CAPTURE_ENV_VAR] === "1";
}

/**
 * Loads the two Node modules the capture writes need, by name.
 * @returns The narrowed module facades.
 */
async function loadNodeModules(): Promise<{ fs: FileSystemPromises; path: PathModule }> {
  const fs = (await import("node:fs/promises" as string)) as unknown as FileSystemPromises;
  const path = (await import("node:path" as string)) as unknown as PathModule;
  return { fs, path };
}

/**
 * Reports whether a directory is reachable.
 * @param fs The promise-based filesystem facade.
 * @param path Absolute path to test.
 * @returns True when the path exists and may be read.
 */
async function exists(fs: FileSystemPromises, path: string): Promise<boolean> {
  try {
    await fs.access(path);
    return true;
  } catch {
    return false;
  }
}

/**
 * Finds the repository root by walking up from the working directory.
 *
 * The anchor is the revamp's evidence directory rather than `package.json`, because that is what the
 * writes resolve below, so a wrong anchor fails with a named error instead of writing images
 * somewhere nobody will look.
 * @returns Absolute path of the repository root.
 * @throws Error If no ancestor holds the revamp evidence directory.
 */
async function repositoryRoot(): Promise<string> {
  const { fs, path } = await loadNodeModules();
  let current = path.resolve(process.cwd());
  for (let depth = 0; depth < 8; depth += 1) {
    if (await exists(fs, path.join(current, ...ROOT_MARKER))) {
      return current;
    }
    const parent = path.dirname(current);
    if (parent === current) {
      break;
    }
    current = parent;
  }
  throw new Error(
    `No ${ROOT_MARKER.join("/")} directory was found above ${path.resolve(process.cwd())}; ` +
      "the capture run must be started inside the repository.",
  );
}

/**
 * Resolves and creates the screens directory the captures are written into.
 * @returns Absolute path of the directory.
 */
async function screenshotsDirectory(): Promise<string> {
  const { fs, path } = await loadNodeModules();
  const directory = path.join(await repositoryRoot(), ...SCREENSHOT_PARTS);
  await fs.mkdir(directory, { recursive: true });
  return directory;
}

/**
 * Reads the commit the captures were taken at, from the repository itself.
 *
 * A receipt without the tree it describes is only a claim, so the commit is read with `git
 * rev-parse HEAD` inside the repository root rather than remembered by hand. A run outside a
 * repository resolves to `unknown` instead of failing: the images are still evidence, and the
 * manifest says what it could not read.
 * @param root Absolute path of the repository root.
 * @returns The full commit identifier, or `unknown`.
 */
async function headCommit(root: string): Promise<string> {
  if (commitOfRun !== null) {
    return commitOfRun;
  }
  const childProcess = (await import("node:child_process" as string)) as unknown as {
    execFile: ExecFile;
  };
  commitOfRun = await new Promise<string>((resolve) => {
    childProcess.execFile("git", ["rev-parse", "HEAD"], { cwd: root }, (error, stdout) => {
      const sha = stdout.trim();
      resolve(error !== null || sha === "" ? "unknown" : sha);
    });
  });
  return commitOfRun;
}

/**
 * Opens one surface and waits until its own reads have settled.
 * @param page The browser page under test.
 * @param surface The surface to open.
 */
async function openSurface(page: Page, surface: Surface): Promise<void> {
  await page.goto(surface.path);
  await expect(
    page.getByRole("heading", { level: 1, name: surface.heading, exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("region", { name: surface.settledRegion }).first()).toBeVisible();
  await settled(page);
}

/**
 * Captures one signed-in route at one viewport under `screens/full/`.
 *
 * The write is skipped unless `E2E_CAPTURE=1`, so an ordinary run measures the routes and writes
 * nothing. The image is viewport-sized and the caret is hidden, matching the LR-19 captures.
 * @param page The browser page showing the route.
 * @param surface The route being captured.
 * @param viewport The viewport to capture it at.
 */
async function captureFullSurface(
  page: Page,
  surface: FullSurface,
  viewport: { readonly label: string; readonly width: number; readonly height: number },
): Promise<void> {
  if (!captureRequested()) {
    return;
  }
  const { fs, path } = await loadNodeModules();
  const directory = path.join(await repositoryRoot(), ...FULL_SCREENSHOT_PARTS);
  await fs.mkdir(directory, { recursive: true });
  const file = `${surface.slug}-${viewport.label}.png`;
  const absolute = path.join(directory, file);
  await page.screenshot({ path: absolute, type: "png", caret: "hide", scale: "css" });
  const stats = await fs.stat(absolute);
  fullCaptures.push({
    page: surface.slug,
    path: surface.path,
    viewport: viewport.label,
    file,
    bytes: stats.size,
  });
}

/**
 * Writes `screens/full/manifest.json` for the full-experience captures.
 * @returns The manifest's absolute path.
 */
async function writeFullManifest(): Promise<string> {
  const { fs, path } = await loadNodeModules();
  const directory = path.join(await repositoryRoot(), ...FULL_SCREENSHOT_PARTS);
  const sorted = [...fullCaptures].sort((left, right) =>
    left.page === right.page
      ? left.viewport.localeCompare(right.viewport)
      : left.page.localeCompare(right.page),
  );
  const document = {
    schema_version: 1,
    captured_by: "frontend/tests/e2e/learning-revamp.spec.ts",
    capture_flag: `${CAPTURE_ENV_VAR}=1`,
    commit: await headCommit(await repositoryRoot()),
    viewports: [PHONE, DESKTOP].map((viewport) => ({
      label: viewport.label,
      width: viewport.width,
      height: viewport.height,
    })),
    image_count: sorted.length,
    screenshots: sorted,
  };
  const absolute = path.join(directory, "manifest.json");
  await fs.writeFile(absolute, `${JSON.stringify(document, null, 2)}\n`, "utf8");
  return absolute;
}

/**
 * Captures one surface at one viewport and records the entry for the manifest.
 *
 * The write is skipped unless `E2E_CAPTURE=1`, so an ordinary run measures the page and writes
 * nothing. The image is viewport-sized rather than full-page, matching CP14's two sets, and the caret
 * is hidden so the file is one device-independent pixel per CSS pixel.
 * @param page The browser page under test, already showing the surface.
 * @param surface The surface being captured.
 * @param viewport The viewport to capture it at.
 */
async function captureSurface(
  page: Page,
  surface: Surface,
  viewport: { readonly label: string; readonly width: number; readonly height: number },
): Promise<void> {
  if (!captureRequested()) {
    return;
  }
  const { fs, path } = await loadNodeModules();
  const directory = await screenshotsDirectory();
  await page.setViewportSize({ width: viewport.width, height: viewport.height });
  // A resize relayouts without a navigation, so the page is awaited rather than reloaded: the image
  // must show the state the assertions proved, not one a reload would reset.
  await page.evaluate(
    () =>
      new Promise<void>((resolve) => {
        requestAnimationFrame(() => {
          requestAnimationFrame(() => {
            resolve();
          });
        });
      }),
  );
  const file = `${surface.slug}-${viewport.label}.png`;
  const absolute = path.join(directory, file);
  await page.screenshot({ path: absolute, type: "png", caret: "hide", scale: "css" });
  const stats = await fs.stat(absolute);
  captures.push({
    page: surface.slug,
    path: surface.path,
    viewport: viewport.label,
    file,
    bytes: stats.size,
  });
  test.info().annotations.push({
    type: "screenshot",
    description: `${file}: ${String(Math.round(stats.size / 1024))} KB`,
  });
}

/**
 * Writes the manifest that names every image this run produced and the commit it produced them at.
 * @param directory Absolute path of the screens directory.
 * @returns The manifest's absolute path.
 */
async function writeManifest(directory: string): Promise<string> {
  const { fs, path } = await loadNodeModules();
  const sorted = [...captures].sort((left, right) =>
    left.page === right.page
      ? left.viewport.localeCompare(right.viewport)
      : left.page.localeCompare(right.page),
  );
  const document = {
    schema_version: 1,
    captured_by: "frontend/tests/e2e/learning-revamp.spec.ts",
    capture_flag: `${CAPTURE_ENV_VAR}=1`,
    commit: await headCommit(await repositoryRoot()),
    viewports: [PHONE, DESKTOP].map((viewport) => ({
      label: viewport.label,
      width: viewport.width,
      height: viewport.height,
    })),
    image_count: sorted.length,
    screenshots: sorted,
  };
  const absolute = path.join(directory, MANIFEST_FILE);
  await fs.writeFile(absolute, `${JSON.stringify(document, null, 2)}\n`, "utf8");
  return absolute;
}

test.afterAll(async () => {
  // The manifest is written once, after the last capture, so it names every image the run produced.
  if (!captureRequested() || captures.length === 0) {
    return;
  }
  await writeManifest(await screenshotsDirectory());
});

test("test_the_whole_signed_in_experience_is_captured_for_review", async ({
  page,
  consoleGate,
}) => {
  test.setTimeout(300_000);

  // The shared fixture models a build without the additive analysis-operation routes, so its
  // documented scoped 404 is the one refusal this capture provokes (the same rule LR-BR-04 added to
  // the i1/i5 gates). It is one exact path prefix, never a blanket 404 tolerance.
  consoleGate.tolerated.push({
    status: "404",
    path: /^\/api\/v1\/journeys\/[^/]+\/analysis-operations$/,
  });

  // Act: every signed-in route the shared fixture answers is opened at both review viewports. The
  // page is awaited on its own h1, not a hard-coded title, so a renamed heading is captured rather
  // than silently skipped.
  for (const viewport of [PHONE, DESKTOP]) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    for (const surface of FULL_SURFACES) {
      await page.goto(surface.path);
      await expect(page.locator("main h1").first()).toBeVisible({ timeout: 15_000 });
      await settled(page);
      await captureFullSurface(page, surface, viewport);
    }
  }

  if (captureRequested() && fullCaptures.length > 0) {
    await writeFullManifest();
  }
});

test("test_the_three_surfaces_are_captured_at_both_viewports_and_fit_the_review_widths", async ({
  page,
}) => {
  test.setTimeout(240_000);

  // Act and assert: each surface of the story is opened at both card viewports, proved settled and
  // captured there. The capture writes only under `E2E_CAPTURE=1`; the assertions always run.
  for (const viewport of [PHONE, DESKTOP]) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    for (const surface of SURFACES) {
      await openSurface(page, surface);
      await captureSurface(page, surface, viewport);
    }
  }

  // Arrange: the two extra widths the revamp plan asks a reviewer to look at, reduced motion on.
  await page.emulateMedia({ reducedMotion: "reduce" });
  for (const viewport of [REVIEW_390, REVIEW_1440]) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    for (const surface of SURFACES) {
      // browser UI: the same three surfaces fit the review width without a sideways pan.
      await openSurface(page, surface);
      await expectFits(page, `the ${surface.slug} page`, surface.heading, viewport);
    }
    // browser UI: at 1440 px the resume surface still shows the activity and its time before
    // scrolling, which is the plan's own wider statement of the first-viewport claim.
    if (viewport === REVIEW_1440) {
      await openSurface(page, JOURNEY_SURFACE);
      const card = await recommendationCard(page);
      await expect(card.getByRole("heading", { level: 2, name: ACTIVITY.title })).toBeInViewport({
        ratio: 1,
      });
      await expect(card.getByText(PLANNED_EFFORT, { exact: true })).toBeInViewport({ ratio: 1 });
    }
  }
});
