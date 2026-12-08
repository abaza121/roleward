import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import axe from "axe-core";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "../../app/providers";
import type { Goal, GoalTemplate, GoalTemplateCatalog } from "../../api/goal";
import type { GoalGap } from "../../api/goalGap";
import {
  failureBody,
  jsonResponse,
  JOURNEY_ID,
  SESSION_VIEW,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import type { ApiStub, StubbedRequest } from "../../test/apiStubs";
import { renderRoute } from "../../test/renderRoute";
import { SessionProvider } from "../auth/SessionProvider";
import type {
  AnalysisOperationSummary,
  OperationState,
  StepPhase,
  StepState,
} from "../analysis/analysisProgress";
import { GoalPage } from "./GoalPage";
import { evidenceAnchorId } from "./goalView";
import type { JobRequirements } from "./roleAnalysis";

/**
 * Page tests for the goal and gap page.
 *
 * Every value here is invented: identifiers are synthetic, the two templates describe an invented
 * preparation, and the requirement, evidence and objective identifiers name no real record. The
 * routes are stubbed at the `fetch` boundary only — no module of the page is mocked — so an assertion
 * is about what the page does with a document in the envelope the contract publishes.
 *
 * The nine named cases are the card's acceptance: the three answers a goal needs, the advert and CV
 * reaching the journey's own intake routes, an unanalysed advert showing template targets with the
 * requirement basis named as absent, a project goal's reviewed template targets, `not_covered` stated
 * plainly with nothing saved, the expected version travelling with a save and surviving a stale
 * refusal, the gap grouped by basis and state with its evidence linked, a self-reported row labelled
 * and never demonstrated, and an unreadable gap reported instead of blank rows.
 *
 * Three further cases hold this card's reading order. One proves the goal, its targets and the gap
 * come before both intake forms; one proves a failed save that is not stale keeps every answer and
 * names the typed code, which is the Verify clause no case had proved; and one proves the intake is
 * one labelled, folded disclosure while the four states and every employer-requirement sentence stay
 * readable without opening it.
 *
 * Two further cases hold the interface's other two promises. One scans the whole rendered page with
 * axe at every impact, and one holds the phone-width layout rules the page is written to — the live
 * 375 px measurement itself belongs to the Playwright suite (`tests/e2e/i2-i4-mobile.spec.ts`), which
 * is where this repository measures a document's `scrollWidth`.
 *
 * Six further cases hold the durable advert analysis this card adds. They prove the server's own
 * stages are shown before any result, that the committed requirements render in the existing analysed
 * block, that a reload reattaches to the same saved advert without starting a second operation and
 * refuses an operation pinned to another advert, that a build without the additive route takes the
 * existing path unchanged, that a spent poll budget offers one status reread and starts nothing, and
 * that a recoverable failure leaves the saved advert and the reviewed template's targets usable. The
 * durable client's wait is injected, so no case schedules a timer or asserts on elapsed time.
 *
 * Three further cases hold the advert's own commit gesture. One proves a shortcut and a blur for the
 * same draft are one request that carries the draft's newlines; one proves a changed draft is not
 * analysable until it is saved and that the saved version re-arms the analysis action; and one
 * proves a refusal keeps the draft, moves focus to the sentence explaining it, and dispatches no
 * analysis.
 *
 * Three further cases hold the advert flow's shared rail. One proves a saved advert is still the
 * Advert step and starts no analysis of any kind, one proves a running operation holds the rail on
 * Analysis with the server's own state, and one proves a partial attempt stays on Analysis with its
 * own status and the next attempt on the same step. Two existing cases also read the rail: the
 * committed operation and the legacy path both reach Results only after the requirements document was
 * read, and the spent poll budget reads back as a reconnecting Analysis step.
 *
 * No percentage, score, mastery claim or completion total may appear anywhere on the page, and one
 * case asserts that absence rather than trusting it.
 */
/** Encoded journey segment, built the way the API modules build it. */
const JOURNEY_SEGMENT = encodeURIComponent(JOURNEY_ID);

/** Goal read and write path for the synthetic journey. */
const GOAL_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/goal`;

/** Gap read path for the synthetic journey. */
const GAP_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/goal-gap`;

/** The reviewed template catalogue path. */
const TEMPLATES_PATH = "/api/v1/goal-templates";

/** The journey's own input collection, which the advert and the CV are saved through. */
const INPUTS_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/inputs`;

/** The session route the shell reads before any page renders. */
const SESSION_PATH = "/api/v1/auth/session";

/** The durable operation's collection path for the synthetic journey. */
const OPERATIONS_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/analysis-operations`;

/** The latest-by-kind read a reload uses to reattach. */
const LATEST_OPERATION_PATH = `${OPERATIONS_PATH}?kind=job`;

/** Identifier of the durable job operation this suite scripts. */
const OPERATION_RUN_ID = "run:0190f420-6000-7000-8000-abcdefabcdef";

/** The committed result run the completed operation names, which the requirements route reads. */
const RESULT_RUN_ID = "run:0190f420-7000-7000-8000-abcdefabcdef";

/** A saved advert of another goal, whose operation must never be adopted as this advert's. */
const OTHER_SNAPSHOT_REF = "source:0190f420-8000-7000-8000-abcdefabcdef";

/** Identifier of the run the existing analysis path starts. */
const EXISTING_RUN_ID = "run:0190f420-9000-7000-8000-abcdefabcdef";

/** The durable operation's status path. */
const OPERATION_STATUS_PATH = `${OPERATIONS_PATH}/${encodeURIComponent(OPERATION_RUN_ID)}`;

/** The durable operation's explicit retry path. */
const OPERATION_RETRY_PATH = `${OPERATION_STATUS_PATH}/retry`;

/** The requirements path the committed result is read from. */
const RESULT_REQUIREMENTS_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/analyses/${encodeURIComponent(
  RESULT_RUN_ID,
)}/requirements`;

/** The existing analysis collection the fallback path starts. */
const ANALYSES_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/analyses`;

/** The existing analysis path's status read. */
const EXISTING_STATUS_PATH = `${ANALYSES_PATH}/${encodeURIComponent(EXISTING_RUN_ID)}/status`;

/** The existing analysis path's requirements read. */
const EXISTING_REQUIREMENTS_PATH = `${ANALYSES_PATH}/${encodeURIComponent(
  EXISTING_RUN_ID,
)}/requirements`;

/** One role target's canonical skill. */
const SKILL_EMPLOYER = "skill:structured-logging";

/** One role target's canonical skill, reported as missing by the gap. */
const SKILL_MISSING = "skill:api-idempotency";

/** A learner-added target's canonical skill. */
const SKILL_LEARNER = "skill:sql-query-indexing";

/** The skill the learner claims and nothing has validated. */
const SKILL_CLAIMED = "skill:http-retry-with-backoff";

/** Evidence the gap cites for the employer requirement. */
const EVIDENCE_ONE = "evidence:0190f420-1000-7000-8000-abcdefabcdef";

/** Second evidence record the gap cites for the same requirement. */
const EVIDENCE_TWO = "evidence:0190f420-2000-7000-8000-abcdefabcdef";

/** The employer requirement behind the first target. */
const REQUIREMENT_ONE = "requirement:0190f420-3000-7000-8000-abcdefabcdef";

/** The employer requirement behind the second target. */
const REQUIREMENT_TWO = "requirement:0190f420-4000-7000-8000-abcdefabcdef";

/** The saved job snapshot the role goal names. */
const SNAPSHOT_REF = "source:0190f420-5000-7000-8000-abcdefabcdef";

/** The snapshot a second, changed advert commits as its own saved version. */
const RESAVED_SNAPSHOT_REF = "source:0190f420-6000-7000-8000-abcdefabcdef";

/** A changed advert these cases type after one advert is saved, newlines included. */
const CHANGED_ADVERT_TEXT =
  "Backend engineer, payments.\n\nYou will operate one documented HTTP service in production.";

/** A goal title the tests type, which is also what a stale refusal must keep on screen. */
const TYPED_TITLE = "Backend service engineer, autumn";

/** A goal outcome the tests type. */
const TYPED_OUTCOME = "Design, ship and operate one documented HTTP service.";

/** The reviewed role template the page shows while no advert analysis exists. */
const ROLE_TEMPLATE: GoalTemplate = {
  schema_version: 1,
  slug: "backend-service-api",
  type: "role",
  title: "Backend service API engineer",
  summary: "Reviewed preparation advice for a backend HTTP service role.",
  document_version: 1,
  targets: [
    {
      schema_version: 1,
      skill_id: "skill:rest-resource-modelling",
      priority: "essential",
      depth: "explain and apply",
      rationale: "A predictable HTTP surface is the template's first requirement.",
    },
    {
      schema_version: 1,
      skill_id: "skill:api-idempotency",
      priority: "desirable",
      depth: "apply",
      rationale: "Retries make idempotency a daily concern.",
    },
  ],
};

/** The reviewed project template a project goal is built from. */
const PROJECT_TEMPLATE: GoalTemplate = {
  schema_version: 1,
  slug: "observable-service-project",
  type: "project",
  title: "An observable service project",
  summary: "Reviewed preparation advice for building one small instrumented service.",
  document_version: 2,
  targets: [
    {
      schema_version: 1,
      skill_id: "skill:structured-logging",
      priority: "essential",
      depth: "apply",
      rationale: "The project is only observable if its logs are structured.",
    },
  ],
};

/** The reviewed catalogue both template reads answer with. */
const CATALOG: GoalTemplateCatalog = {
  schema_version: 1,
  document_version: 2,
  templates: [ROLE_TEMPLATE, PROJECT_TEMPLATE],
};

/** The role goal the default stub answers with, carrying one employer and one learner target. */
const READY_GOAL: Goal = {
  schema_version: 1,
  type: "role",
  title: "Backend service engineer",
  outcome: "Design, ship and operate one documented HTTP service.",
  job_snapshot_ref: SNAPSHOT_REF,
  template_slug: null,
  template_version: null,
  graph_version: "knowledge-graph/v1",
  version: 3,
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
      skill_id: SKILL_MISSING,
      basis: "job_requirement",
      priority: "desirable",
      depth: "apply",
      learner_action: null,
      source_ref: REQUIREMENT_TWO,
      source_version: 1,
    },
    {
      schema_version: 1,
      skill_id: SKILL_LEARNER,
      basis: "learner_added",
      priority: "uncertain",
      depth: "explain",
      learner_action: "Index one query and explain the plan.",
      source_ref: null,
      source_version: null,
    },
  ],
};

/**
 * The role goal an unanalysed advert leaves behind: saved, naming its snapshot, with no target.
 *
 * This is the honest intermediate state the card names: a saved advert whose analysis has not
 * committed requirements derives no target, and the page must not fill that with an invented one.
 */
const UNANALYSED_GOAL: Goal = {
  ...READY_GOAL,
  targets: [],
};

/** The gap the default stub answers with: one employer basis, four states, a learner addition. */
const READY_GAP: GoalGap = {
  schema_version: 1,
  goal_version: 3,
  graph_version: "knowledge-graph/v1",
  profile_version: 4,
  policy_version: "evidence-policy/v1",
  watermark: 58,
  target_count: 3,
  evidenced_count: 1,
  missing_count: 1,
  unknown_count: 0,
  self_reported_count: 1,
  items: [
    {
      schema_version: 1,
      skill_id: SKILL_EMPLOYER,
      basis: "job_requirement",
      state: "evidenced",
      evidence_ids: [EVIDENCE_ONE, EVIDENCE_TWO],
      objective_ids: [],
      reason: "Two accepted records cover this at the depth the target asks for.",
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
      skill_id: SKILL_CLAIMED,
      basis: "role_template",
      state: "self_reported",
      evidence_ids: [],
      objective_ids: [],
      reason: "You claim this skill and nothing has checked it yet.",
    },
  ],
};

/** The requirement text the committed document states, which the analysed block renders. */
const COMMITTED_REQUIREMENT_TEXT = "Operate one documented HTTP service in production.";

/** The second committed requirement's text. */
const COMMITTED_SECOND_TEXT = "Review other engineers' service designs.";

/** Excerpt a verified span of the first requirement quotes. */
const COMMITTED_EXCERPT = "operate one documented HTTP service";

