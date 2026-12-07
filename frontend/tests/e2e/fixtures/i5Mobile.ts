/**
 * Contract-shaped API stubs for the I5 mobile proof.
 *
 * **Why the answers live in a fixture module.** The mobile proof measures layout at a phone width on
 * five surfaces, and every one of them reads several nested routes (the journey list, its goal, the
 * goal's derived gap, its path, the path's progress fold and the change preview). Spelling those
 * documents out inside the spec would bury the assertions under a hundred lines of payload, so they
 * live here and the spec keeps the measurements. Nothing in this module starts a server: every
 * response is fulfilled at the HTTP boundary, exactly as `i2-i4-mobile.spec.ts` does, so the run needs
 * no port 8000, no database and no provider.
 *
 * **Every document is synthetic.** The owner, journey, requirement, evidence, objective and skill
 * identifiers are invented, the addresses use the reserved `.test` domain, and the tokens are obvious
 * placeholders. The shapes are the contract's own — each document was checked against the guard in
 * `src/api/*` that the page reads it through — so a page that accepts these stubs is a page reading
 * the contract, not a page reading a hand-built approximation.
 *
 * **Unstubbed requests are recorded, never answered.** A route this module did not foresee becomes a
 * 404 and a line in the caller's problem list, so a read added later cannot be silently proven by a
 * missing answer that happens to render as an empty state.
 */
import type { Page } from "@playwright/test";

/** Journey identifier every journey-scoped stub answers for. */
export const JOURNEY_ID = "journey:01a24276-7600-71e9-a083-f932b7e2d623";

/** Owner identifier the session view reports; synthetic, and never a real account. */
const OWNER_ID = "owner:01a24276-7600-71e9-a083-f932b7e2d623";

/** CSRF token the session view hands the pages; a placeholder, not a credential. */
const CSRF_TOKEN = "csrf-mobile-i5-token";

/** The one goal version every goal stub answers with. */
const GOAL_VERSION = 3;

/** The skill the goal's employer requirement names. */
const SKILL_EMPLOYER = "skill:structured-logging";

/** The skill the goal asks for and no accepted work covers. */
const SKILL_MISSING = "skill:api-idempotency";

/** The skill the learner added as their own target, which the gap reports as a claim. */
const SKILL_CLAIMED = "skill:http-retry-with-backoff";

/** The skill the reviewed catalogue still offers as an addition, which the editor's search finds. */
const SKILL_ADDABLE = "skill:sql-query-indexing";

/** A prerequisite the gap reports, which the goal's own targets never name. */
const SKILL_PREREQUISITE = "skill:http-semantics";

/** The employer requirement behind the first target. */
const REQUIREMENT_ONE = "requirement:0190f3a0-6000-7000-8000-abcdefabcdef";

/** Evidence the gap cites for that requirement. */
const EVIDENCE_ONE = "evidence:0190f3a0-1000-7000-8000-abcdefabcdef";

/** Objective the demonstrated row says the evidence covered. */
const OBJECTIVE_ONE = "objective:0190f3a0-3000-7000-8000-abcdefabcdef";

/**
 * A long, unbroken identifier used wherever a payload carries one.
 *
 * A real identifier is exactly this shape — an opaque prefix and a UUID — and it is the thing that
 * widens a narrow layout when nothing wraps it, so the reflow assertion is meaningful rather than a
 * proof about a page of short words.
 */
const LONG_ID = "requirement:0190f3a0-6000-7000-8000-abcdefabcdef";

/** The content hash a path version must carry: 64 lowercase hexadecimal characters. */
const CONTENT_HASH = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

/** The `/api/v1/meta` document, shaped as the route publishes it (no envelope). */
const META = {
  schema_version: 1,
  build_id: "roleward/mobile-i5",
  mode: "fixture",
  environment: "dev",
  feature_flags: {
    schema_version: 1,
    dev_fixtures: true,
    live_provider: false,
    streaming_chat: false,
  },
};