/** The instant every estimate case starts the frozen clock the countdown reads at. */
const ESTIMATE_START = Date.parse("2026-12-07T10:00:00.000Z");

/** Accessible name of the one estimate the progress view renders, so it is findable as a unit. */
const ESTIMATE_LABEL = "Remaining time";

/** How one scripted durable summary is built. */
type JobOperationScript = {
  /** Operation state the status route reports; `running` by default. */
  readonly state?: OperationState;
  /** Monotonic revision per run; 1 by default. */
  readonly revision?: number;
  /** State of the published advert step; the operation's own state by default. */
  readonly step?: StepState;
  /** Phase recorded for that step; `requesting_model` while it runs. */
  readonly phase?: StepPhase | null;
  /** Saved advert the operation pinned; the goal's own snapshot by default. */
  readonly sourceId?: string;
  /** Whether the server allows an explicit retry of the outcome. */
  readonly retryable?: boolean;
  /** Closed code a failed outcome published. */
  readonly errorCode?: AnalysisOperationSummary["error_code"];
  /** Committed result run the existing requirements route addresses. */
  readonly resultRunId?: string | null;
  /**
   * Absolute instant the server estimated this run's result, or undefined for a legacy document.
   *
   * Omitted by default, because the member is optional and an uncalibrated deployment omits it
   * rather than publishing an empty value.
   */
  readonly estimatedFinishAt?: string;
};

/**
 * Builds one durable job summary over the saved advert, in the frozen operation shape.
 * @param script The state, revision, step and provenance this summary states.
 * @returns The summary the scripted status route publishes.
 */
function jobOperation(script: JobOperationScript = {}): AnalysisOperationSummary {
  const state = script.state ?? "running";
  return {
    schema_version: 1,
    run_id: OPERATION_RUN_ID,
    kind: "job",
    state,
    revision: script.revision ?? 1,
    updated_at: "2026-12-07T10:00:00.000Z",
    inputs: [{ schema_version: 1, source_id: script.sourceId ?? SNAPSHOT_REF, version: 1 }],
    steps: {
      job: {
        schema_version: 1,
        state: script.step ?? state,
        phase: script.phase ?? (state === "running" ? "requesting_model" : null),
        run_id: RESULT_RUN_ID,
      },
    },
    retryable: script.retryable ?? false,
    error_code: script.errorCode ?? null,
    result_run_id: script.resultRunId ?? null,
    // A legacy document publishes no estimate at all, so the optional member is added only when the
    // script states one rather than being written as null on every fixture.
    ...(script.estimatedFinishAt === undefined
      ? {}
      : { estimated_finish_at: script.estimatedFinishAt }),
  };
}

/** The requirements document the committed result publishes, synthetic and complete. */
const COMMITTED_REQUIREMENTS: JobRequirements = {
  schema_version: 1,
  analysis_run_id: RESULT_RUN_ID,
  source_id: SNAPSHOT_REF,
  source_version: 1,
  content_hash: "0".repeat(64),
  policy_version: "analysis-policy/v1",
  prompt_version: "job-requirements/v1",
  model: "scripted-model",
  output_schema_name: "job_requirements",
  output_schema_version: 1,
  repairs: 0,
  usage: { schema_version: 1, unknown: true },
  duration_ms: 1200,
  replayed: false,
  requirements: [
    {
      schema_version: 1,
      logical_key: "operate-a-documented-service",
      text: COMMITTED_REQUIREMENT_TEXT,
      basis: "explicit",
      priority: "essential",
      spans: [
        {
          schema_version: 1,
          snapshot_id: SNAPSHOT_REF,
          start: 0,
          end: COMMITTED_EXCERPT.length,
          excerpt: COMMITTED_EXCERPT,
        },
      ],
      basis_note: null,
      uncertainty: null,
    },
    {
      schema_version: 1,
      logical_key: "review-service-designs",
      text: COMMITTED_SECOND_TEXT,
      basis: "inferred",
      priority: "desirable",
      spans: [],
      basis_note: "The advert implies this from the team's review practice.",
      uncertainty: null,
    },
  ],
  unknowns: ["Whether the team owns the on-call rotation."],
};

/** What one mounted page reads, so a test can vary one route at a time. */
type PageAnswers = {
  /** Answer of the goal read; the default is the ready role goal. */
  readonly goal?: () => Response;
  /** Answer of the gap read; the default is the ready gap. */
  readonly gap?: () => Response;
  /** Answer of the template read; the default is the reviewed catalogue. */
  readonly templates?: () => Response;
  /** Answer of a goal write; the default commits a new goal version. */
  readonly write?: (request: StubbedRequest) => Response;
  /**
   * Route answers placed before the defaults, built with the recorder so a test can script the
   * durable operation or the existing analysis path and still assert every request it caused.
   */
  readonly extra?: (record: (request: StubbedRequest) => void) => readonly ApiStub[];
  /** Wait injected into the durable client, so a scripted poll never schedules a timer. */
  readonly sleep?: (ms: number, signal: AbortSignal) => Promise<void>;
  /** Attempt schedule injected into the durable client, whose length bounds its reconnections. */
  readonly backoffMs?: readonly number[];
};

/** Every request the page sent, in order, so a test can assert what was not sent as well. */
type Recorder = {
  readonly requests: StubbedRequest[];
};

/**
 * Reads one recorded request's body as an object.
 * @param request Recorded request whose body is inspected.
 * @returns The parsed body, which the assertions read member by member.
 */
function bodyOf(request: StubbedRequest): Record<string, unknown> {
  return request.body as Record<string, unknown>;
}

/**
 * Builds the stub table one mounted page reads from.
 * @param answers Overrides for the routes a test varies, and the recorder requests are kept in.
 * @returns The stub table `stubFetch` matches by method and path.
 */
function pageStubs(answers: PageAnswers & Recorder): readonly ApiStub[] {
  return [
    { path: SESSION_PATH, respond: () => jsonResponse(200, successBody(SESSION_VIEW)) },
    {
      path: TEMPLATES_PATH,
      respond: (request) => {
        answers.requests.push(request);
        return answers.templates?.() ?? jsonResponse(200, successBody(CATALOG));
      },
    },
    {
      path: GOAL_PATH,
      respond: (request) => {
        answers.requests.push(request);
        return answers.goal?.() ?? jsonResponse(200, successBody(READY_GOAL));
      },
    },
    {
      path: GOAL_PATH,
      method: "POST",
      respond: (request) => {
        answers.requests.push(request);
        if (answers.write !== undefined) {
          return answers.write(request);
        }
        const body = bodyOf(request);
        const title = typeof body.title === "string" ? body.title : READY_GOAL.title;
        const outcome = typeof body.outcome === "string" ? body.outcome : READY_GOAL.outcome;
        const type = body.type === "project" || body.type === "new_stack" ? body.type : "role";
        return jsonResponse(
          200,
          successBody({
            ...READY_GOAL,
            type,
            title,
            outcome,
            version: READY_GOAL.version + 1,
          }),
        );
      },
    },
    {
      path: GAP_PATH,
      respond: (request) => {
        answers.requests.push(request);
        return answers.gap?.() ?? jsonResponse(200, successBody(READY_GAP));
      },
    },
    {
      path: INPUTS_PATH,
      method: "POST",
      respond: (request) => {
        answers.requests.push(request);
        return savedInput(request);
      },
    },
    {
      path: LATEST_OPERATION_PATH,
      respond: (request) => {
        answers.requests.push(request);
        // The published answer for a journey that holds no operation of this kind: a scoped 404.
        return absentOperationRoute();
      },
    },
    {
      path: OPERATIONS_PATH,
      method: "POST",
      respond: (request) => {
        answers.requests.push(request);
        return absentOperationRoute();
      },
    },
    {
      path: OPERATION_STATUS_PATH,
      respond: (request) => {
        answers.requests.push(request);
        return absentOperationRoute();
      },
    },
    {
      path: OPERATION_RETRY_PATH,
      method: "POST",
      respond: (request) => {
        answers.requests.push(request);
        return absentOperationRoute();
      },
    },
  ];
}

/**
 * Answers one additive operation route as a build without it answers.
 * @returns The documented failure envelope for an unknown route.
 */
function absentOperationRoute(): Response {
  return jsonResponse(404, failureBody("NOT_FOUND", "No analysis operation route is mounted."));
}

/**
 * Answers one saved advert or experience text with the snapshot the intake route commits.
 * @param request Recorded save, whose body decides the title and kind.
 * @param sourceId Identifier the committed snapshot answers with; the shared saved advert's by default.
 * @returns The success envelope carrying the committed snapshot.
 */
function savedInput(request: StubbedRequest, sourceId: string = SNAPSHOT_REF): Response {
  const body = request.body as Record<string, unknown>;
  const kind = typeof body.kind === "string" ? body.kind : "job_text";
  return jsonResponse(
    201,
    successBody({
      schema_version: 1,
      source_id: sourceId,
      version: 1,
      kind,
      title: kind === "job_text" ? "Pasted job advert" : "Pasted experience",
      publisher: null,
      applicability: "the job this journey targets",
      locator: `paste:${JOURNEY_ID}`,
      content_hash: "0".repeat(64),
      byte_count: 120,
      created_at: "2026-12-04T10:14:00Z",
      replayed: false,
    }),
  );
}

/** One mounted page and the record of what it asked for. */
type Mounted = {
  /** Every request the page sent, in order. */
  readonly requests: StubbedRequest[];
  /** The rendered container, for structural assertions rather than role queries. */
  readonly container: HTMLElement;
  /** Unmounts the page, which is how a test simulates leaving and reloading it. */
  readonly unmount: () => void;
};

/**
 * Mounts the page inside the shell's real providers with one stubbed fetch table.
 *
 * The page takes the journey identifier as a prop and reads no router state, so a test renders it
 * directly rather than through the application's route table, which one case below does assert. The
 * durable client's wait is injected and resolves at once, so a scripted poll never schedules a timer
 * and a test asserts request counts rather than elapsed time.
 * @param answers Overrides for the routes a test varies.
 * @returns The recorder and the container the page rendered into.
 */
function mount(answers: PageAnswers = {}): Mounted {
  const requests: StubbedRequest[] = [];
  const record = (request: StubbedRequest): void => {
    requests.push(request);
  };
  const stubs = [...(answers.extra?.(record) ?? []), ...pageStubs({ ...answers, requests })];
  vi.stubGlobal("fetch", stubFetch(stubs));
  const { container, unmount } = render(
    <AppProviders>
      <SessionProvider>
        <GoalPage
          journeyId={JOURNEY_ID}
          progressTiming={{
            sleep: answers.sleep ?? immediateSleep,
            backoffMs: answers.backoffMs ?? [0],
          }}
        />
      </SessionProvider>
    </AppProviders>,
  );
  return { requests, container, unmount };
}

/**
 * Waits at once, so a scripted poll never schedules a real timer.
 * @returns A promise that is already resolved.
 */
function immediateSleep(): Promise<void> {
  return Promise.resolve();
}

/**
 * Reads every polite announcement on screen whose text carries one fragment.
 *
 * The page has more than one live region now — the page's own sentence, the panel swap's step
 * sentence, and the statuses the analysis regions report — so an announcement is looked up by the
 * words it carries instead of by being the only `status` on screen.
 * @param fragment Text the announcement must contain.
 * @returns The matching live regions, in document order.
 */
function announcements(fragment: string): readonly HTMLElement[] {
  return screen
    .getAllByRole("status")
    .filter((node) => node.textContent?.includes(fragment) ?? false);
}

/** Where one step of the advert flow stands, read from the rail's own list.
 *
 * The rail says the state in words as well as in its styling, so this reads the words: the current
 * step is the one carrying `aria-current="step"`, a completed one is the one saying so, and every
 * other step is still ahead of the reader.
 * @param label Visible label of the step.
 * @returns `current`, `completed` or `upcoming`.
 */
function railStepState(label: string): string {
  const rail = screen.getByRole("navigation", { name: "Advert analysis steps" });
  const item = within(rail)
    .getAllByRole("listitem")
    .find((node) => node.textContent?.includes(label) ?? false);
  if (item === undefined) {
    throw new Error(`the rail holds no ${label} step`);
  }
  if (item.getAttribute("aria-current") === "step") {
    return "current";
  }
  return item.textContent?.includes("Completed") === true ? "completed" : "upcoming";
}

/**
 * Answers the goal read as a journey that states no goal yet, so the page opens its editor.
 * @returns The documented not-found envelope.
 */
function noGoal(): Response {
  return jsonResponse(404, failureBody("NOT_FOUND", "No goal was recorded."));
}

/**
 * Lets every settled promise continuation run, so a synchronously answered route takes effect.
 *
 * A stubbed transport resolves before the microtask queue drains, while a parsed `Response` body adds
 * one more continuation; one macrotask is therefore enough for a route answer to reach the page's
 * state, and nothing here waits on a real timer the page scheduled.
 * @returns A promise that resolves after that macrotask.
 */
async function flush(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => {
      setTimeout(resolve, 0);
    });
  });
}

/**
 * Writes the absolute instant a scripted estimate falls on.
 * @param milliseconds Offset from {@link ESTIMATE_START} the estimated result is expected at.
 * @returns The UTC instant the status route publishes.
 */
function instantAfter(milliseconds: number): string {
  return new Date(ESTIMATE_START + milliseconds).toISOString();
}

/**
 * Freezes the clock the countdown reads, so every remaining time this suite asserts is exact.
 *
 * The countdown reads `Date.now` and compares it with the instant the server published, so only that
 * one function is frozen: the page's timers, waits and transports keep running, and a frozen reading
 * makes a one-second redraw produce the same number rather than a value that depends on how long the
 * test took.
 * @param at Milliseconds since the epoch every clock reading reports.
 */
function frozenClock(at: number): void {
  vi.spyOn(Date, "now").mockReturnValue(at);
}

/**
 * Reads the one estimate inside a progress region, or null when the region renders none.
 * @param region The labelled progress region on screen.
 * @returns The estimate group, or null.
 */
function estimateOf(region: HTMLElement): HTMLElement | null {
  return within(region).queryByRole("group", { name: ESTIMATE_LABEL });
}

/**
 * Waits until the page has sent at least one request to one path.
 * @param page The mounted page and its recorder.
 * @param path Versioned path to wait for.
 */
async function waitForRequest(page: Mounted, path: string): Promise<void> {
  await waitFor(() => {
    expect(page.requests.some((request) => request.url === path)).toBe(true);
  });
}

/**
 * Opens the editor on a role goal, which is the one that offers an advert.
 * @returns The editor region the intake controls live in.
 */
async function roleEditor(): Promise<HTMLElement> {
  const editor = await emptyEditor();
  fireEvent.click(within(editor).getByRole("radio", { name: "A role I am preparing for" }));
  return editor;
}

/**
 * Saves one advert through the journey's own input route and waits for the committed snapshot.
 * @param page The mounted page and its recorder.
 */
async function saveAdvert(page: Mounted): Promise<void> {
  typeInto("Job advert text", "Synthetic advert text for a service role.");
  const save = screen.getByRole("button", { name: "Save the advert to this journey" });
  await waitFor(() => {
    expect(save).toHaveProperty("disabled", false);
  });
  fireEvent.click(save);
  await waitFor(() => {
    expect(page.requests.filter((request) => request.url === INPUTS_PATH)).toHaveLength(1);
  });
  await screen.findByText(/The advert is saved/);
}

/** One scripted answer: a response, or a promise the test releases when it has seen the state. */
type ScriptedAnswer = Response | Promise<Response>;

/**
 * Returns the next answer of a scripted sequence, repeating the last one when it runs out.
 *
 * A `Response` body is read once, so an answer that repeats is cloned: a status route read again
 * with the same document must answer with a fresh response rather than a consumed one. A scripted
 * sequence therefore ends with a terminal summary, a completion or a promise that never settles,
 * because a repeating in-progress summary keeps the poll reading it.
 * @param answers Scripted answers in request order.
 * @returns A function that answers one request with the next entry.
 */
function sequence(answers: readonly ScriptedAnswer[]): () => ScriptedAnswer {
  let index = 0;
  return () => {
    const answer = answers[Math.min(index, answers.length - 1)];
    index += 1;
    if (answer === undefined) {
      throw new Error("a scripted route had no answer");
    }
    return answer instanceof Response ? answer.clone() : answer;
  };
}

/**
 * Answers one job operation the way the additive routes publish it.
 *
 * The start answers a queued operation, the status reads follow the scripted sequence, the committed
 * requirements are the synthetic document, and the explicit retry answers a queued attempt. Every
 * route records the request, so a test asserts the traffic the page actually caused.
 * @param record Recorder shared with the mounted page.
 * @param answers Status sequence, and the start, requirements and retry answers to replace.
 * @returns The route answers, ready to place before the defaults.
 */
function operationStubs(
  record: (request: StubbedRequest) => void,
  answers: {
    readonly statuses: readonly ScriptedAnswer[];
    readonly start?: ScriptedAnswer;
    readonly requirements?: ScriptedAnswer;
    readonly retry?: ScriptedAnswer;
  },
): readonly ApiStub[] {
  const nextStatus = sequence(answers.statuses);
  /**
   * Builds the `202` answer the start and retry routes publish for a queued operation.
   * @param revision Revision the queued summary carries.
   * @returns The success envelope carrying that summary.
   */
  const queued = (revision: number): Response =>
    jsonResponse(
      202,
      successBody(jobOperation({ state: "queued", revision, step: "queued", phase: "queued" })),
    );
  return [
    {
      path: OPERATIONS_PATH,
      method: "POST",
      respond: (request) => {
        record(request);
        return answers.start ?? queued(1);
      },
    },
    {
      path: OPERATION_STATUS_PATH,
      respond: (request) => {
        record(request);
        return nextStatus();
      },
    },
    {
      path: RESULT_REQUIREMENTS_PATH,
      respond: (request) => {
        record(request);
        return answers.requirements ?? jsonResponse(200, successBody(COMMITTED_REQUIREMENTS));
      },
    },
    {
      path: OPERATION_RETRY_PATH,
      method: "POST",
      respond: (request) => {
        record(request);
        return answers.retry ?? queued(3);
      },
    },
  ];
}

/**
 * Reads the page heading, which is the page's one `h1`.
 * @returns The heading element.
 */
async function pageHeading(): Promise<HTMLElement> {
  return await screen.findByRole("heading", { level: 1, name: "Goal and gap" });
}

/**
 * Waits for the stored goal to be on screen and returns its region.
 * @returns The labelled goal region.
 */
async function goalRegion(): Promise<HTMLElement> {
  return await screen.findByRole("region", { name: "Your goal" });
}

/**
 * Waits for the gap report and returns its region.
 * @returns The labelled gap region.
 */
async function gapRegion(): Promise<HTMLElement> {
  return await screen.findByRole("region", { name: "The gap for this goal" });
}

/**
 * Waits for the editor the page opens on a journey with no goal.
 * @returns The labelled editor region.
 */
async function emptyEditor(): Promise<HTMLElement> {
  return await screen.findByRole("region", { name: "State your goal" });
}

/**
 * Reads one labelled text control.
 * @param label Accessible name of the control.
 * @returns The control element.
 */
function control(label: string): HTMLInputElement | HTMLTextAreaElement {
  const element = screen.getByLabelText(label);
  if (!(element instanceof HTMLInputElement) && !(element instanceof HTMLTextAreaElement)) {
    throw new Error(`${label} is not a text control`);
  }
  return element;
}

/**
 * Types one value into a labelled control.
 * @param label Accessible name of the control.
 * @param value Text to type.
 */
function typeInto(label: string, value: string): void {
  fireEvent.change(control(label), { target: { value } });
}

/**
 * Reads one labelled template choice.
 * @returns The select element.
 */
function templateSelect(): HTMLSelectElement {
  const element = screen.getByLabelText("Reviewed template");
  if (!(element instanceof HTMLSelectElement)) {
    throw new Error("Reviewed template is not a select");
  }
  return element;
}

/**
 * Reports whether one element comes before another in document order.
 * @param earlier The element expected first.
 * @param later The element expected after it.
 * @returns True when `earlier` precedes `later` in the rendered document.
 */