/** The session view a signed-in stub answers with. */
const SESSION = {
  schema_version: 1,
  owner_id: OWNER_ID,
  email: "learner@example.test",
  csrf_token: CSRF_TOKEN,
  expires_at: "2026-12-11T09:30:00Z",
};

/** One saved journey's list entry, as the journey list publishes it. */
const JOURNEY_SUMMARY = {
  schema_version: 1,
  journey_id: JOURNEY_ID,
  title: "Career transition",
  status: "active",
  mode: "career_transition",
  target_date: null,
  hours_per_week: 4,
  capacity_minutes: [240, 240, 240, 240, 240, 240],
  updated_at: "2026-12-04T10:14:00Z",
  version: 1,
};

/** The reviewed skill-and-concept catalogue the rail and the gap editor read. */
const SKILL_CATALOG = {
  schema_version: 1,
  document_version: 2,
  entries: [
    {
      schema_version: 1,
      id: SKILL_EMPLOYER,
      label: "Structured logging",
      definition: "Emit structured log records that a reader can filter without reading prose.",
      domain: "backend",
      applicability: "Services that emit operational logs.",
      status: "accepted",
    },
    {
      schema_version: 1,
      id: SKILL_ADDABLE,
      label: "SQL query indexing",
      definition: "Read a query plan and index the columns a filter and a join actually use.",
      domain: "data",
      applicability: null,
      status: "accepted",
    },
  ],
};

/**
 * The owner's stored skill profile the rail's skills step reads before it will commit.
 *
 * An empty skill list at version 1 is the honest answer for an owner who has never saved one: the
 * step then asserts a real version rather than guessing `null`.
 */
const SKILL_PROFILE = {
  schema_version: 1,
  version: 1,
  skills: [],
  corrections: [],
  updated_at: "2026-12-04T10:14:00Z",
};

/** The reviewed goal templates the goal page's picker reads. */
const TEMPLATE_CATALOG = {
  schema_version: 1,
  document_version: 1,
  templates: [
    {
      schema_version: 1,
      slug: "backend-service-api",
      type: "role",
      title: "Backend service API engineer",
      summary: "Reviewed preparation advice for a backend HTTP service role.",
      document_version: 1,
      targets: [
        {
          schema_version: 1,
          skill_id: SKILL_PREREQUISITE,
          priority: "essential",
          depth: "explain and apply",
          rationale: "A predictable HTTP surface is the template's first requirement.",
        },
      ],
    },
  ],
};

/** The role goal the goal page reads, carrying one employer and one learner-added target. */
const GOAL = {
  schema_version: 1,
  type: "role",
  title: "Backend service engineer",
  outcome: "Design, ship and operate one documented HTTP service.",
  job_snapshot_ref: "source:0190f3a0-5000-7000-8000-abcdefabcdef",
  template_slug: null,
  template_version: null,
  graph_version: "knowledge-graph/v1",
  version: GOAL_VERSION,
  targets: [
    {
      schema_version: 1,
      skill_id: SKILL_EMPLOYER,
      basis: "job_requirement",
      priority: "essential",
      depth: "apply",
      learner_action: null,
      source_ref: REQUIREMENT_ONE,
      source_version: 2,
    },
    {
      schema_version: 1,
      skill_id: SKILL_CLAIMED,
      basis: "learner_added",
      priority: "uncertain",
      depth: "explain",
      learner_action: "Retry one request in production and read the log line it wrote.",
      source_ref: null,
      source_version: null,
    },
  ],
};

/**
 * The goal's derived gap: the four states kept apart, one employer basis and one prerequisite.
 *
 * The counts are derived from the rows here because the client refuses a document whose counts
 * disagree with its own items, which is what makes these rows a contract-shaped fixture.
 */
const GAP_ITEMS = [
  {
    schema_version: 1,
    skill_id: SKILL_EMPLOYER,
    basis: "job_requirement",
    state: "evidenced",
    evidence_ids: [EVIDENCE_ONE],
    objective_ids: [OBJECTIVE_ONE],
    reason: `One accepted record covers this at the depth the target asks for, graded against ${LONG_ID}.`,
  },
  {
    schema_version: 1,
    skill_id: SKILL_MISSING,
    basis: "job_requirement",
    state: "missing",
    evidence_ids: [],
    objective_ids: [],
    reason: "No accepted work covers this at the depth the target asks for.",
  },
  {
    schema_version: 1,
    skill_id: SKILL_PREREQUISITE,
    basis: "role_template",
    state: "unknown",
    evidence_ids: [],
    objective_ids: [],
    reason: "Nothing establishes either way, and no claim was made about this skill.",
  },
  {
    schema_version: 1,
    skill_id: SKILL_CLAIMED,
    basis: "learner_added",
    state: "self_reported",
    evidence_ids: [],
    objective_ids: [],
    reason: "You reported this skill yourself, and nothing has validated it.",
  },
] as const;

/** The gap document, with counts the client's own relation check accepts. */
const GAP = {
  schema_version: 1,
  goal_version: GOAL_VERSION,
  graph_version: "knowledge-graph/v1",
  profile_version: 4,
  policy_version: "evidence-policy/v1",
  watermark: 58,
  target_count: GAP_ITEMS.length,
  evidenced_count: GAP_ITEMS.filter((item) => item.state === "evidenced").length,
  missing_count: GAP_ITEMS.filter((item) => item.state === "missing").length,
  unknown_count: GAP_ITEMS.filter((item) => item.state === "unknown").length,
  self_reported_count: GAP_ITEMS.filter((item) => item.state === "self_reported").length,
  items: GAP_ITEMS,
};

/** The one step key the path names as the step to open next. */
const STEP_RETRY = `${SKILL_CLAIMED}:validate`;

/** The validation step of the path, which the page offers to skip. */
const STEP_LOGGING = `${SKILL_EMPLOYER}:learn`;

/** The path version the path page reads, with a study step and a validation step. */
const PATH = {
  schema_version: 1,
  version: 3,
  goal_version: GOAL_VERSION,
  graph_version: "knowledge-graph/v1",
  profile_version: 4,
  policy_version: "path-policy/v1",
  steps: [
    {
      schema_version: 1,
      step_key: STEP_LOGGING,
      skill_id: SKILL_EMPLOYER,
      kind: "learn",
      prerequisite_step_keys: [],
      objective_ids: [OBJECTIVE_ONE],
      activity_id: "activity:0190f3a0-2000-7000-8000-abcdefabcdef",
      minutes: 45,
    },
    {
      schema_version: 1,
      step_key: STEP_RETRY,
      skill_id: SKILL_CLAIMED,
      kind: "validate",
      prerequisite_step_keys: [STEP_LOGGING],
      objective_ids: [],
      activity_id: null,
      minutes: null,
    },
  ],
  content_hash: CONTENT_HASH,
};

/** The step fold the progress read publishes beside the US-14 report. */
const FOLD = {
  schema_version: 1,
  path_version: 3,
  goal_version: GOAL_VERSION,
  watermark: 58,
  steps: [
    { schema_version: 1, step_key: STEP_LOGGING, state: "done", reason: null },
    { schema_version: 1, step_key: STEP_RETRY, state: "not_started", reason: null },
  ],
  next_step: STEP_RETRY,
  reason:
    "its prerequisite is done, its own work has not started and no blocked step comes before it.",
};

/** The stored skill rows the US-14 report publishes. */
const SKILL_ROWS = [
  {
    skill_id: SKILL_EMPLOYER,
    state: "demonstrated",
    evidence_ids: [EVIDENCE_ONE],
    objective_ids: [OBJECTIVE_ONE],
    watermark: 58,
  },
  {
    skill_id: SKILL_MISSING,
    state: "needs_review",
    evidence_ids: [],
    objective_ids: [],
    watermark: 58,
  },
  {
    skill_id: SKILL_CLAIMED,
    state: "practising",
    evidence_ids: [],
    objective_ids: [],
    watermark: 58,
  },
] as const;