function precedes(earlier: HTMLElement, later: HTMLElement): boolean {
  return (earlier.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
}

/**
 * The one member of Node's file-system module the layout check calls.
 *
 * The module name is held in a variable because the application's `tsconfig` types the browser build
 * only: a literal `import("node:fs")` would need Node's ambient types, which this package
 * deliberately does not install.
 */
const NODE_FILE_SYSTEM = "node:fs";

/**
 * Reads the module stylesheet this page is written to.
 *
 * The file is read from the test process rather than imported: a Vite CSS-module import resolves to
 * an object whose keys are the hashed class names, and the layout rules a phone width depends on are
 * declarations, not class names. The path is built from the running test file so the suite does not
 * assume a working directory.
 * @returns The stylesheet text, or null when the file is not beside this test.
 */
async function readStylesheet(): Promise<string | null> {
  const loaded: unknown = await import(NODE_FILE_SYSTEM);
  if (
    typeof loaded !== "object" ||
    loaded === null ||
    typeof (loaded as Record<string, unknown>).readFileSync !== "function"
  ) {
    return null;
  }
  const reader = loaded as { readFileSync: (path: string, encoding: "utf8") => string };
  const testPath = expect.getState().testPath;
  if (testPath === undefined) {
    return null;
  }
  const directory = testPath.split(/[\\/]/u).slice(0, -1).join("/");
  try {
    return reader.readFileSync(`${directory}/GoalPage.module.css`, "utf8");
  } catch {
    return null;
  }
}

/**
 * Splits a stylesheet into one entry per block, so a rule's own declarations can be read.
 * @param css Stylesheet text.
 * @returns One entry per selector block, with its declarations joined into one string.
 */
function blocksOf(css: string): readonly { selector: string; body: string }[] {
  return [...css.matchAll(/([^{}]+)\{([^{}]*)\}/gu)].map((match) => ({
    selector: (match[1] ?? "").trim(),
    body: match[2] ?? "",
  }));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the goal and gap page", () => {
  it("test_the_page_asks_for_a_goal_type_title_and_outcome_before_saving", async () => {
    // Arrange: a journey with no goal, so the page opens its editor on empty answers.
    const page = mount({
      goal: () => jsonResponse(404, failureBody("NOT_FOUND", "No goal was recorded.")),
    });
    await pageHeading();
    const editor = await emptyEditor();

    // Act: submit without answering anything.
    fireEvent.click(within(editor).getByRole("button", { name: "Save this goal" }));

    // Assert one summary, focused, listing the three answers in document order.
    const summary = await screen.findByRole("alert");
    expect(document.activeElement).toBe(summary);
    const entries = within(summary).getAllByRole("link");
    expect(entries.map((entry) => entry.textContent)).toEqual([
      "Goal type: Choose the kind of goal you are preparing for.",
      "Short title: Enter a short title for your goal.",
      "What reaching it looks like: Say what reaching this goal looks like.",
    ]);
    // Each entry links to the control it is about, and no write was attempted.
    for (const entry of entries) {
      const href = entry.getAttribute("href") ?? "";
      expect(document.getElementById(href.slice(1))).not.toBeNull();
    }
    // The page read the reviewed templates and the goal, and it sent no write.
    expect(page.requests.map((request) => request.method)).toEqual(["GET", "GET"]);
    expect(page.requests.some((request) => request.method === "POST")).toBe(false);
    expect(
      screen.getByText("Your goal needs an answer before it can be saved."),
    ).toBeDefined();
  });

  it("test_a_role_goal_offers_the_advert_and_cv_through_the_journey_intake_routes", async () => {
    // Arrange
    const page = mount({
      goal: () => jsonResponse(404, failureBody("NOT_FOUND", "No goal was recorded.")),
    });
    await pageHeading();
    const editor = await emptyEditor();

    // Act: choose the role goal and read the provenance it offers.
    fireEvent.click(within(editor).getByRole("radio", { name: "A role I am preparing for" }));

    // Assert both intake controls belong to this page and say where they go.
    expect(within(editor).getByLabelText("Job advert text")).toBeDefined();
    expect(within(editor).getByLabelText("CV or experience text")).toBeDefined();
    expect(editor.textContent).toContain("saved to this journey");
    // No upload control is offered here: the existing journey intake routes carry the two texts.
    expect(within(editor).queryByLabelText(/choose a file/i)).toBeNull();

    // Act: save one advert through the journey's own input route. The control waits for the shell's
    // session, because the route needs its token, so the test waits for it to be enabled.
    typeInto("Job advert text", "Synthetic advert text for a service role.");
    const saveAdvert = within(editor).getByRole("button", {
      name: "Save the advert to this journey",
    });
    await waitFor(() => {
      expect(saveAdvert).toHaveProperty("disabled", false);
    });
    fireEvent.click(saveAdvert);



    // Assert the write went to the journey's input collection with the session's token.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.method === "POST")).toHaveLength(1);
    });
    const saved = page.requests.find((request) => request.method === "POST");
    expect(saved?.url).toBe(INPUTS_PATH);
    expect(saved?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(saved?.headers.get("Idempotency-Key")).toBeTruthy();
    expect(bodyOf(saved as StubbedRequest).kind).toBe("job_text");
    // The page says the advert is saved and its requirements are not analysed yet.
    await screen.findByText(/The advert is saved/);
    expect(screen.getByText(/requirements have not been analysed yet/)).toBeDefined();
  });

  it("test_an_unanalysed_advert_shows_template_targets_and_names_the_missing_basis", async () => {
    // Arrange: the goal names its saved snapshot and carries no target, which is what an advert
    // whose analysis has not committed requirements leaves behind.
    mount({
      goal: () => jsonResponse(200, successBody(UNANALYSED_GOAL)),
      gap: () =>
        jsonResponse(
          200,
          successBody({
            ...READY_GAP,
            target_count: 0,
            evidenced_count: 0,
            missing_count: 0,
            unknown_count: 0,
            self_reported_count: 0,
            items: [],
          }),
        ),
    });
    await pageHeading();
    const targets = await screen.findByRole("region", { name: "What this goal asks for" });

    // Assert the absence is stated as the reason, never filled with a target.
    expect(targets.textContent).toContain("carries no target");
    expect(targets.textContent).toContain("nothing is invented");

    // Assert the reviewed role template's targets are shown under their own heading, labelled
    // inferred, and that the page never calls one an employer requirement.
    const inferred = await screen.findByRole("heading", {
      level: 3,
      name: /without a requirement basis/,
    });
    const region = inferred.closest("div");
    expect(region).not.toBeNull();
    const text = region?.textContent ?? "";
    expect(text).toContain("not employer requirements");
    expect(text).toContain("not something an employer asked for");
    for (const target of ROLE_TEMPLATE.targets) {
      expect(text).toContain(target.skill_id);
      expect(text).toContain(`Inferred, ${ROLE_TEMPLATE.title}`);
    }
    // The employer heading labels nothing here, because no target carries that basis.
    expect(screen.queryByRole("heading", { level: 3, name: "Employer requirement" })).toBeNull();
  });

  it("test_a_project_goal_offers_the_reviewed_template_targets", async () => {
    // Arrange
    const page = mount({
      goal: () => jsonResponse(404, failureBody("NOT_FOUND", "No goal was recorded.")),
    });
    await pageHeading();
    const editor = await emptyEditor();

    // Act: choose the project goal, which has no advert.
    fireEvent.click(within(editor).getByRole("radio", { name: "A project I want to build" }));
    typeInto("Short title", TYPED_TITLE);
    typeInto("What reaching it looks like", TYPED_OUTCOME);

    // Assert the picker offers only the reviewed templates of this goal's own type.
    const select = templateSelect();
    const offered = within(select)
      .getAllByRole("option")
      .map((option) => option.textContent);
    expect(offered).toEqual([
      "Choose a reviewed template",
      PROJECT_TEMPLATE.title,
    ]);
    // A project goal offers no advert and no CV, because its targets come from the template.
    expect(within(editor).queryByLabelText("Job advert text")).toBeNull();

    // Act: choose the template and read what it asks for.
    fireEvent.change(select, { target: { value: PROJECT_TEMPLATE.slug } });
    const shown = await screen.findByRole("heading", {
      level: 3,
      name: "What this template asks for",
    });
    const text = shown.closest("div")?.textContent ?? "";
    for (const target of PROJECT_TEMPLATE.targets) {
      expect(text).toContain(target.skill_id);
      expect(text).toContain(target.rationale);
    }
    expect(text).toContain("Document version 2");

    // Act: save the goal, which pins the template's own document version.
    fireEvent.click(within(editor).getByRole("button", { name: "Save this goal" }));

    // Assert the body names the reviewed template and its pinned version, and nothing else.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.method === "POST")).toHaveLength(1);
    });
    const body = bodyOf(page.requests.find((request) => request.method === "POST") as StubbedRequest);
    expect(body.type).toBe("project");
    expect(body.template_slug).toBe(PROJECT_TEMPLATE.slug);
    expect(body.template_version).toBe(PROJECT_TEMPLATE.document_version);
    expect(body.expected_version).toBeNull();
    expect(body.job_snapshot_ref).toBeUndefined();
  });

  it("test_a_not_covered_goal_states_it_plainly_and_saves_nothing", async () => {
    // Arrange: the reviewed catalogue cannot cover the stored goal, which the route answers with an
    // explicit document rather than a failure.
    const page = mount({
      goal: () =>
        jsonResponse(
          200,
          successBody({
            state: "not_covered",
            reason: "The reviewed catalogue holds no template for this stack.",
          }),
        ),
    });
    await pageHeading();

    // Act
    const region = await screen.findByRole("region", {
      name: "The reviewed catalogue does not cover this goal",
    });

    // Assert it is stated as a state, with the server's reason and what a reader can do instead.
    expect(region.textContent).toContain(
      "The reviewed catalogue holds no template for this stack.",
    );
    expect(region.textContent).toContain("No target was invented for it");
    expect(region.textContent).toContain("Change this goal");
    // It is not an error banner, it offers no retry loop and it saved nothing.
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(page.requests.some((request) => request.method === "POST")).toBe(false);
    // No gap is derived for a goal the catalogue cannot cover, so the gap route is never read.
    expect(page.requests.some((request) => request.url === GAP_PATH)).toBe(false);
  });

  it("test_saving_carries_the_expected_version_and_keeps_edits_on_a_stale_refusal", async () => {
    // Arrange: the stored goal is version 3 and the server moves on to version 4 mid-edit.
    let writes = 0;
    const page = mount({
      write: () => {
        writes += 1;
        if (writes === 1) {
          return jsonResponse(
            409,
            failureBody("STALE_VERSION", "The goal moved on before this save.", {
              details: { expected_version: 3, actual_version: 4 },
            }),
          );
        }
        return jsonResponse(
          200,
          successBody({ ...READY_GOAL, title: TYPED_TITLE, outcome: TYPED_OUTCOME, version: 5 }),
        );
      },
    });
    await pageHeading();
    const stored = await goalRegion();
    expect(stored.textContent).toContain("Version 3");

    // Act: edit the stored goal and save it.
    fireEvent.click(within(stored).getByRole("button", { name: "Edit this goal" }));
    const editor = await screen.findByRole("region", { name: "Change your goal" });
    typeInto("Short title", TYPED_TITLE);
    fireEvent.click(within(editor).getByRole("button", { name: "Save this goal" }));

    // Assert the first write asserted the version the page read.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.method === "POST")).toHaveLength(1);
    });
    const first = bodyOf(
      page.requests.filter((request) => request.method === "POST")[0] as StubbedRequest,
    );
    expect(first.expected_version).toBe(3);

    // Assert the refusal names both versions and keeps every edit on screen.
    const staleTitle = await screen.findByText("This goal moved on while you were editing it");
    const stalePanel = staleTitle.parentElement as HTMLElement;
    expect(stalePanel.textContent).toContain(
      "You read version 3 and the server now holds version 4.",
    );
    expect(stalePanel.textContent).toContain("every answer you typed is still on screen");
    // The same sentence is announced politely, so a screen reader hears the refusal once.
    expect(announcements("You read version 3")).toHaveLength(1);
    expect(control("Short title")).toHaveProperty("value", TYPED_TITLE);
    expect(control("What reaching it looks like")).toHaveProperty("value", TYPED_OUTCOME);

    // Act: state the same edits against the version the server now holds.
    fireEvent.click(
      screen.getByRole("button", { name: "State these edits against version 4" }),
    );

    // Assert the second write asserted that version and the save is announced politely.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.method === "POST")).toHaveLength(2);
    });
    const second = bodyOf(
      page.requests.filter((request) => request.method === "POST")[1] as StubbedRequest,
    );
    expect(second.expected_version).toBe(4);
    expect(second.title).toBe(TYPED_TITLE);
    const status = await screen.findByText(/Your goal was saved as version 5\./);
    expect(status.getAttribute("role")).toBe("status");
  });

  it("test_the_goal_its_targets_and_the_gap_precede_both_intake_forms", async () => {
    // Arrange: a stored role goal, which is the page a learner reaches to review the gap.
    mount();
    await pageHeading();

    // Act: read the four regions the reading order is written against.
    const goal = await goalRegion();
    const targets = await screen.findByRole("region", { name: "What this goal asks for" });
    const gap = await gapRegion();
    const intake = await screen.findByRole("region", { name: "Your advert and experience" });

    // Assert: the goal, its targets and the gap all precede the region holding the intake forms.
    expect(precedes(goal, targets)).toBe(true);
    expect(precedes(targets, gap)).toBe(true);
    expect(precedes(gap, intake)).toBe(true);
    // Both forms live in that last region, so the order above holds for both of them at once.
    expect(intake.contains(screen.getByLabelText("Job advert text"))).toBe(true);
    expect(intake.contains(screen.getByLabelText("CV or experience text"))).toBe(true);
  });

  it("test_a_failed_save_keeps_every_answer_and_names_the_code", async () => {
    // Arrange: the server refuses the save with a typed server failure, which is not a stale version.
    const page = mount({
      write: () => jsonResponse(500, failureBody("INTERNAL", "The goal could not be written.")),
    });
    await pageHeading();
    const stored = await goalRegion();

    // Act: change both answers and save them.
    fireEvent.click(within(stored).getByRole("button", { name: "Edit this goal" }));
    const editor = await screen.findByRole("region", { name: "Change your goal" });
    typeInto("Short title", TYPED_TITLE);
    typeInto("What reaching it looks like", TYPED_OUTCOME);
    fireEvent.click(within(editor).getByRole("button", { name: "Save this goal" }));

    // Assert: one alert names the code the server answered and claims nothing was saved.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.method === "POST")).toHaveLength(1);
    });
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("Your goal was not saved")).toBeDefined();
    expect(alert.textContent).toContain("The server answered INTERNAL.");

    // Assert: both answers are still the ones the learner typed, so a refusal clears nothing.
    expect(control("Short title")).toHaveProperty("value", TYPED_TITLE);
    expect(control("What reaching it looks like")).toHaveProperty("value", TYPED_OUTCOME);
    // Assert: the page announces the refusal politely in the retained sentence and leaves the
    // editor on screen, where the answers it kept can be sent again.
    expect(
      announcements("Your goal was not saved. Every answer you typed is still on screen."),
    ).toHaveLength(1);
    expect(screen.getByRole("region", { name: "Change your goal" })).toBeDefined();
    expect(screen.queryByRole("button", { name: /State these edits against/u })).toBeNull();
  });

  it("test_the_intake_forms_are_behind_one_labelled_disclosure", async () => {
    // Arrange: a gap that reports all four states, so the labels read below are all on screen.
    mount({
      gap: () =>
        jsonResponse(
          200,
          successBody({
            ...READY_GAP,
            target_count: 4,
            unknown_count: 1,
            items: [
              ...READY_GAP.items,
              {
                schema_version: 1,
                skill_id: "skill:deployment-rollback",
                basis: "role_template",
                state: "unknown",
                evidence_ids: [],
                objective_ids: [],
                reason: "Nothing establishes this either way yet.",
              },
            ],
          }),
        ),
    });
    await pageHeading();
    await goalRegion();
    await gapRegion();

    // Act: read the intake region and the disclosure that holds both forms.
    const intake = await screen.findByRole("region", { name: "Your advert and experience" });
    const disclosure = intake.querySelector("details");
    expect(disclosure).not.toBeNull();
    if (disclosure === null) {
      throw new Error("the intake is not a disclosure");
    }
    const summary = disclosure.querySelector("summary");

    // Assert: it is named by its summary, folded on first render, and holds both forms.
    expect(summary?.textContent?.trim()).toBe("Your advert and experience");
    expect(disclosure.open).toBe(false);
    expect(disclosure.contains(screen.getByLabelText("Job advert text"))).toBe(true);
    expect(disclosure.contains(screen.getByLabelText("CV or experience text"))).toBe(true);

    // Assert: the review is not folded with it — the four states stay words on the page and every
    // employer-requirement sentence is readable without opening the intake.
    for (const label of [
      "Evidenced by accepted work",
      "Missing",
      "Unknown",
      "Self-reported claim, not validated",
    ]) {
      expect(screen.getAllByText(label, { exact: true }).length).toBeGreaterThan(0);
    }
    for (const requirement of [
      `From requirement ${REQUIREMENT_ONE} at version 2.`,
      `From requirement ${REQUIREMENT_TWO} at version 1.`,
    ]) {
      expect(screen.getAllByText(requirement).length).toBeGreaterThan(0);
      expect(within(intake).queryByText(requirement)).toBeNull();
    }
  });

  it("test_the_gap_groups_by_basis_and_state_and_links_the_evidence", async () => {
    // Arrange
    mount();
    await pageHeading();
    const gap = await gapRegion();

    // Assert the two basis groups are labelled by what each may claim, and the state groups are
    // labelled by state with the count the document itself reported.
    expect(within(gap).getByRole("heading", { level: 3, name: "Employer requirement" })).toBeDefined();
    expect(
      within(gap).getByRole("heading", {
        level: 3,
        name: "Inferred from a reviewed role template",
      }),
    ).toBeDefined();
    expect(
      within(gap).getByRole("heading", { level: 4, name: "Evidenced by accepted work: 1 skill" }),
    ).toBeDefined();
    expect(within(gap).getByRole("heading", { level: 4, name: "Missing: 1 skill" })).toBeDefined();
    expect(
      within(gap).getByRole("heading", {
        level: 4,
        name: "Self-reported claim, not validated: 1 skill",
      }),
    ).toBeDefined();

    // Assert each row names its skill, the requirement it came from and the server's own reason.
    const evidencedRow = within(gap)
      .getByText(SKILL_EMPLOYER)
      .closest("li") as HTMLElement;
    expect(evidencedRow.textContent).toContain(`From requirement ${REQUIREMENT_ONE} at version 2.`);
    expect(evidencedRow.textContent).toContain(READY_GAP.items[0]?.reason ?? "");

    // Assert each evidence identifier links to the register entry that names its citers.
    for (const evidenceId of [EVIDENCE_ONE, EVIDENCE_TWO]) {
      const link = within(evidencedRow).getByRole("link", { name: evidenceId });
      const href = link.getAttribute("href") ?? "";
      expect(href.startsWith("#")).toBe(true);
      const entry = document.getElementById(href.slice(1));
      expect(entry).not.toBeNull();
      expect(entry?.textContent).toContain(evidenceId);
      expect(entry?.textContent).toContain(SKILL_EMPLOYER);
      // The anchor is minted from the evidence identifier itself, so the same record always lands
      // on the same entry wherever it is cited.
      expect(href.endsWith(evidenceAnchorId("x", evidenceId).slice(2))).toBe(true);
    }
    // The missing row cites no evidence, because its state denies coverage.
    const missingRow = within(gap).getByText(SKILL_MISSING).closest("li") as HTMLElement;
    expect(within(missingRow).queryAllByRole("link")).toHaveLength(0);
    expect(missingRow.textContent).toContain(`From requirement ${REQUIREMENT_TWO} at version 1.`);
  });

  it("test_a_self_reported_target_is_labelled_and_never_demonstrated", async () => {
    // Arrange
    mount();
    await pageHeading();
    const gap = await gapRegion();

    // Act
    const row = within(gap).getByText(SKILL_CLAIMED).closest("li") as HTMLElement;

    // Assert the row is labelled a claim, carries the server's reason and offers no evidence link.
    expect(row.textContent).toContain("Self-reported claim, not validated");
    expect(row.textContent).toContain("You claim this skill and nothing has checked it yet.");
    expect(within(row).queryAllByRole("link")).toHaveLength(0);
    // Assert its state group is separate from the evidenced one, so no count merges them.
    const stateGroup = row.closest("div") as HTMLElement;
    expect(stateGroup.textContent).toContain("A claim is not evidence");
    // Assert nothing anywhere on the page calls a self-report demonstrated, mastered or a score.
    const page = screen.getByRole("region", { name: "Goal and gap" });
    const text = page.textContent ?? "";
    expect(text).not.toMatch(/demonstrated/i);
    expect(text).not.toMatch(/\bmaster/i);
    expect(text).not.toMatch(/\bscore\b/i);
    expect(text).not.toMatch(/\d+%/u);
    expect(page.querySelector("progress")).toBeNull();
  });

  it("test_an_unreadable_gap_document_is_reported_without_rendering_blank_rows", async () => {
    // Arrange: one item is missing its required reason, so the seam refuses the whole document
    // rather than letting a row render with an empty explanation.
    mount({
      gap: () =>
        jsonResponse(
          200,
          successBody({
            ...READY_GAP,
            items: [{ ...READY_GAP.items[0], reason: undefined }],
            evidenced_count: 1,
            missing_count: 0,
            self_reported_count: 0,
          }),
        ),
    });
    await pageHeading();

    // Act
    const notice = await screen.findByRole("region", { name: "The gap could not be read" });

    // Assert the failure is reported with the typed code and nothing is invented to fill the gap.
    expect(notice.textContent).toContain("The server answered INTERNAL.");
    expect(screen.queryByRole("region", { name: "The gap for this goal" })).toBeNull();
    expect(screen.queryByText(/evidence:/u)).toBeNull();
    expect(screen.queryByRole("heading", { name: "Evidence cited on this page" })).toBeNull();
    // The goal itself is still readable, so the failure is scoped to the gap.
    expect(await goalRegion()).toBeDefined();
  });

  it("test_the_rendered_page_has_no_axe_violation_at_any_impact", async () => {
    // Arrange: the settled page, which holds the editor, the goal, its targets and the gap.
    const { container } = mount();
    await pageHeading();
    await goalRegion();
    await gapRegion();

    // Act: the whole rendered page, with axe's default rule set and no rule excluded.
    const results = await axe.run(container);

    // Assert nothing was reported at any impact level.
    expect(
      results.violations.map((violation) => `${violation.id} (${String(violation.impact)})`),
    ).toEqual([]);
    // One rule cannot be decided here and is reported as incomplete rather than as a violation:
    // `color-contrast` needs a canvas and computed layout, which jsdom does not provide. Contrast is
    // measured in a real browser by the Playwright axe pass, so this suite does not silence the rule
    // and does not claim to have measured it.
    expect(results.incomplete.map((entry) => entry.id)).toEqual(["color-contrast"]);
  });

  it("test_the_page_holds_the_layout_rules_that_keep_a_375_px_viewport_from_scrolling", async () => {
    // Arrange: the page as it renders with a stored goal, and the stylesheet it is written to.
    const { container } = mount();
    await pageHeading();
    await gapRegion();

    // Assert nothing on the page sets a width or a position by hand, so no rule can pin it wider
    // than the viewport; the layout is declared once, in the module stylesheet.
    const page = screen.getByRole("region", { name: "Goal and gap" });
    expect(page.querySelectorAll("[style]")).toHaveLength(0);
    expect(page.querySelectorAll("table")).toHaveLength(0);
    expect(container.querySelectorAll("[style]")).toHaveLength(0);

    // Assert the stylesheet's own rules: no fixed pixel width anywhere, every flexible row wraps,
    // every flex child may shrink, the phone case is the base rule and the wide case is the query.
    const css = await readStylesheet();
    expect(css).not.toBeNull();
    const text = css ?? "";
    expect(text).not.toMatch(/[^-]width:\s*\d+px/u);
    expect(text).toMatch(/flex-wrap:\s*wrap/u);
    expect(text).toMatch(/flex-direction:\s*column/u);
    expect((text.match(/min-width:\s*0/gu) ?? []).length).toBeGreaterThanOrEqual(4);
    expect(text).toMatch(/@media \(prefers-reduced-motion: no-preference\)/u);
    // Every transition sits inside that query, so a reduced-motion preference removes the motion.
    const reducedIndex = text.indexOf("@media (prefers-reduced-motion: no-preference)");
    for (const match of text.matchAll(/transition:/gu)) {
      expect(match.index ?? 0).toBeGreaterThan(reducedIndex);
    }
    // Every interactive class carries the 44 px minimum target the shell publishes.
    for (const selector of [
      ".button",
      ".secondaryButton",
      ".input",
      ".select",
      ".textarea",
      ".summaryLink",
      ".evidenceLink",
    ]) {
      const block = blocksOf(text).find((entry) => entry.selector.split(",").map((part) => part.trim()).includes(selector));
      expect(block, selector).toBeDefined();
      expect(block?.body).toContain("min-block-size: var(--roleward-target-min)");
    }
    // A radio's own box stays native, so the labelled row around it carries the 44 px target.
    expect(text).toMatch(/\.choiceRow \{[^}]*min-block-size: var\(--roleward-target-min\)/u);
    // The one column layout is the base rule, so a 375 px viewport reads the unqualified rules.
    expect(text).toMatch(/@media \(min-width: 48rem\)/u);
  });

  it("test_the_page_is_reached_at_the_address_the_route_table_publishes", async () => {
    // Arrange: the page mounted through the application's own route table rather than directly, so
    // the address, the session guard and the journey resolver are all the shipped ones.
    vi.stubGlobal("fetch", stubFetch(pageStubs({ requests: [] })));
    const router = renderRoute("/app/journey/goal");

    // Act
    const heading = await screen.findByRole("heading", { level: 1, name: "Goal and gap" });

    // Assert: the address resolves this page and is not redirected elsewhere.
    expect(router.state.location.pathname).toBe("/app/journey/goal");
    expect(heading).toBeDefined();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });

  it("test_shows_the_durable_operation_s_progress_before_any_result", async () => {
    // Arrange: a status route that answers one running summary and then holds the completion until
    // the test has read the intermediate state, so nothing here races the poll.
    let release: (response: Response) => void = () => {
      throw new Error("the status route was not asked yet");
    };
    const pending = new Promise<Response>((resolve) => {
      release = resolve;
    });
    const running = jsonResponse(200, successBody(jobOperation({ revision: 2 })));
    const page = mount({
      goal: noGoal,
      extra: (record) => operationStubs(record, { statuses: [running, pending] }),
    });
    await pageHeading();
    await roleEditor();
    await saveAdvert(page);

    // Act: analyse the saved advert, which is the durable operation the server now owns.
    fireEvent.click(screen.getByRole("button", { name: "Analyse this advert" }));

    // Assert: the progress region appears before any result exists, with the server's own stage.
    const progress = await screen.findByRole("region", { name: "Analysis progress" });
    const status = within(progress).getByRole("status");
    await waitFor(() => {
      expect(status.textContent).toBe("The advert is waiting for the model.");
    });
    expect(
      within(progress)
        .getAllByRole("listitem")
        .filter((step) => step.getAttribute("aria-current") === "step"),
    ).toHaveLength(1);
    expect(progress.textContent).not.toMatch(/\d+\s*%/u);
    expect(progress.querySelector("progress")).toBeNull();
    // Assert: the committed block is not on screen yet, and nothing is announced as a result.
    expect(screen.queryByText("What the advert requires")).toBeNull();
    // Assert: the advert stays on screen with its text intact, and its field is locked while the
    // operation runs, so no second advert can be saved over it mid-analysis.
    expect(screen.getByText(/The advert is saved/)).toBeDefined();
    expect(control("Job advert text")).toHaveProperty("value", "");
    expect(control("Job advert text")).toHaveProperty("disabled", true);

    // Assert: the start named the saved advert and carried the session's token and a replay key.
    const start = page.requests.find(
      (request) => request.url === OPERATIONS_PATH && request.method === "POST",
    ) as StubbedRequest;
    expect(start.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(start.headers.get("Idempotency-Key")).toBeTruthy();
    expect(bodyOf(start)).toEqual({ schema_version: 1, kind: "job", source_id: SNAPSHOT_REF });

    // Act: the operation commits its result and its committed document becomes readable.
    await act(async () => {
      release(
        jsonResponse(
          200,
          successBody(
            jobOperation({
              state: "complete",
              revision: 3,
              step: "complete",
              phase: "ready",
              resultRunId: RESULT_RUN_ID,
            }),
          ),
        ),
      );
    });

    // Assert: the existing analysed block replaces the progress, with the committed requirements.
    expect(await screen.findByText("What the advert requires")).toBeDefined();
    expect(screen.getByText(COMMITTED_REQUIREMENT_TEXT)).toBeDefined();
    expect(screen.queryByRole("region", { name: "Analysis progress" })).toBeNull();
    // Assert: which requests the operation cost — two status reads and one requirements read.
    expect(
      page.requests.filter((request) => request.url === OPERATION_STATUS_PATH),
    ).toHaveLength(2);
    expect(
      page.requests.filter((request) => request.url === RESULT_REQUIREMENTS_PATH),
    ).toHaveLength(1);
  });

  it("test_renders_the_committed_requirements_when_the_operation_completes", async () => {
    // Arrange: the operation answers complete on its first status read and names the committed run.
    const complete = jsonResponse(
      200,
      successBody(
        jobOperation({
          state: "complete",
          revision: 2,
          step: "complete",
          phase: "ready",
          resultRunId: RESULT_RUN_ID,
        }),
      ),
    );
    const page = mount({
      goal: noGoal,
      extra: (record) => operationStubs(record, { statuses: [complete] }),
    });
    await pageHeading();
    await roleEditor();
    await saveAdvert(page);

    // Act
    fireEvent.click(screen.getByRole("button", { name: "Analyse this advert" }));

    // Assert: the same analysed block the existing path renders, with the same counts and wording.
    expect(await screen.findByText("What the advert requires")).toBeDefined();
    // Assert: the rail reaches Results only now, with both steps behind the reader.
    expect(railStepState("Results")).toBe("current");
    expect(railStepState("Analysis")).toBe("completed");
    expect(railStepState("Advert")).toBe("completed");
    expect(
      screen.getByText(/^Step 3 of 3: Results\. The committed analysis was read/u),
    ).toBeDefined();
    expect(screen.getByText(/The analysis committed 2 statements\./u)).toBeDefined();
    expect(screen.getByText(COMMITTED_REQUIREMENT_TEXT)).toBeDefined();
    expect(screen.getByText(COMMITTED_SECOND_TEXT)).toBeDefined();
    expect(screen.getByText("essential")).toBeDefined();
    expect(screen.getByText("The advert states this.")).toBeDefined();
    expect(screen.getByText("Inferred from the advert, not stated outright.")).toBeDefined();
    expect(screen.getByText(`“${COMMITTED_EXCERPT}”`)).toBeDefined();
    expect(screen.getByText(/The analysis left 1 point open/)).toBeDefined();
    expect(screen.queryByRole("region", { name: "Analysis progress" })).toBeNull();
    // Assert: the requirements were read from the committed run the summary named, not the
    // operation's own run, because that is the run the existing detail route addresses.
    expect(
      page.requests.filter((request) => request.url === RESULT_REQUIREMENTS_PATH),
    ).toHaveLength(1);
  });

  it("test_reattaches_to_the_same_saved_advert_after_a_reload_without_starting_a_second_operation", async () => {
    // Arrange: a first mount whose latest operation belongs to another saved advert. The stored goal
    // names this advert, so that operation must not be adopted as its own.
    const foreign = mount({
      extra: (record) => [
        {
          path: LATEST_OPERATION_PATH,
          respond: (request) => {
            record(request);
            return jsonResponse(
              200,
              successBody(jobOperation({ revision: 1, sourceId: OTHER_SNAPSHOT_REF })),
            );
          },
        },
      ],
    });
    await pageHeading();
    await goalRegion();
    await waitForRequest(foreign, LATEST_OPERATION_PATH);
    await flush();

    // Assert: a foreign operation is never followed and nothing is shown for it.
    expect(
      foreign.requests.filter((request) => request.url === OPERATION_STATUS_PATH),
    ).toHaveLength(0);
    expect(screen.queryByRole("region", { name: "Analysis progress" })).toBeNull();
    foreign.unmount();

    // Arrange: the reloaded page, whose latest job operation pins this goal's own saved advert.
    const completeAfterReload = jsonResponse(
      200,
      successBody(
        jobOperation({
          state: "complete",
          revision: 3,
          step: "complete",
          phase: "ready",
          resultRunId: RESULT_RUN_ID,
        }),
      ),
    );
    const reloaded = mount({
      extra: (record) => [
        {
          path: LATEST_OPERATION_PATH,
          respond: (request) => {
            record(request);
            return jsonResponse(200, successBody(jobOperation({ revision: 2 })));
          },
        },
        ...operationStubs(record, { statuses: [completeAfterReload] }),
      ],
    });
    await pageHeading();

    // Act: the page reattaches from the route alone, with no operation handle stored anywhere.
    expect(await screen.findByText("What the advert requires")).toBeDefined();

    // Assert: one latest read and one status read recovered the same operation, and the committed
    // document was read through the existing requirements route.
    expect(
      reloaded.requests.filter((request) => request.url === LATEST_OPERATION_PATH),
    ).toHaveLength(1);
    expect(
      reloaded.requests.filter((request) => request.url === OPERATION_STATUS_PATH),
    ).toHaveLength(1);
    expect(
      reloaded.requests.filter((request) => request.url === RESULT_REQUIREMENTS_PATH),
    ).toHaveLength(1);
    // Assert: nothing started, retried or re-saved the advert on either mount.
    expect(reloaded.requests.filter((request) => request.method === "POST")).toHaveLength(0);
    expect(foreign.requests.filter((request) => request.method === "POST")).toHaveLength(0);
    expect(reloaded.requests.some((request) => request.url === ANALYSES_PATH)).toBe(false);
  });

  it("test_latest_404_is_absent_and_starts_nothing", async () => {
    // Arrange: the page opens on a saved advert whose journey holds no job operation, which the
    // contract answers with the scoped 404 rather than an empty success document.
    const page = mount({ goal: noGoal });
    await pageHeading();
    await roleEditor();
    await saveAdvert(page);
    await waitForRequest(page, LATEST_OPERATION_PATH);
    await flush();

    // Assert: the absence is one collection read and no error of the page.
    expect(
      page.requests.filter((request) => request.url === LATEST_OPERATION_PATH),
    ).toHaveLength(1);
    expect(page.requests.filter((request) => request.method === "POST")).toHaveLength(1);
    expect(page.requests.some((request) => request.url === OPERATIONS_PATH)).toBe(false);

    // Assert: nothing was reattached, followed or started from that answer.
    expect(
      page.requests.filter((request) => request.url === OPERATION_STATUS_PATH),
    ).toHaveLength(0);
    expect(page.requests.some((request) => request.url === ANALYSES_PATH)).toBe(false);
    expect(screen.queryByRole("region", { name: "Analysis progress" })).toBeNull();
    expect(screen.getByText(/The advert is saved/)).toBeDefined();
  });

  it("test_falls_back_to_the_existing_analysis_path_when_the_durable_route_is_absent", async () => {
    // Arrange: a build that answers 404 on every additive operation route, as the build before the
    // route existed does, together with the existing analysis path's three answers.
    const page = mount({
      goal: noGoal,
      extra: (record) => [
        {
          path: LATEST_OPERATION_PATH,
          respond: (request) => {
            record(request);
            return absentOperationRoute();
          },
        },
        {
          path: OPERATIONS_PATH,
          method: "POST",
          respond: (request) => {
            record(request);
            return absentOperationRoute();
          },
        },
        {
          path: OPERATION_STATUS_PATH,
          respond: (request) => {
            record(request);
            return absentOperationRoute();
          },
        },
        {
          path: OPERATION_RETRY_PATH,
          method: "POST",
          respond: (request) => {
            record(request);
            return absentOperationRoute();
          },
        },
        {
          path: ANALYSES_PATH,
          method: "POST",
          respond: (request) => {
            record(request);
            return jsonResponse(201, {
              schema_version: 1,
              status: "complete",
              operation: "analyse_job",
              run_id: EXISTING_RUN_ID,
              result: {
                schema_version: 1,
                replayed: false,
                source_id: SNAPSHOT_REF,
                source_version: 1,
                job_run_id: null,
                candidate_run_id: null,
              },
            });
          },
        },
        {
          path: EXISTING_STATUS_PATH,
          respond: (request) => {
            record(request);
            return jsonResponse(
              200,
              successBody({
                run_id: EXISTING_RUN_ID,
                operation: "analyse_job",
                status: "complete",
                result_available: true,
              }),
            );
          },
        },
        {
          path: EXISTING_REQUIREMENTS_PATH,
          respond: (request) => {
            record(request);
            return jsonResponse(200, successBody(COMMITTED_REQUIREMENTS));
          },
        },
      ],
    });
    await pageHeading();
    await roleEditor();
    await saveAdvert(page);
    await waitForRequest(page, LATEST_OPERATION_PATH);
    await flush();

    // Act: analyse the advert, which the page must do exactly as it did before the durable route.
    fireEvent.click(screen.getByRole("button", { name: "Analyse this advert" }));

    // Assert: the existing analysed block appears, carrying the same committed requirements.
    expect(await screen.findByText("What the advert requires")).toBeDefined();
    // Assert: a build without the additive route reaches the same Results step, so the legacy path
    // is rendered through the same rail rather than beside it.
    expect(railStepState("Results")).toBe("current");
    expect(railStepState("Analysis")).toBe("completed");
    expect(railStepState("Advert")).toBe("completed");
    expect(screen.getByText(/The analysis committed 2 statements\./u)).toBeDefined();
    expect(screen.getByText(COMMITTED_REQUIREMENT_TEXT)).toBeDefined();
    expect(screen.queryByRole("region", { name: "Analysis progress" })).toBeNull();

    // Assert: today's requests are what the page sent — one input save, one probe of the durable
    // start route that answered 404, and then the existing analysis collection. The absence the
    // mount's latest read reported started nothing, and the refused probe queued nothing.
    expect(
      page.requests.filter((request) => request.method === "POST").map((request) => request.url),
    ).toEqual([INPUTS_PATH, OPERATIONS_PATH, ANALYSES_PATH]);
    expect(
      page.requests.filter((request) => request.url === OPERATION_STATUS_PATH),
    ).toHaveLength(0);
    expect(
      page.requests.filter((request) => request.url === OPERATION_RETRY_PATH),
    ).toHaveLength(0);
    expect(
      page.requests.filter((request) => request.url === LATEST_OPERATION_PATH),
    ).toHaveLength(1);
    expect(page.requests.filter((request) => request.url === EXISTING_STATUS_PATH)).toHaveLength(1);
    expect(
      page.requests.filter((request) => request.url === EXISTING_REQUIREMENTS_PATH),
    ).toHaveLength(1);
  });

  it("test_offers_reread_after_the_poll_budget_is_spent_and_starts_nothing_new", async () => {
    // Arrange: one running summary, then unreadable status reads until the injected budget of two
    // attempts is spent, then a readable answer for the explicit reread.
    const running = jsonResponse(200, successBody(jobOperation({ revision: 2 })));
    const unreadable = jsonResponse(
      500,
      failureBody("INTERNAL", "The status could not be read.", { retryable: true }),
    );
    const readAgain = jsonResponse(
      200,
      successBody(jobOperation({ revision: 3, phase: "validating" })),
    );
    const page = mount({
      goal: noGoal,
      extra: (record) =>
        operationStubs(record, { statuses: [running, unreadable, unreadable, readAgain] }),
    });
    await pageHeading();
    await roleEditor();
    await saveAdvert(page);

    // Act: start the operation and let its status reads fail past the injected budget.
    fireEvent.click(screen.getByRole("button", { name: "Analyse this advert" }));

    // Assert: the timeout offers one explicit reread, keeps the last known stage and starts nothing.
    const reread = await screen.findByRole("button", { name: "Read the status again" });
    // Assert: an operation whose progress cannot be read is still the Analysis step, and it is
    // stated as reconnecting rather than as a result.
    expect(railStepState("Analysis")).toBe("current");
    expect(railStepState("Results")).toBe("upcoming");
    expect(
      screen.getByText(/^Step 2 of 3: Analysis\. The analysis has not finished/u),
    ).toBeDefined();
    const progress = screen.getByRole("region", { name: "Analysis progress" });
    expect(within(progress).getByRole("status").textContent).toBe(
      "The advert is waiting for the model.",
    );
    expect(screen.getByText(/still running on the server/)).toBeDefined();
    expect(progress.textContent).not.toMatch(/\d+\s*%/u);
    expect(screen.getByText(/The advert is saved/)).toBeDefined();
    expect(control("Job advert text")).toHaveProperty("disabled", false);
    const postsBefore = page.requests.filter((request) => request.method === "POST").length;
    const readsBefore = page.requests.filter(
      (request) => request.url === OPERATION_STATUS_PATH,
    ).length;

    // Act: ask for one fresh status read.
    fireEvent.click(reread);

    // Assert: exactly one status read followed, the newer stage is shown, and nothing was started.
    // The running view is its own element rather than the timeout view, so the region is read again
    // instead of through the element the timeout rendered.
    await waitFor(() => {
      expect(
        within(screen.getByRole("region", { name: "Analysis progress" })).getByRole("status")
          .textContent,
      ).toBe("The advert is checking the answer.");
    });
    expect(
      page.requests.filter((request) => request.url === OPERATION_STATUS_PATH),
    ).toHaveLength(readsBefore + 1);
    expect(page.requests.filter((request) => request.method === "POST")).toHaveLength(postsBefore);
    expect(
      page.requests.filter((request) => request.url === OPERATION_RETRY_PATH),
    ).toHaveLength(0);
    expect(screen.queryByRole("button", { name: "Read the status again" })).toBeNull();
  });

  it("test_keeps_the_saved_advert_and_the_template_targets_usable_after_a_recoverable_failure", async () => {
    // Arrange: the server decides the attempt failed and allows one explicit retry; the retry then
    // answers with a queued attempt whose status reports a new phase, and the read after that one is
    // held open so the retried attempt stays at that stage for the assertions below.
    const frozen = new Promise<Response>(() => {
      // Never answered: the page is unmounted at the end of the case, and no timer waits on it.
    });
    const failed = jsonResponse(
      200,
      successBody(
        jobOperation({
          state: "failed",
          revision: 2,
          step: "failed",
          retryable: true,
          errorCode: "PROVIDER_UNAVAILABLE",
        }),
      ),
    );
    const retried = jsonResponse(
      200,
      successBody(jobOperation({ revision: 4, phase: "validating" })),
    );
    const page = mount({
      goal: noGoal,
      extra: (record) =>
        operationStubs(record, { statuses: [failed, retried, frozen] }),
    });
    await pageHeading();
    await roleEditor();
    await saveAdvert(page);

    // Act: start the operation, which the server ends as a retryable failure.
    fireEvent.click(screen.getByRole("button", { name: "Analyse this advert" }));

    // Assert: the outcome is stated with one explicit retry, and no second analysis was started.
    const retry = await screen.findByRole("button", { name: "Try again" });
    const progress = screen.getByRole("region", { name: "Analysis progress" });
    expect(within(progress).getByRole("status").textContent).toBe("The advert failed.");
    expect(progress.querySelectorAll("button")).toHaveLength(1);
    expect(progress.textContent).not.toMatch(/\d+\s*%/u);

    // Assert: the saved advert, its field and the reviewed template's targets all stay usable.
    expect(screen.getByText(/The advert is saved/)).toBeDefined();
    expect(screen.getByText(/has not committed any requirements yet/)).toBeDefined();
    expect(control("Job advert text")).toHaveProperty("disabled", false);
    expect(
      screen.getByRole("heading", { level: 3, name: /without a requirement basis/ }),
    ).toBeDefined();
    for (const target of ROLE_TEMPLATE.targets) {
      expect(screen.getByText(target.skill_id)).toBeDefined();
    }
    expect(page.requests.filter((request) => request.url === OPERATIONS_PATH)).toHaveLength(1);

    // Act: the learner retries explicitly, which is the only way an attempt begins again.
    fireEvent.click(retry);

    // Assert: one retry request under a fresh replay key, followed by the new attempt's status.
    await waitFor(() => {
      expect(
        within(screen.getByRole("region", { name: "Analysis progress" })).getByRole("status")
          .textContent,
      ).toBe("The advert is checking the answer.");
    });
    const retryRequest = page.requests.find(
      (request) => request.url === OPERATION_RETRY_PATH && request.method === "POST",
    ) as StubbedRequest;
    const startRequest = page.requests.find(
      (request) => request.url === OPERATIONS_PATH && request.method === "POST",
    ) as StubbedRequest;
    expect(retryRequest.headers.get("Idempotency-Key")).toBeTruthy();
    expect(retryRequest.headers.get("Idempotency-Key")).not.toBe(
      startRequest.headers.get("Idempotency-Key"),
    );
    expect(page.requests.filter((request) => request.url === OPERATIONS_PATH)).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("test_commits_a_multiline_advert_once_when_the_shortcut_and_the_blur_race", async () => {
    // Arrange: a save route that holds its answer, so both commit gestures for one draft arrive while
    // that save is still in flight, which is the race the coalescing rule exists for.
    const held: { release: (response: Response) => void } = {
      release: () => {
        throw new Error("the save route was not asked yet");
      },
    };
    const pending = new Promise<Response>((resolve) => {
      held.release = resolve;
    });
    const page = mount({
      goal: noGoal,
      extra: (record) => [
        {
          path: INPUTS_PATH,
          method: "POST",
          respond: (request) => {
            record(request);
            return pending;
          },
        },
      ],
    });
    await pageHeading();
    await roleEditor();
    const draft = "Backend engineer, payments.\n\nYou will operate one documented HTTP service.";
    typeInto("Job advert text", draft);

    // Act: the shortcut commits the draft, and leaving the field arrives before that save settles.
    fireEvent.keyDown(control("Job advert text"), { key: "Enter", ctrlKey: true });
    fireEvent.focusOut(control("Job advert text"));

    // Assert: both gestures are one request, carrying the draft exactly as typed, newlines and all.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.url === INPUTS_PATH)).toHaveLength(1);
    });
    const saved = page.requests.find((request) => request.url === INPUTS_PATH) as StubbedRequest;
    expect(bodyOf(saved).text).toBe(draft);
    expect(bodyOf(saved).kind).toBe("job_text");
    expect(saved.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(saved.headers.get("Idempotency-Key")).toBeTruthy();
    // The draft stays where the learner left it while the write is pending, and the field is locked.
    expect(control("Job advert text")).toHaveProperty("value", draft);
    expect(control("Job advert text")).toHaveProperty("disabled", true);
    // Nothing is inferred from a save: neither analysis route was dispatched for it.
    expect(page.requests.some((request) => request.url === OPERATIONS_PATH)).toBe(false);
    expect(page.requests.some((request) => request.url === ANALYSES_PATH)).toBe(false);

    // Act: the held save commits its snapshot.
    await act(async () => {
      held.release(savedInput(saved));
    });

    // Assert: the saved version is on screen and only it arms the analysis action; nothing started.
    expect(await screen.findByText(/The advert is saved/)).toBeDefined();
    expect(await screen.findByRole("button", { name: "Analyse this advert" })).toBeDefined();
    expect(page.requests.filter((request) => request.url === INPUTS_PATH)).toHaveLength(1);
    expect(page.requests.some((request) => request.url === OPERATIONS_PATH)).toBe(false);
    expect(page.requests.some((request) => request.url === ANALYSES_PATH)).toBe(false);
  });

  it("test_re_arms_the_analysis_action_when_a_changed_advert_is_saved", async () => {
    // Arrange: the second save commits a new saved version, as a changed advert does. The scripted
    // status stays running on a read that is held open, so the armed action can be read mid-analysis.
    let saves = 0;
    const running = jsonResponse(
      200,
      successBody(jobOperation({ revision: 2, sourceId: RESAVED_SNAPSHOT_REF })),
    );
    const held = new Promise<Response>(() => {
      // Never answered: the page is unmounted at the end of the case, and no timer waits on it.
    });
    const page = mount({
      goal: noGoal,
      extra: (record) => [
        {
          path: INPUTS_PATH,
          method: "POST",
          respond: (request) => {
            record(request);
            saves += 1;
            return saves === 1
              ? savedInput(request)
              : savedInput(request, RESAVED_SNAPSHOT_REF);
          },
        },
        ...operationStubs(record, { statuses: [running, held] }),
      ],
    });
    await pageHeading();
    await roleEditor();
    await saveAdvert(page);
    const firstAction = await screen.findByRole("button", { name: "Analyse this advert" });
    expect(firstAction).toHaveProperty("disabled", false);

    // Act: change the advert text without committing it.
    typeInto("Job advert text", CHANGED_ADVERT_TEXT);

    // Assert: the pinned advert is no longer the text in the field, so no action is offered for it.
    expect(screen.queryByRole("button", { name: "Analyse this advert" })).toBeNull();
    expect(screen.getByText(/has changed since it was saved/u)).toBeDefined();
    expect(page.requests.some((request) => request.url === OPERATIONS_PATH)).toBe(false);

    // Act: commit the changed text with the Command+Enter gesture.
    fireEvent.keyDown(control("Job advert text"), { key: "Enter", metaKey: true });

    // Assert: the changed text was saved as its own version and that version re-arms the action.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.url === INPUTS_PATH)).toHaveLength(2);
    });
    const secondSave = page.requests.filter(
      (request) => request.url === INPUTS_PATH && request.method === "POST",
    )[1] as StubbedRequest;
    expect(bodyOf(secondSave).text).toBe(CHANGED_ADVERT_TEXT);
    const rearmed = await screen.findByRole("button", { name: "Analyse this advert" });
    expect(rearmed).toHaveProperty("disabled", false);
    expect(screen.queryByText(/has changed since it was saved/u)).toBeNull();

    // Act: activate the re-armed action.
    fireEvent.click(rearmed);

    // Assert: the analysis names the version just saved, not the advert it replaced.
    await waitFor(() => {
      expect(
        page.requests.filter(
          (request) => request.url === OPERATIONS_PATH && request.method === "POST",
        ),
      ).toHaveLength(1);
    });
    const start = page.requests.find(
      (request) => request.url === OPERATIONS_PATH && request.method === "POST",
    ) as StubbedRequest;
    expect(bodyOf(start)).toEqual({
      schema_version: 1,
      kind: "job",
      source_id: RESAVED_SNAPSHOT_REF,
    });
    expect(page.requests.some((request) => request.url === ANALYSES_PATH)).toBe(false);
  });

  it("test_keeps_the_advert_draft_and_focuses_the_refusal_when_the_save_fails", async () => {
    // Arrange: an intake route that refuses the save, which is what no saved version leaves behind.
    const page = mount({
      goal: noGoal,
      extra: (record) => [
        {
          path: INPUTS_PATH,
          method: "POST",
          respond: (request) => {
            record(request);
            return jsonResponse(
              503,
              failureBody("SOURCE_UNAVAILABLE", "The source could not be read."),
            );
          },
        },
      ],
    });
    await pageHeading();
    await roleEditor();
    typeInto("Job advert text", CHANGED_ADVERT_TEXT);

    // Act: leaving the field commits the draft, which the server refuses.
    fireEvent.focusOut(control("Job advert text"));

    // Assert: the refusal is announced where the learner is, and focus moves to that sentence.
    const refusal = await screen.findByText(/trying again sends it once/u);
    expect(document.activeElement).toBe(refusal);
    expect(control("Job advert text")).toHaveProperty("value", CHANGED_ADVERT_TEXT);
    expect(control("Job advert text")).toHaveProperty("disabled", false);
    // Assert: no saved version exists, so no analysis action is offered and nothing was dispatched.
    expect(screen.queryByRole("button", { name: "Analyse this advert" })).toBeNull();
    expect(page.requests.some((request) => request.url === OPERATIONS_PATH)).toBe(false);
    expect(page.requests.some((request) => request.url === ANALYSES_PATH)).toBe(false);

    // Act: retry the retained draft with the shortcut.
    fireEvent.keyDown(control("Job advert text"), { key: "Enter", ctrlKey: true });

    // Assert: a retry is one new request under the same replay key, so a committed attempt replays.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.url === INPUTS_PATH)).toHaveLength(2);
    });
    const saves = page.requests.filter(
      (request) => request.url === INPUTS_PATH && request.method === "POST",
    );
    expect(saves[1]?.headers.get("Idempotency-Key")).toBe(saves[0]?.headers.get("Idempotency-Key"));
  });

  it("test_states_the_advert_flow_and_starts_nothing_from_a_saved_advert", async () => {
    // Arrange: a journey with no goal, so the page opens its editor on an empty role goal.
    const page = mount({ goal: noGoal });
    await pageHeading();
    await roleEditor();

    // Assert: the flow opens on Advert, with the two steps it has not reached still ahead of it.
    expect(railStepState("Advert")).toBe("current");
    expect(railStepState("Analysis")).toBe("upcoming");
    expect(railStepState("Results")).toBe("upcoming");
    expect(screen.getByText(/^Step 1 of 3: Advert\. Save the advert/u)).toBeDefined();

    // Act: save the advert, which pins the version an analysis would read.
    await saveAdvert(page);
    await waitForRequest(page, LATEST_OPERATION_PATH);
    await flush();

    // Assert: a saved advert is still the Advert step, and the analyse action is the only way on.
    expect(railStepState("Advert")).toBe("current");
    expect(railStepState("Analysis")).toBe("upcoming");
    expect(
      screen.getByText(/^Step 1 of 3: Advert\. The advert this goal reads is saved/u),
    ).toBeDefined();
    expect(screen.getByRole("button", { name: "Analyse this advert" })).toBeDefined();
    // Assert: saving sent one request and started no analysis of any kind.
    expect(page.requests.filter((request) => request.method === "POST")).toHaveLength(1);
    expect(page.requests.some((request) => request.url === OPERATIONS_PATH)).toBe(false);
    expect(page.requests.some((request) => request.url === ANALYSES_PATH)).toBe(false);
  });

  it("test_holds_the_rail_on_analysis_while_the_operation_runs", async () => {
    // Arrange: one running summary, then a status read that is held open, so the running state can
    // be read without racing the poll.
    const running = jsonResponse(200, successBody(jobOperation({ revision: 2 })));
    const held = new Promise<Response>(() => {
      // Never answered: the page is unmounted at the end of the case.
    });
    const page = mount({
      goal: noGoal,
      extra: (record) => operationStubs(record, { statuses: [running, held] }),
    });
    await pageHeading();
    await roleEditor();
    await saveAdvert(page);

    // Act: analyse the saved advert, which is the learner's own explicit action.
    fireEvent.click(screen.getByRole("button", { name: "Analyse this advert" }));

    // Assert: the rail moves to Analysis and states what the server is doing.
    await waitFor(() => {
      expect(railStepState("Analysis")).toBe("current");
    });
    expect(railStepState("Advert")).toBe("completed");
    expect(railStepState("Results")).toBe("upcoming");
    expect(screen.getByText(/^Step 2 of 3: Analysis\. The server is working/u)).toBeDefined();
    // Assert: no panel claims a result while the operation runs.
    expect(screen.queryByText("What the advert requires")).toBeNull();
    expect(screen.queryByText(/^Step 3 of 3/u)).toBeNull();
  });

  it("test_keeps_a_partial_operation_on_analysis_with_its_own_status", async () => {
    // Arrange: an operation the server ends as partial and does not offer to retry, which is the
    // outcome a page must never present as a result.
    const partial = jsonResponse(
      200,
      successBody(
        jobOperation({
          state: "partial",
          step: "partial",
          retryable: false,
          errorCode: "PROVIDER_UNAVAILABLE",
        }),
      ),
    );
    const page = mount({
      goal: noGoal,
      extra: (record) => operationStubs(record, { statuses: [partial] }),
    });
    await pageHeading();
    await roleEditor();
    await saveAdvert(page);

    // Act
    fireEvent.click(screen.getByRole("button", { name: "Analyse this advert" }));

    // Assert: the flow stays on Analysis and states the outcome the server reported.
    await waitFor(() => {
      expect(railStepState("Analysis")).toBe("current");
    });
    expect(railStepState("Advert")).toBe("completed");
    expect(railStepState("Results")).toBe("upcoming");
    expect(
      screen.getByText(
        /^Step 2 of 3: Analysis\. The attempt ended without a result; the server reported PROVIDER_UNAVAILABLE\./u,
      ),
    ).toBeDefined();
    expect(screen.getByRole("alert").textContent).toContain(
      "The advert analysis did not finish; the server reported PROVIDER_UNAVAILABLE.",
    );
    // Assert: no result is claimed, and the step the reader is on offers the next attempt.
    expect(screen.queryByText("What the advert requires")).toBeNull();
    expect(screen.getByRole("button", { name: "Analyse this advert" })).toBeDefined();
    // Assert: nothing retried or restarted the analysis by itself.
    expect(
      page.requests.filter((request) => request.url === OPERATION_RETRY_PATH),
    ).toHaveLength(0);
    expect(page.requests.filter((request) => request.url === OPERATIONS_PATH)).toHaveLength(1);
  });

  describe("the estimate the server published", () => {
    afterEach(() => {
      vi.restoreAllMocks();
    });

    it("test_shows_the_published_estimate_of_the_running_operation", async () => {
      // Arrange: a calibrated deployment, which publishes the instant its result is expected at, and
      // a status route that holds the operation at its first stage after the first read.
      frozenClock(ESTIMATE_START);
      const running = jsonResponse(
        200,
        successBody(jobOperation({ revision: 2, estimatedFinishAt: instantAfter(90_000) })),
      );
      const held = new Promise<Response>(() => {
        // Never answered: the operation stays at that stage and the case unmounts the page.
      });
      const page = mount({
        goal: noGoal,
        extra: (record) => operationStubs(record, { statuses: [running, held] }),
      });
      await pageHeading();
      await roleEditor();
      await saveAdvert(page);

      // Act
      fireEvent.click(screen.getByRole("button", { name: "Analyse this advert" }));

      // Assert: exactly one estimate, derived from the published instant and the frozen clock.
      const progress = await screen.findByRole("region", { name: "Analysis progress" });
      const estimate = await within(progress).findByRole("group", { name: ESTIMATE_LABEL });
      expect(estimate.textContent).toBe("Est. 1:30 left");
      expect(within(progress).getAllByRole("group", { name: ESTIMATE_LABEL })).toHaveLength(1);

      // Assert: the number is not a proportion, and the server's own stage is still announced in
      // words beside it.
      expect(progress.textContent ?? "").not.toMatch(/\d+\s*%/u);
      expect(progress.textContent ?? "").not.toMatch(/percent|eta/iu);
      expect(progress.querySelector("progress")).toBeNull();
      expect(
        within(progress).getAllByRole("status").map((node) => node.textContent),
      ).toContain("The advert is waiting for the model.");

      // Assert: the countdown's own live region stays empty, so the redraw announces no second.
      const notices = within(progress)
        .getAllByRole("status")
        .map((node) => node.textContent ?? "")
        .filter((text) => text.includes("Est."));
      expect(notices).toHaveLength(0);

      // Assert: a further settle of the same poll and clock changes no text at all.
      await flush();
      expect(within(progress).getByRole("group", { name: ESTIMATE_LABEL }).textContent).toBe(
        "Est. 1:30 left",
      );
    });

    it("test_keeps_the_stage_display_when_a_legacy_document_published_no_estimate", async () => {
      // Arrange: a document from a deployment that published no member at all, which is what a
      // legacy operation answers with.
      frozenClock(ESTIMATE_START);
      const legacy = jsonResponse(200, successBody(jobOperation({ revision: 2 })));
      const held = new Promise<Response>(() => {
        // Never answered, so the running stage under test stays on screen.
      });
      const page = mount({
        goal: noGoal,
        extra: (record) => operationStubs(record, { statuses: [legacy, held] }),
      });
      await pageHeading();
      await roleEditor();
      await saveAdvert(page);

      // Act
      fireEvent.click(screen.getByRole("button", { name: "Analyse this advert" }));

      // Assert: the stage display this page already had is unchanged, with no invented estimate.
      const progress = await screen.findByRole("region", { name: "Analysis progress" });
      await waitFor(() => {
        expect(within(progress).getByRole("status").textContent).toBe(
          "The advert is waiting for the model.",
        );
      });
      expect(estimateOf(progress)).toBeNull();
      expect(progress.textContent ?? "").not.toContain("Est.");
      expect(within(progress).getAllByRole("status")).toHaveLength(1);
    });

    it("test_shows_no_estimate_for_an_operation_pinned_to_another_advert", async () => {
      // Arrange: the journey's latest job operation belongs to another saved advert, and it published
      // an instant of its own.
      frozenClock(ESTIMATE_START);
      const page = mount({
        extra: (record) => [
          {
            path: LATEST_OPERATION_PATH,
            respond: (request) => {
              record(request);
              return jsonResponse(
                200,
                successBody(
                  jobOperation({
                    revision: 2,
                    sourceId: OTHER_SNAPSHOT_REF,
                    estimatedFinishAt: instantAfter(90_000),
                  }),
                ),
              );
            },
          },
        ],
      });
      await pageHeading();
      await goalRegion();
      await waitForRequest(page, LATEST_OPERATION_PATH);
      await flush();

      // Assert: another advert's operation supplies neither progress nor an estimate, and the page
      // never follows it.
      expect(screen.queryByRole("region", { name: "Analysis progress" })).toBeNull();
      expect(screen.queryByRole("group", { name: ESTIMATE_LABEL })).toBeNull();
      expect(document.body.textContent ?? "").not.toContain("Est.");
      expect(
        page.requests.filter((request) => request.url === OPERATION_STATUS_PATH),
      ).toHaveLength(0);
    });

    it("test_stops_the_estimate_when_the_attempt_decides", async () => {
      // Arrange: a running operation counting down, which the next status read decides with one
      // retryable outcome.
      frozenClock(ESTIMATE_START);
      const running = jsonResponse(
        200,
        successBody(jobOperation({ revision: 2, estimatedFinishAt: instantAfter(60_000) })),
      );
      const failed = jsonResponse(
        200,
        successBody(
          jobOperation({
            state: "failed",
            revision: 3,
            step: "failed",
            retryable: true,
            errorCode: "PROVIDER_UNAVAILABLE",
            estimatedFinishAt: instantAfter(60_000),
          }),
        ),
      );
      let release: (response: Response) => void = () => {
        throw new Error("the second status read was not held yet");
      };
      const held = new Promise<Response>((resolve) => {
        release = resolve;
      });
      const page = mount({
        goal: noGoal,
        extra: (record) => operationStubs(record, { statuses: [running, held] }),
      });
      await pageHeading();
      await roleEditor();
      await saveAdvert(page);

      // Act
      fireEvent.click(screen.getByRole("button", { name: "Analyse this advert" }));
      expect(
        (await screen.findByRole("group", { name: ESTIMATE_LABEL })).textContent,
      ).toBe("Est. 1:00 left");

      // Act: the server decides the attempt, still publishing the instant it published before.
      await act(async () => {
        release(failed);
      });

      // Assert: the decision ends the countdown, though the summary keeps publishing the instant.
      await waitFor(() => {
        expect(screen.queryByRole("group", { name: ESTIMATE_LABEL })).toBeNull();
      });
      const decided = screen.getByRole("region", { name: "Analysis progress" });
      expect(decided.textContent ?? "").not.toContain("Est.");
      expect(within(decided).getByRole("status").textContent).toBe("The advert failed.");
      // Assert: the explicit retry is still the only action, and nothing retried by itself.
      expect(within(decided).getByRole("button", { name: "Try again" })).toBeDefined();
      expect(
        page.requests.filter((request) => request.url === OPERATION_RETRY_PATH),
      ).toHaveLength(0);
    });
  });
});