/**
 * Counts the stored rows of one skill state.
 *
 * A helper rather than an inline filter so the state is read as text: the rows' own union would
 * otherwise make a state no row carries a comparison the compiler can see can never be true, and the
 * report's totals must be derived from the rows for the client's own relation check to accept them.
 * @param state IDD §5.2 state to count.
 * @returns How many rows report that state.
 */
function rowsIn(state: string): number {
  return SKILL_ROWS.filter((row) => row.state === state).length;
}

/** The US-14 report, with totals derived from its own rows. */
const PROGRESS_REPORT = {
  watermark: 58,
  plan_version: 4,
  path_version: 3,
  counts: {
    planned_activities: 12,
    completed_activities: 3,
    attempts: 5,
    accepted_evaluations: 2,
  },
  learned_minutes: 135,
  planned_minutes: 540,
  skills: SKILL_ROWS,
  demonstrated: rowsIn("demonstrated"),
  needs_review: rowsIn("needs_review"),
  not_assessed: rowsIn("not_assessed"),
};

/** The change preview the path page's panel settles on, taken against the path version above. */
const PREVIEW = {
  schema_version: 1,
  expected_path_version: 3,
  added: [`${SKILL_MISSING}:learn`, `${SKILL_MISSING}:assess`],
  removed: [],
  reordered: [STEP_LOGGING],
  minutes_delta: 60,
  affected_evidence_ids: [EVIDENCE_ONE],
  affected_rubric_ids: ["rubric:0190f3a0-4000-7000-8000-abcdefabcdef"],
};

/** One route this module answers, kept beside the stub table so the two cannot drift. */
type StubRoute = {
  /** Method the route answers. */
  readonly method: "GET" | "POST";
  /** Path below the origin, with the journey segment already substituted. */
  readonly path: string;
};

/** Encoded journey segment, built the way the API modules build it. */
const JOURNEY_SEGMENT = encodeURIComponent(JOURNEY_ID);

/** The journey-scoped routes this module answers, so a caller can name one without retyping a path. */
export const ROUTES = {
  meta: { method: "GET", path: "/api/v1/meta" },
  session: { method: "GET", path: "/api/v1/auth/session" },
  journeys: { method: "GET", path: "/api/v1/journeys" },
  skills: { method: "GET", path: "/api/v1/skills" },
  profile: { method: "GET", path: "/api/v1/skill-profile" },
  templates: { method: "GET", path: "/api/v1/goal-templates" },
  goal: { method: "GET", path: `/api/v1/journeys/${JOURNEY_SEGMENT}/goal` },
  gap: { method: "GET", path: `/api/v1/journeys/${JOURNEY_SEGMENT}/goal-gap` },
  path: { method: "GET", path: `/api/v1/journeys/${JOURNEY_SEGMENT}/path` },
  progress: { method: "GET", path: `/api/v1/journeys/${JOURNEY_SEGMENT}/path/progress` },
  preview: {
    method: "POST",
    path: `/api/v1/journeys/${JOURNEY_SEGMENT}/path/preview-change`,
  },
} as const satisfies Readonly<Record<string, StubRoute>>;

/**
 * The additive analysis-operation collection, which the build these stubs model predates.
 *
 * Every surface that mounts the goal layer probes it once, and a build without the additive routes
 * answers the contract's own scoped `404`; the pages then keep their existing reads. The prefix is
 * answered below so the probe is a described answer rather than a route this module did not foresee.
 */
const OPERATIONS_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/analysis-operations`;

/**
 * Wraps a payload in the success envelope every operation route answers with.
 * @param result Payload the route documents.
 * @returns The enveloped document.
 */
function envelope(result: unknown): unknown {
  return { schema_version: 1, status: "complete", result };
}

/**
 * Builds the failure envelope a route answers with.
 * @param code Documented error code.
 * @param message Reader-facing message the contract publishes.
 * @returns The enveloped failure document.
 */
function failure(code: string, message: string): unknown {
  return {
    schema_version: 1,
    status: "failed",
    result: {
      schema_version: 1,
      code,
      message,
      details: {},
      retryable: false,
    },
  };
}

/**
 * Answers one journey-scoped path, or reports that this module does not answer it.
 * @param suffix Path after the journey segment, for example `/goal`.
 * @param method Upper-case method the page used.
 * @returns The payload to answer with, or `null` when the suffix is not one of the stubs.
 */
function journeyPayload(suffix: string, method: string): unknown | null {
  if (suffix === "/goal" && method === "GET") {
    return GOAL;
  }
  if (suffix === "/goal-gap" && method === "GET") {
    return GAP;
  }
  if (suffix === "/path" && method === "GET") {
    return PATH;
  }
  if (suffix === "/path/progress" && method === "GET") {
    return { schema_version: 1, progress_check: FOLD, progress_report: PROGRESS_REPORT };
  }
  if (suffix === "/path/preview-change" && method === "POST") {
    return PREVIEW;
  }
  return null;
}

/**
 * Answers every request the five I5 surfaces make, at the HTTP boundary.
 *
 * One handler rather than a route per address, for the reason `i2-i4-mobile.spec.ts` gives: the pages
 * read several nested paths, and a handler that matched them individually would silently fall through
 * to the Vite server, whose dev-proxy error would make a stubbed run look like a real one.
 * @param page The browser page under test.
 * @param problems Collector the handler records an unstubbed request in.
 * @returns Nothing; the routes are installed on the page.
 */
export async function stubI5Api(page: Page, problems: string[]): Promise<void> {
  const journeyPrefix = `/api/v1/journeys/${JOURNEY_SEGMENT}`;
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const method = request.method();

    if (path === ROUTES.meta.path) {
      await route.fulfill({ json: META });
      return;
    }
    if (path === ROUTES.session.path) {
      await route.fulfill({ json: envelope(SESSION) });
      return;
    }
    if (path === ROUTES.journeys.path && method === "GET") {
      await route.fulfill({
        json: envelope({ schema_version: 1, journeys: [JOURNEY_SUMMARY] }),
      });
      return;
    }
    if (path === ROUTES.skills.path && method === "GET") {
      await route.fulfill({ json: envelope(SKILL_CATALOG) });
      return;
    }
    if (path === ROUTES.profile.path && method === "GET") {
      await route.fulfill({ json: envelope(SKILL_PROFILE) });
      return;
    }
    if (path === ROUTES.templates.path && method === "GET") {
      await route.fulfill({ json: envelope(TEMPLATE_CATALOG) });
      return;
    }
    if (path.startsWith(journeyPrefix)) {
      const payload = journeyPayload(path.slice(journeyPrefix.length), method);
      if (payload !== null) {
        await route.fulfill({ json: envelope(payload) });
        return;
      }
    }
    if (path === OPERATIONS_PATH || path.startsWith(`${OPERATIONS_PATH}/`)) {
      // The additive analysis-operation routes are not part of the build these stubs model, so every
      // one of them answers the contract's scoped `404` for a record that is not there. It is a
      // described answer, not an unstubbed request, and the console gate still names any other 404.
      await route.fulfill({
        status: 404,
        json: failure("NOT_FOUND", "No record with that identifier is visible."),
      });
      return;
    }
    // A read this module did not foresee is recorded rather than answered with a convincing document,
    // so a new route cannot quietly be proven by a placeholder that renders as an empty state.
    problems.push(`unstubbed request: ${method} ${path}`);
    await route.fulfill({
      status: 404,
      json: failure("NOT_FOUND", "No record with that identifier is visible."),
    });
  });
}
