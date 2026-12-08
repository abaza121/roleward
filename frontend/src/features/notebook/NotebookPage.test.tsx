import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { RenderResult } from "@testing-library/react";
import type { JSX } from "react";
import { RouterProvider, createMemoryRouter, useLocation } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "../../app/providers";
import { SessionProvider } from "../../features/auth/SessionProvider";
import { NARROW_NOTEBOOK_QUERY, NotebookPage } from "./NotebookPage";
import { readAssessmentTarget } from "../assessment/assessmentTarget";
import type {
  ActivityLesson,
  AssistanceLevel,
  ExposureReceipt,
  LessonCitation,
  LessonMaterialisation,
  LessonPackStatus,
  PassageExcerpt,
  SessionDraft,
  SessionStart,
  StudySession,
  TutorOperation,
  TutorRubric,
  TutorTurn,
  TutorTurnAccepted,
} from "../../api/sessions";
import type {
  LessonSourcePack,
  NotebookDocument,
  PackPreparation,
  SourceSnapshot,
} from "../../api/notebook";
import type { PlanActivitiesDocument, PlanActivityEntry } from "../../api/plans";
import type { NextAction, NextActionReport } from "../../api/progress";
import type { components } from "../../api/generated";
import {
  failureBody,
  jsonResponse,
  sessionResponse,
  SESSION_VIEW,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import type { ApiStub, StubbedRequest } from "../../test/apiStubs";
import type { TestRouter } from "../../test/renderRoute";

/**
 * Component tests for the notebook and tutor page.
 *
 * Every value here is synthetic: identifiers are invented, the source is an invented documentation
 * page on the reserved `.test` domain, the hashes are repeated digits and the passages describe a
 * fixture rather than a person. The fixtures are shaped as the generated documents the routes
 * publish, so a test fails on the page's behaviour rather than on a hand-built shape that drifted
 * from the contract.
 *
 * The claims these tests make are the card's acceptance criteria: the bootstrap issues its four
 * requests in the contract's order and reuses the server's replay on a reload, the activity's title,
 * its published task, the answer action and the whole rubric lead the read view before the lesson or
 * its exercise, the restored last turn and interrupted draft come back labelled, a provisional
 * delta is replaced by the committed turn, a dropped stream is answered by the status route, a
 * typed error keeps the learner's message, the hint and direct-solution controls request assistance
 * and record the matching exposure, a citation opens its own stored passage, a refused passage
 * shows the citation's own state and span instead of another passage, a limited pack is announced
 * and accepted explicitly, a blocked pack stops the bootstrap, a null recommendation is announced,
 * and a missing session reads nothing.
 *
 * The hierarchy cases own the reading order the learning revamp settled: one activity-titled `h1`
 * under its eyebrow and task line, the answer action and the criteria above the reading, every pin
 * and identifier in the one `Lesson details` disclosure, the rubric still visible when the lesson
 * collapses, and the composer docked with the scroll margin a phone keyboard needs. The old
 * assertions about the page-name heading and the lesson card's rubric moved with that copy; no
 * behavioural assertion was removed.
 *
 * The activity-choice tests add the three states the plan's activities read makes possible: a
 * recommendation that is a reading activity falls through to the first scheduled activity carrying
 * a rubric and is still named as the runtime's recommendation, a plan whose activities all lack a
 * rubric is announced before any pack, lesson or session is requested, and opening another
 * assessable activity re-runs the chain for that activity's own pack, objective and rubric. No
 * test asserts a rubric the read did not publish.
 */

/** Journey the page is opened for. */
const JOURNEY_ID = "journey:0190f3a0-0000-7000-8000-abcdefabcdef";

/** Activity the recommendation names. */
const ACTIVITY_ID = "activity:0190f3a0-1000-7000-8000-abcdefabcdef";

/** Reading activity the runtime recommends in the plans that schedule one. */
const READING_ID = "activity:0190f3a0-1100-7000-8000-abcdefabcdef";

/** Project activity the activity list offers once the exercise is being taught. */
const PROJECT_ID = "activity:0190f3a0-1200-7000-8000-abcdefabcdef";

/** Activity reference no read in these fixtures publishes, for a link that names a missing activity. */
const ABSENT_ID = "activity:0190f3a0-4200-7000-8000-abcdefabcdef";

/** Objective the project activity serves, distinct from the exercise's. */
const PROJECT_OBJECTIVE_ID = "objective:0190f3a0-2100-7000-8000-abcdefabcdef";

/** Rubric identifier the plan froze for the project activity. */
const PROJECT_RUBRIC_ID = "rubric:synthetic-project";

/** Rubric version the plan froze for the project activity. */
const PROJECT_RUBRIC_VERSION = "rubric:v2";

/** Title the plan gives the reading activity. */
const READING_TITLE = "Synthetic reading activity";

/** Title the plan gives the exercise the default fixtures schedule. */
const EXERCISE_TITLE = "Synthetic recording activity";

/** Title the plan gives the project activity. */
const PROJECT_TITLE = "Synthetic project activity";

/** Objective the lesson and pack serve. */
const OBJECTIVE_ID = "objective:0190f3a0-2000-7000-8000-abcdefabcdef";

/** Approved plan the recommendation is pinned to. */
const PLAN_ID = "plan:0190f3a0-3000-7000-8000-abcdefabcdef";

/** Snapshot the lesson and turn cite. */
const SOURCE_ID = "source:0190f3a0-4000-7000-8000-abcdefabcdef";

/** Pack the lesson was materialised from. */
const PACK_ID = "pack:0190f3a0-5000-7000-8000-abcdefabcdef";

/** Session the conversation belongs to. */
const SESSION_ID = "session:0190f3a0-6000-7000-8000-abcdefabcdef";

/** Operation the tutor turn is read from. */
const RUN_ID = "run:0190f3a0-7000-7000-8000-abcdefabcdef";

/** Passage the citation quotes. */
const SPAN_ID = "span:0190f3a0-8000-7000-8000-000000000001";

/** Lesson version the session pins. */
const LESSON_VERSION = 4;

/** Pack version the lesson and session pin. */
const PACK_VERSION = 3;

/** The last committed turn's index, restored by the session start in the reload test. */
const RESTORED_TURN_INDEX = 6;

/** Title of the synthetic documentation source. */
const SOURCE_TITLE = "Synthetic documentation page";

/** Publisher of the synthetic source. */
const PUBLISHER = "Synthetic Publisher";

/** Locator of the passage the citation quotes. */
const PASSAGE_LOCATOR = "Section 3, Recording the outcome";

/** The stored excerpt the passage read publishes. */
const PASSAGE_TEXT =
  "The stored excerpt records a synthetic outcome and the evidence that supports it, and it is quoted nowhere else on this page.";

/** The provisional text a delta frame carries; it must never become the answer. */
const DELTA_TEXT = "Provisional characters that are never the committed answer.";

/** The committed answer the terminal frame's own turn carries. */
const COMMITTED_TEXT = "The committed synthetic answer, with the citation the server validated.";

/** The answer the status route carries when the stream drops. */
const POLLED_TEXT = "The committed answer read from the operation status instead of the stream.";

/** A learner's message the tests send. */
const LEARNER_MESSAGE = "How does the synthetic outcome record its evidence?";

/** The retained draft an interrupted operation publishes. */
const INTERRUPTED_DRAFT = "The synthetic draft the server retained when the stream was cut short.";

/** The reason a blocked pack publishes. */
const BLOCKED_REASON =
  "The runtime found no permitted evidence for the mandatory facet of this objective.";

/** The reason a limited pack publishes beside its unresolved facets. */
const LIMITED_REASON =
  "The runtime reached only partial coverage for one mandatory facet of this objective.";

/** Base path of the journey's routes. */
const JOURNEY_BASE = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}`;

/** Path of the progress read. */
const PROGRESS_PATH = `${JOURNEY_BASE}/progress`;

/** Path of the plan's activities read, pinned to the report's own plan version. */
const ACTIVITIES_PATH = `${JOURNEY_BASE}/plans/2/activities`;

/** Path of the pack preparation. */
const PREPARE_PATH = `${JOURNEY_BASE}/activities/${encodeURIComponent(ACTIVITY_ID)}/prepare`;

/** Path of the project activity's pack preparation. */
const PROJECT_PREPARE_PATH = `${JOURNEY_BASE}/activities/${encodeURIComponent(PROJECT_ID)}/prepare`;

/** Path of the lesson materialisation. */
const LESSONS_PATH = `${JOURNEY_BASE}/activities/${encodeURIComponent(ACTIVITY_ID)}/lessons`;

/** Path of the project activity's lesson materialisation. */
const PROJECT_LESSONS_PATH = `${JOURNEY_BASE}/activities/${encodeURIComponent(PROJECT_ID)}/lessons`;

/** Path of the session start or resume route. */
const SESSIONS_PATH = `${JOURNEY_BASE}/sessions`;

/** Path of the shared notebook read. */
const NOTEBOOK_PATH = `${JOURNEY_BASE}/notebook`;

/** Path of the journey's private-note listing, which the notes panel reads on mount. */
const NOTES_PATH = `${JOURNEY_BASE}/notes`;

/** Path of the scoped passage read for the synthetic citation. */
const PASSAGE_PATH = `${JOURNEY_BASE}/passages/${encodeURIComponent(SPAN_ID)}`;

/** Path of the session's turn collection. */
const TURNS_PATH = `/api/v1/sessions/${encodeURIComponent(SESSION_ID)}/turns`;

/** Path of the session's exposure collection. */
const EXPOSURES_PATH = `/api/v1/sessions/${encodeURIComponent(SESSION_ID)}/exposures`;

/** Path of the accepted turn's operation status read. */
const OPERATION_PATH = `/api/v1/operations/${encodeURIComponent(RUN_ID)}`;

/** Path of the accepted turn's event stream. */
const EVENTS_PATH = `${OPERATION_PATH}/events`;

/** The bootstrap requests whose order the first test proves. */
const BOOTSTRAP_LABELS = ["progress", "prepare", "lessons", "sessions"] as const;

/** One request a stub matched, with the label the sequence records. */
type Label =
  | "activities"
  | (typeof BOOTSTRAP_LABELS)[number]
  | "notebook"
  | "passage"
  | "turn"
  | "events"
  | "operation"
  | "exposure";

/** Every request the page sent, so a test can prove what it asked for and in which order. */
type Recorder = {
  /** Bootstrap and follow-up labels in the order the requests were issued. */
  readonly sequence: Label[];
  /** Next-action reads. */
  readonly progress: StubbedRequest[];
  /** Plan activities reads. */
  readonly activityReads: StubbedRequest[];
  /** Pack preparations. */
  readonly preparations: StubbedRequest[];
  /** Lesson materialisations. */
  readonly lessons: StubbedRequest[];
  /** Session starts and resumes. */
  readonly sessions: StubbedRequest[];
  /** Shared notebook reads. */
  readonly notebookReads: StubbedRequest[];
  /** Private-note listing reads, one per mount of the rail's notes panel. */
  readonly noteReads: StubbedRequest[];
  /** Scoped passage reads. */
  readonly passages: StubbedRequest[];
  /** Accepted tutor turns. */
  readonly turns: StubbedRequest[];
  /** Event streams. */
  readonly streams: StubbedRequest[];
  /** Operation status reads. */
  readonly operations: StubbedRequest[];
  /** Recorded exposures. */
  readonly exposures: StubbedRequest[];
};

/** Answers a test replaces, one per stubbed route; the happy path is used when omitted. */
type Answers = {
  /** Response for the progress read. */
  readonly progress?: ApiStub["respond"];
  /** Response for the plan's activities read. */
  readonly activities?: ApiStub["respond"];
  /** Response for the pack preparation. */
  readonly prepare?: ApiStub["respond"];
  /** Response for the project activity's pack preparation. */
  readonly prepareProject?: ApiStub["respond"];
  /** Response for the lesson materialisation. */
  readonly lessons?: ApiStub["respond"];
  /** Response for the project activity's lesson materialisation. */
  readonly lessonsProject?: ApiStub["respond"];
  /** Response for the session start. */
  readonly sessions?: ApiStub["respond"];
  /** Response for the shared notebook read. */
  readonly notebook?: ApiStub["respond"];
  /** Response for the scoped passage read. */
  readonly passage?: ApiStub["respond"];
  /** Response for the accepted turn. */
  readonly turn?: ApiStub["respond"];
  /** Response for the event stream. */
  readonly events?: ApiStub["respond"];
  /** Response for the operation status read. */
  readonly operation?: ApiStub["respond"];
  /** Response for the exposure write. */
  readonly exposure?: ApiStub["respond"];
  /** Response for the session read the shell performs on mount. */
  readonly auth?: ApiStub["respond"];
};

/**
 * Builds one synthetic snapshot with every member the page reads.
 * @param overrides Members to replace in the default snapshot.
 * @returns The snapshot document.
 */
function snapshot(overrides: Partial<SourceSnapshot> = {}): SourceSnapshot {
  return {
    schema_version: 1,
    id: SOURCE_ID,
    version: 2,
    kind: "documentation",
    title: SOURCE_TITLE,
    publisher: PUBLISHER,
    locator: "https://example.test/docs/synthetic",
    access_state: "available",
    reuse_policy: "metadata_only",
    extraction_status: "extracted",
    content_hash: "a".repeat(64),
    fetched_at: "2026-12-01T09:00:00Z",
    applicability: "synthetic-web-front-end",
    visibility: "journey_private",
    ...overrides,
  };
}

/**
 * Builds one validated citation.
 * @param overrides Members to replace in the default citation.
 * @returns The citation document.
 */
function citation(overrides: Partial<LessonCitation> = {}): LessonCitation {
  return {
    schema_version: 1,
    pack_id: PACK_ID,
    pack_version: PACK_VERSION,
    snapshot_id: SOURCE_ID,
    span_id: SPAN_ID,
    claim_start: 0,
    claim_end: 24,
    display_locator: "Section 3",
    validation: "validated",
    support: "supported",
    ...overrides,
  };
}

/**
 * Builds one frozen lesson.
 * @param overrides Members to replace in the default lesson.
 * @returns The lesson document.
 */
function lesson(overrides: Partial<ActivityLesson> = {}): ActivityLesson {
  return {
    schema_version: 1,
    activity_id: ACTIVITY_ID,
    body:
      "## Recording the outcome\n\nThe synthetic lesson body explains how a record is kept.\n\n" +
      "<script>window.syntheticInjected = true;</script>\n\nIt cites one stored passage.",
    exercise:
      "Write one paragraph that records a synthetic outcome and names the evidence it rests on.",
    citations: [citation()],
    objective_id: OBJECTIVE_ID,
    objective_version: 2,
    pack: { schema_version: 1, pack_id: PACK_ID, version: PACK_VERSION },
    rubric_version: "rubric:v1",
    version: LESSON_VERSION,
    ...overrides,
  };
}

/** The rubric the session started on, with both criteria the page must show. */
const RUBRIC: TutorRubric = {
  schema_version: 1,
  id: "rubric:synthetic-recording",
  version: "rubric:v1",
  activity_id: ACTIVITY_ID,
  criteria: [
    {
      schema_version: 1,
      id: "rubric:criterion-evidence",
      statement: "The paragraph records the outcome and the evidence it rests on.",
      observable_evidence: "The paragraph names the outcome and the passage that supports it.",
      required: true,
      critical: false,
    },
    {
      schema_version: 1,
      id: "rubric:criterion-limit",
      statement: "The paragraph states one limit of the recorded approach.",
      observable_evidence: "The paragraph names a limit that the evidence itself establishes.",
      required: false,
      critical: false,
    },
  ],
};

/** The activity the recommendation names, with the members the session start publishes. */
const ACTIVITY: components["schemas"]["Activity"] = {
  schema_version: 1,
  id: ACTIVITY_ID,
  title: EXERCISE_TITLE,
  activity_type: "exercise",
  deliverable: "One paragraph.",
  depends_on: [],
  minutes: 45,
  objective_ids: [OBJECTIVE_ID],
  rationale: "It is the next schedulable activity for this objective.",
  resource_ids: [],
};

/** The project activity the session start publishes once the picker opened it. */
const PROJECT_ACTIVITY: components["schemas"]["Activity"] = {
  schema_version: 1,
  id: PROJECT_ID,
  title: PROJECT_TITLE,
  activity_type: "project",
  deliverable: "One synthetic project brief.",
  depends_on: [ACTIVITY_ID],
  minutes: 90,
  objective_ids: [PROJECT_OBJECTIVE_ID],
  rationale: "It applies the recording exercise to a wider scope.",
  resource_ids: [],
};

/** The rubric the plan froze for the project activity, with one observable criterion. */
const PROJECT_RUBRIC: TutorRubric = {
  schema_version: 1,
  id: PROJECT_RUBRIC_ID,
  version: PROJECT_RUBRIC_VERSION,
  activity_id: PROJECT_ID,
  criteria: [
    {
      schema_version: 1,
      id: "rubric:criterion-scope",
      statement: "The project states the scope it covers and the evidence it rests on.",
      observable_evidence: "The project names its scope and the passage that supports it.",
      required: true,
      critical: false,
    },
  ],
};

/** The recommendation the progress route publishes. */
function nextActionReport(nextAction: NextAction | null = null): NextActionReport {
  return {
    schema_version: 1,
    plan_id: PLAN_ID,
    plan_version: 2,
    watermark: 11,
    next_action:
      nextAction === null
        ? {
            schema_version: 1,
            activity_id: ACTIVITY_ID,
            title: EXERCISE_TITLE,
            minutes: 45,
            reason: "It is the next schedulable activity for this objective.",
            objective_ids: [OBJECTIVE_ID],
            evidence_ids: [],
          }
        : nextAction,
  };
}

/** A report whose `next_action` is explicitly absent. */
const EMPTY_REPORT: NextActionReport = {
  schema_version: 1,
  plan_id: PLAN_ID,
  plan_version: 2,
  watermark: 11,
  next_action: null,
};

/**
 * Builds one scheduled activity as the plan's activities read publishes it.
 * @param overrides Members to replace in the default activity.
 * @returns The activity entry, assessable by default.
 */
function planActivity(overrides: Partial<PlanActivityEntry> = {}): PlanActivityEntry {
  return {
    schema_version: 1,
    activity_id: ACTIVITY_ID,
    week: 1,
    title: EXERCISE_TITLE,
    activity_type: "exercise",
    objective_ids: [OBJECTIVE_ID],
    minutes: 45,
    deliverable: "One paragraph.",
    depends_on: [],
    rationale: "It is the next schedulable activity for this objective.",
    rubric_id: RUBRIC.id,
    rubric_version: RUBRIC.version,
    ...overrides,
  };
}

/**
 * Builds the activities document the plan read publishes.
 * @param activities Entries to publish instead of the default assessable exercise.
 * @returns The plan identity, its exact version and the entries in plan order.
 */
function planActivities(
  activities: readonly PlanActivityEntry[] = [planActivity()],
): PlanActivitiesDocument {
  return {
    schema_version: 1,
    plan_id: PLAN_ID,
    plan_version: 2,
    activities: [...activities],
  };
}

/**
 * Builds the reading activity the plan froze no rubric for.
 * @param overrides Members to replace in the reading entry.
 * @returns The reading entry, with a null rubric reference.
 */
function readingActivity(overrides: Partial<PlanActivityEntry> = {}): PlanActivityEntry {
  return planActivity({
    activity_id: READING_ID,
    title: READING_TITLE,
    activity_type: "reading",
    minutes: 20,
    deliverable: "Nothing is handed in for it.",
    rationale: "It prepares the exercise that follows it.",
    rubric_id: null,
    rubric_version: null,
    ...overrides,
  });
}

/**
 * Builds the project activity, the plan's second assessable one.
 * @returns The project entry with the rubric the read froze for it.
 */
function projectActivity(): PlanActivityEntry {
  return planActivity({
    activity_id: PROJECT_ID,
    title: PROJECT_TITLE,
    activity_type: "project",
    objective_ids: [PROJECT_OBJECTIVE_ID],
    minutes: 90,
    deliverable: "One synthetic project brief.",
    rationale: "It applies the recording exercise to a wider scope.",
    rubric_id: PROJECT_RUBRIC_ID,
    rubric_version: PROJECT_RUBRIC_VERSION,
    week: 2,
  });
}

/** The plan the two blocked scenarios use: a reading first, then an exercise and a project. */
const READING_FIRST_PLAN: readonly PlanActivityEntry[] = [
  readingActivity(),
  planActivity(),
  projectActivity(),
];

/** The recommendation that names the reading activity the lesson route would refuse. */
const READING_ACTION: NextAction = {
  schema_version: 1,
  activity_id: READING_ID,
  title: READING_TITLE,
  minutes: 20,
  reason: "It is the next activity in the plan's own order.",
  objective_ids: [OBJECTIVE_ID],
  evidence_ids: [],
};

/**
 * The progress report that recommends the reading activity, pinned as the route publishes it.
 * @returns The report whose `next_action` names the reading entry.
 */
function readingReport(): NextActionReport {
  return nextActionReport(READING_ACTION);
}

/**
 * Builds the project activity's own lesson, materialised for its objective.
 * @returns The lesson document with the project's activity, objective and rubric version.
 */
function projectLesson(): ActivityLesson {
  return lesson({
    activity_id: PROJECT_ID,
    objective_id: PROJECT_OBJECTIVE_ID,
    rubric_version: PROJECT_RUBRIC_VERSION,
    exercise: "Write the synthetic project brief that states its scope and its evidence.",
    body: "## Scoping the project\n\nThe synthetic project lesson explains how a scope is recorded.",
  });
}

/**
 * Builds the project activity's pack preparation, published for its own activity and objective.
 * @returns The preparation document for the project route.
 */
function projectPreparation(): PackPreparation {
  return preparation("ready", { activityId: PROJECT_ID, objectiveId: PROJECT_OBJECTIVE_ID });
}

/**
 * Builds the project activity's lesson materialisation.
 * @returns The materialisation whose lesson and rubric are the project's own.
 */
function projectMaterialisation(): LessonMaterialisation {
  return materialisation({ lesson: projectLesson(), rubricId: PROJECT_RUBRIC_ID });
}

/**
 * Builds the project activity's session start, as the shared session route answers it.
 * @returns The start document judged against the rubric the read froze for the project.
 */
function projectSessionStart(): SessionStart {
  return sessionStart({
    activity: PROJECT_ACTIVITY,
    lesson: projectLesson(),
    rubric: PROJECT_RUBRIC,
  });
}

/**
 * Reads the activity identifier a session start body names.
 *
 * The start route is one path for every activity, so the stub answers by the activity the body
 * states rather than by the path it was sent to.
 * @param body Parsed request body, still untrusted.
 * @returns The identifier the body states, or null when it carries none.
 */
function requestedActivityId(body: unknown): unknown {
  if (typeof body !== "object" || body === null || !("activity_id" in body)) {
    return null;
  }
  return body.activity_id;
}

/**
 * Builds one immutable pack.
 * @param status Status the runtime reported.
 * @param options Activity and objective the pack was prepared for, when not the default ones.
 * @returns The pack document.
 */
function sourcePack(
  status: LessonPackStatus = "ready",
  options: { readonly activityId?: string; readonly objectiveId?: string } = {},
): LessonSourcePack {
  return {
    schema_version: 1,
    id: PACK_ID,
    version: PACK_VERSION,
    activity_id: options.activityId ?? ACTIVITY_ID,
    objective_id: options.objectiveId ?? OBJECTIVE_ID,
    objective_version: 2,
    selected_snapshot_ids: [SOURCE_ID],
    coverage: {
      schema_version: 1,
      facets: [
        {
          schema_version: 1,
          facet: "records the outcome",
          status: "covered",
          passage_ids: ["passage:synthetic-01"],
        },
      ],
      unresolved_questions: [],
      version_conflicts: [],
    },
    policy_version: "synthetic-policy-v1",
    reasons:
      status === "blocked" ? [BLOCKED_REASON] : status === "limited" ? [LIMITED_REASON] : [],
    research_run_ids: [],
    status,
    unresolved_facets: status === "limited" ? ["states one limit"] : [],
    user_exclusions: [],
    explanation: null,
  };
}

/**
 * Builds one pack preparation the route publishes.
 * @param status Status of the pack it prepared.
 * @param options Activity and objective the preparation was for, when not the default ones.
 * @returns The preparation document.
 */
function preparation(
  status: LessonPackStatus = "ready",
  options: { readonly activityId?: string; readonly objectiveId?: string } = {},
): PackPreparation {
  return {
    schema_version: 1,
    activity_id: options.activityId ?? ACTIVITY_ID,
    library_source_count: 1,
    pack: sourcePack(status, options),
    research_run: null,
    researched: false,
    reused: true,
    search_mode: "fixture",
    sources: [
      {
        schema_version: 1,
        card: "selected",
        coverage_passage_ids: ["passage:synthetic-01"],
        evaluation: {
          schema_version: 1,
          snapshot_id: SOURCE_ID,
          authority: "primary",
          relevance: "It documents the synthetic front end the objective teaches.",
          licence_review_evidence: "The synthetic fixture records a permission for reuse.",
          reasons: ["It is the source the synthetic fixture records."],
          applicable_technology_ids: ["technology:synthetic-web-front-end"],
          decision: "accepted",
        },
        excerpt_available: true,
        snapshot: snapshot(),
        stored: true,
      },
    ],
  };
}

/**
 * Builds one lesson materialisation the route publishes.
 * @param options Pack status, limited objectives and the acceptance flag.
 * @returns The materialisation document.
 */
function materialisation(
  options: {
    readonly packStatus?: LessonPackStatus;
    readonly limited?: readonly string[];
    readonly acceptedLimited?: boolean;
    readonly lesson?: ActivityLesson;
    readonly rubricId?: string;
  } = {},
): LessonMaterialisation {
  return {
    schema_version: 1,
    accepted_limited_pack: options.acceptedLimited ?? false,
    lesson: options.lesson ?? lesson(),
    limited_objective_ids: [...(options.limited ?? [])],
    model_version: null,
    pack_status: options.packStatus ?? "ready",
    prompt_version: null,
    replayed: true,
    rubric_id: options.rubricId ?? RUBRIC.id,
    usage: { schema_version: 1, unknown: true, cost: null, input_tokens: null, output_tokens: null },
  };
}

/**
 * Builds one committed tutor turn.
 * @param text The answer text the server committed.
 * @param options Index, assistance and citations the turn carries.
 * @returns The committed turn document.
 */
function tutorTurn(
  text: string,
  options: {
    readonly index?: number;
    readonly assistance?: AssistanceLevel;
    readonly citations?: readonly LessonCitation[];
  } = {},
): TutorTurn {
  return {
    schema_version: 1,
    session_id: SESSION_ID,
    index: options.index ?? 2,
    role: "tutor",
    text,
    assistance: options.assistance ?? "unassisted",
    citations: [...(options.citations ?? [citation()])],
    manifest: {
      schema_version: 1,
      query: "synthetic retrieval query",
      retrieval_policy_version: "synthetic-policy-v1",
      passages: [],
      omissions: [],
    },
  };
}

/**
 * Builds one study session record.
 * @param options The restored draft and last-turn index.
 * @returns The session document.
 */
function studySession(
  options: {
    readonly draft?: SessionDraft | null;
    readonly lastTurnIndex?: number | null;
    readonly activityId?: string;
  } = {},
): StudySession {
  return {
    schema_version: 1,
    id: SESSION_ID,
    activity_id: options.activityId ?? ACTIVITY_ID,
    lesson_version: LESSON_VERSION,
    pack: { schema_version: 1, pack_id: PACK_ID, version: PACK_VERSION },
    status: "active",
    draft: options.draft ?? null,
    last_turn:
      options.lastTurnIndex === undefined || options.lastTurnIndex === null
        ? null
        : {
            schema_version: 1,
            event_id: "event:0190f3a0-9000-7000-8000-abcdefabcdef",
            index: options.lastTurnIndex,
          },
  };
}

/**
 * Builds one session start response.
 * @param options The restored last turn and draft, the resume flags and the rubric.
 * @returns The session start document.
 */
function sessionStart(
  options: {
    readonly lastTurn?: TutorTurn | null;
    readonly draft?: SessionDraft | null;
    readonly resumed?: boolean;
    readonly resumption?: SessionStart["resumption"];
    readonly activity?: components["schemas"]["Activity"];
    readonly lesson?: ActivityLesson;
    readonly rubric?: TutorRubric;
  } = {},
): SessionStart {
  const lastTurn = options.lastTurn ?? null;
  const activity = options.activity ?? ACTIVITY;
  const sessionLesson = options.lesson ?? lesson();
  const rubric = options.rubric ?? RUBRIC;
  return {
    schema_version: 1,
    activity,
    last_turn: lastTurn,
    latest_lesson_version: sessionLesson.version,
    lesson: sessionLesson,
    lesson_state: "current",
    resumed: options.resumed ?? false,
    resumption: options.resumption ?? "new",
    rubric,
    session: studySession({
      activityId: activity.id,
      draft: options.draft ?? null,
      lastTurnIndex: lastTurn === null ? null : lastTurn.index,
    }),
    version: 2,
  };
}

/** The accepted-turn handle the turn route returns. */
const ACCEPTED: TutorTurnAccepted = {
  schema_version: 1,
  run_id: RUN_ID,
  session_id: SESSION_ID,
  state: "running",
  events_path: EVENTS_PATH,
  status_path: OPERATION_PATH,
};

/** The stored passage the citation read publishes. */
const PASSAGE: PassageExcerpt = {
  schema_version: 1,
  span_id: SPAN_ID,
  snapshot_id: SOURCE_ID,
  source_version: 2,
  locator: PASSAGE_LOCATOR,
  text: PASSAGE_TEXT,
  content_hash: "c".repeat(64),
  created_at: "2026-12-03T10:00:00Z",
};

/**
 * Builds one exposure receipt.
 * @param kind The exposure kind the write recorded.
 * @returns The receipt document.
 */
function exposureReceipt(kind: ExposureReceipt["kind"]): ExposureReceipt {
  return {
    schema_version: 1,
    event_id: "event:0190f3a0-9100-7000-8000-abcdefabcdef",
    session_id: SESSION_ID,
    activity_id: ACTIVITY_ID,
    lesson_version: LESSON_VERSION,
    objective_id: OBJECTIVE_ID,
    objective_version: 2,
    kind,
    assistance: kind === "solution_viewed" ? "direct_solution" : "hints",
    next_attempt_assistance: kind === "solution_viewed" ? "direct_solution" : "hints",
    observed_at: "2026-12-03T10:01:00Z",
    replayed: false,
    resource_ids: [],
    source_ids: [],
  };
}

/**
 * Builds one operation document.
 * @param state The closed state the operation reports.
 * @param options The turn, draft or typed code that branch publishes.
 * @returns The operation document.
 */
function operation(
  state: TutorOperation["state"],
  options: {
    readonly turn?: TutorTurn | null;
    readonly draft?: SessionDraft | null;
    readonly errorCode?: TutorOperation["error_code"];
  } = {},
): TutorOperation {
  return {
    schema_version: 1,
    run_id: RUN_ID,
    session_id: SESSION_ID,
    state,
    replayed: false,
    turn: options.turn ?? null,
    draft: options.draft ?? null,
    error_code: options.errorCode ?? null,
  };
}

/** The notebook read the panel and the page share. */
function notebookDocument(): NotebookDocument {
  return {
    schema_version: 1,
    version: 3,
    notebook: {
      schema_version: 1,
      journey_id: JOURNEY_ID,
      plan_id: PLAN_ID,
      plan_version: 2,
      selected_snapshot_ids: [SOURCE_ID],
      excluded_snapshot_ids: [],
      active_packs: [],
      note_ids: [],
    },
    sources: [
      { schema_version: 1, available: true, selected: true, excluded: false, snapshot: snapshot() },
    ],
  };
}

/**
 * Wraps one payload in the success envelope the routes answer with.
 * @param result Payload the route publishes.
 * @returns A 200 response carrying that payload.
 */
function ok(result: unknown): Response {
  return jsonResponse(200, successBody(result));
}

/** A controllable SSE response, so a test can drive provisional frames one at a time. */
type StreamHandle = {
  /** Response the stream route answers with. */
  readonly response: Response;
  /** Appends one frame and flushes it to the reader. */
  push(frame: unknown): void;
  /** Ends the stream without a terminal frame. */
  close(): void;
};

/**
 * Builds a controllable `text/event-stream` response.
 *
 * The frames are written with CRLF line endings and an `event:` line beside the `data:` line, so a
 * test exercises the reader's line-ending normalisation and proves the frame's own `event` member
 * decides what is rendered.
 * @returns The stream and its two controls.
 */
function streamHandle(): StreamHandle {
  let controller: ReadableStreamDefaultController<Uint8Array> | null = null;
  const stream = new ReadableStream<Uint8Array>({
    start(streamController) {
      controller = streamController;
    },
  });
  return {
    response: new Response(stream, {
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
    }),
    push: (frame): void => {
      if (controller === null) {
        throw new Error("the stream was never opened");
      }
      const document = frame as { event?: string };
      controller.enqueue(
        new TextEncoder().encode(
          `event: ${String(document.event)}\r\ndata: ${JSON.stringify(frame)}\n\n`,
        ),
      );
    },
    close: (): void => {
      controller?.close();
      controller = null;
    },
  };
}

/**
 * Builds a whole SSE response from a fixed frame list.
 * @param frames The frames the stream emits, in order.
 * @returns A response whose body closes after the last frame.
 */
function streamResponse(frames: readonly unknown[]): Response {
  const body = frames
    .map((frame) => {
      const document = frame as { event?: string };
      return `event: ${String(document.event)}\ndata: ${JSON.stringify(frame)}\n\n`;
    })
    .join("");
  return new Response(body, {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  });
}

/** One delta frame the stream may emit. */
function deltaFrame(text: string): unknown {
  return { schema_version: 1, event: "text_delta", ordinal: 1, text };
}

/** The terminal completed frame one turn publishes. */
function completedFrame(turn: TutorTurn): unknown {
  return { schema_version: 1, event: "completed", replayed: false, turn };
}

/** One typed terminal error frame. */
function errorFrame(code: string, message: string): unknown {
  return { schema_version: 1, event: "error", code, message };
}

/**
 * Installs one in-memory API as the page's fetch implementation.
 *
 * An unmatched request rejects like a dropped connection, so a page that asks for a route the test
 * did not describe shows its failure state instead of silently receiving an answer meant for
 * another route.
 * @param answers Responses to use instead of the happy-path ones.
 * @returns Every request the page sent, with the order the bootstrap issued them in.
 */
function serve(answers: Answers = {}): Recorder {
  const recorder: Recorder = {
    sequence: [],
    progress: [],
    activityReads: [],
    preparations: [],
    lessons: [],
    sessions: [],
    notebookReads: [],
    noteReads: [],
    passages: [],
    turns: [],
    streams: [],
    operations: [],
    exposures: [],
  };
  const stubs: ApiStub[] = [
    {
      path: "/api/v1/auth/session",
      respond: answers.auth ?? (() => sessionResponse()),
    },
    {
      path: PROGRESS_PATH,
      respond: (request) => {
        recorder.sequence.push("progress");
        recorder.progress.push(request);
        return (answers.progress ?? (() => ok(nextActionReport())))(request);
      },
    },
    {
      path: ACTIVITIES_PATH,
      respond: (request) => {
        recorder.sequence.push("activities");
        recorder.activityReads.push(request);
        return (answers.activities ?? (() => ok(planActivities())))(request);
      },
    },
    {
      path: PREPARE_PATH,
      method: "POST",
      respond: (request) => {
        recorder.sequence.push("prepare");
        recorder.preparations.push(request);
        return (answers.prepare ?? (() => ok(preparation())))(request);
      },
    },
    {
      path: PROJECT_PREPARE_PATH,
      method: "POST",
      respond: (request) => {
        recorder.sequence.push("prepare");
        recorder.preparations.push(request);
        return (answers.prepareProject ?? (() => ok(projectPreparation())))(request);
      },
    },
    {
      path: LESSONS_PATH,
      method: "POST",
      respond: (request) => {
        recorder.sequence.push("lessons");
        recorder.lessons.push(request);
        return (answers.lessons ?? (() => jsonResponse(201, successBody(materialisation()))))(request);
      },
    },
    {
      path: PROJECT_LESSONS_PATH,
      method: "POST",
      respond: (request) => {
        recorder.sequence.push("lessons");
        recorder.lessons.push(request);
        return (answers.lessonsProject ??
          (() => jsonResponse(201, successBody(projectMaterialisation()))))(request);
      },
    },
    {
      path: SESSIONS_PATH,
      method: "POST",
      respond: (request) => {
        recorder.sequence.push("sessions");
        recorder.sessions.push(request);
        if (answers.sessions !== undefined) {
          return answers.sessions(request);
        }
        // The start route serves every activity, so the default answer follows the activity the
        // body names: the project's own lesson and rubric, or the exercise's.
        return requestedActivityId(request.body) === PROJECT_ID
          ? ok(projectSessionStart())
          : ok(sessionStart());
      },
    },
    {
      path: NOTEBOOK_PATH,
      respond: (request) => {
        recorder.sequence.push("notebook");
        recorder.notebookReads.push(request);
        return (answers.notebook ?? (() => ok(notebookDocument())))(request);
      },
    },
    {
      // The notes panel reads its listing when it mounts, as every rail region reads on mount. The
      // page's own contract is unchanged: this answer is an empty journey listing, which is the
      // honest state for these fixtures and is what a real server returns for a journey with none.
      path: NOTES_PATH,
      respond: (request) => {
        recorder.noteReads.push(request);
        return ok({
          schema_version: 1,
          document_version: 1,
          notes: [],
        });
      },
    },
    {
      path: PASSAGE_PATH,
      respond: (request) => {
        recorder.sequence.push("passage");
        recorder.passages.push(request);
        return (answers.passage ?? (() => ok(PASSAGE)))(request);
      },
    },
    {
      path: TURNS_PATH,
      method: "POST",
      respond: (request) => {
        recorder.sequence.push("turn");
        recorder.turns.push(request);
        return (answers.turn ?? (() => jsonResponse(202, successBody(ACCEPTED))))(request);
      },
    },
    {
      path: EVENTS_PATH,
      respond: (request) => {
        recorder.sequence.push("events");
        recorder.streams.push(request);
        return (
          answers.events ??
          (() => streamResponse([completedFrame(tutorTurn(COMMITTED_TEXT))]))
        )(request);
      },
    },
    {
      path: OPERATION_PATH,
      respond: (request) => {
        recorder.sequence.push("operation");
        recorder.operations.push(request);
        return (answers.operation ?? (() => ok(operation("running"))))(request);
      },
    },
    {
      path: EXPOSURES_PATH,
      method: "POST",
      respond: (request) => {
        recorder.sequence.push("exposure");
        recorder.exposures.push(request);
        return (answers.exposure ??
          (() => jsonResponse(201, successBody(exposureReceipt("hint_viewed")))))(request);
      },
    },
  ];
  vi.stubGlobal("fetch", stubFetch(stubs));
  return recorder;
}

/** Base path the notebook page is mounted at in the test's router. */
const NOTEBOOK_ROUTE = "/app/journey/notebook";

/** Path the assessment action must navigate to; the shell wires that route later. */
const ASSESSMENT_PATH = "/app/journey/assessment";

/** What the assessment action says it opens. */
const ASSESSMENT_LABEL = "Write an answer for this lesson";

/** Accessible name of the page header's rubric region. */
const RUBRIC_REGION = "The rubric your answer is judged against";

/**
 * Renders the router entry the notebook's assessment action created.
 *
 * It reads the entry exactly as the assessment page does — `useLocation().state`, validated by the
 * shared validator — so the test proves the state the other page receives rather than a shape the
 * test itself invented.
 * @returns The address it was mounted at and the validated target's members, or one refusal.
 */
function AssessmentArrival(): JSX.Element {
  const location = useLocation();
  const target = readAssessmentTarget(location.state);
  return (
    <section aria-labelledby="arrival-title">
      <h1 id="arrival-title">Assessment opened</h1>
      <p>{`Address: ${location.pathname}${location.search}`}</p>
      {target === null ? (
        <p>The router entry carried no valid assessment target.</p>
      ) : (
        <>
          <p>{`Journey: ${target.journeyId}`}</p>
          <p>{`Activity: ${target.activityId}`}</p>
          <p>{`Session: ${target.sessionId ?? "outside a session"}`}</p>
          <p>{`Lesson version: ${String(target.lessonVersion)}`}</p>
          <p>{`Pack: ${target.pack.packId} at version ${String(target.pack.version)}`}</p>
          <p>{`Rubric: ${target.rubric.id} at version ${target.rubric.version}`}</p>
          <ul>
            {target.rubric.criteria.map((criterion) => (
              <li key={criterion.id}>{`${criterion.id}: ${criterion.statement}`}</li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

/**
 * Mounts the page in a memory router, as the shell's route table does.
 *
 * A router is required because the page's assessment action is a link: its destination and the
 * state it carries are one router entry, so a test without a router could assert neither. The page
 * also reads its launch from the address, so a test may mount it with a query and read the address
 * a navigation produced from the returned router.
 * @param search Query string the address carries, including its leading `?`, or nothing.
 * @returns The render result and the router the page runs on.
 */
function renderPage(search = ""): RenderResult & { readonly router: TestRouter } {
  const router = createMemoryRouter(
    [
      { path: NOTEBOOK_ROUTE, element: <NotebookPage journeyId={JOURNEY_ID} /> },
      { path: ASSESSMENT_PATH, element: <AssessmentArrival /> },
    ],
    { initialEntries: [`${NOTEBOOK_ROUTE}${search}`] },
  );
  const rendered = render(
    <AppProviders>
      <SessionProvider>
        <RouterProvider router={router} />
      </SessionProvider>
    </AppProviders>,
  );
  return { ...rendered, router };
}

/**
 * Normalises whitespace so an assertion about a sentence is not about its wrapping.
 * @param text Text to normalise, possibly absent.
 * @returns The text with runs of whitespace collapsed and the ends trimmed.
 */
function normalised(text: string | null | undefined): string {
  return (text ?? "").replace(/\s+/g, " ").trim();
}

/**
 * Reads one labelled region as normalised text.
 * @param name Accessible name of the region.
 * @returns The region's text.
 */
function regionText(name: string): string {
  return normalised(screen.getByRole("region", { name }).textContent);
}

/**
 * Reads the page's one details disclosure — the `Lesson details` element — as normalised text.
 *
 * The pins are deliberately behind a native disclosure rather than in the reading, so a test that
 * asserts them reads the element the learner opens instead of the page's visible text.
 * @returns The disclosure's text, or the empty string when the page renders none.
 */
function detailsText(): string {
  const disclosure = screen.getByText("Lesson details").closest("details");
  return normalised(disclosure?.textContent);
}

/**
 * Reports whether one element comes before another in document order.
 * @param first The element expected first.
 * @param second The element expected after it.
 * @returns True when `first` precedes `second` in the document.
 */
function precedes(first: Element, second: Element): boolean {
  return (first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
}

/**
 * Waits for the bootstrap to render the lesson and the conversation.
 * @returns A promise that resolves when the page is ready.
 */
async function waitForReady(): Promise<void> {
  await screen.findByRole("region", { name: "Lesson" });
  await screen.findByRole("region", { name: "Tutor conversation" });
}

/**
 * Opens the plan's activity list from the control the page offers for it.
 *
 * The list is a drawer now, so a test that reads it opens it the way a learner does instead of
 * asserting a region the page deliberately keeps out of the column until it is asked for.
 * @returns The list's region, once the drawer is open.
 */
function openPlanActivities(): HTMLElement {
  fireEvent.click(screen.getByRole("button", { name: "Choose a plan activity" }));
  return screen.getByRole("region", { name: "Plan activities" });
}

/**
 * Types a message and sends it, then waits for the turn to be accepted.
 * @param recorder The request recorder, so the test can wait for the turn request.
 * @param message The message to send.
 */
async function sendMessage(recorder: Recorder, message: string): Promise<void> {
  fireEvent.change(screen.getByLabelText("Your message"), { target: { value: message } });
  fireEvent.click(screen.getByRole("button", { name: "Send your message" }));
  await waitFor(() => expect(recorder.turns).toHaveLength(1));
}

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("NotebookPage bootstrap", () => {
  it("issues the five steps in order and shows the lesson, exercise and rubric before help", async () => {
    const recorder = serve();
    const { container } = renderPage();
    await waitForReady();

    // The progress read, the pack, the lesson and the session, in that order, with the server's own
    // plan pin and objective and the exact pack and lesson versions the next request needs.
    expect(
      recorder.sequence.filter((label) => (BOOTSTRAP_LABELS as readonly string[]).includes(label)),
    ).toEqual([
        "progress",
        "prepare",
        "lessons",
        "sessions",
      ],
    );
    expect(recorder.preparations[0]?.body).toMatchObject({
      plan_id: PLAN_ID,
      plan_version: 2,
      objective_id: OBJECTIVE_ID,
    });
    // The bootstrap's preparation is a resume, not a research request; the member is omitted.
    expect(recorder.preparations[0]?.body).not.toHaveProperty("research_again");
    expect(recorder.lessons[0]?.body).toMatchObject({
      pack: { pack_id: PACK_ID, version: PACK_VERSION },
    });
    expect(recorder.lessons[0]?.body).not.toHaveProperty("accept_limited_pack");
    expect(recorder.sessions[0]?.body).toMatchObject({
      activity_id: ACTIVITY_ID,
      lesson_version: LESSON_VERSION,
      pack: { pack_id: PACK_ID, version: PACK_VERSION },
    });
    expect(recorder.sessions[0]?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);

    // One page-level heading, named for the activity rather than the page, and the lesson and chat
    // as separate labelled regions.
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(normalised(screen.getByRole("heading", { level: 1 }).textContent)).toBe(EXERCISE_TITLE);
    expect(screen.getByRole("region", { name: "Tutor conversation" })).not.toBeNull();

    // The exercise and the whole rubric are visible before the learner asks for anything. The
    // rubric lives in the page header now, the exercise stays in the lesson card.
    expect(regionText("Lesson")).toContain("Write one paragraph that records a synthetic outcome");
    expect(regionText(RUBRIC_REGION)).toContain(
      "The paragraph records the outcome and the evidence it rests on.",
    );
    expect(regionText(RUBRIC_REGION)).toContain("required");
    expect(regionText(RUBRIC_REGION)).toContain(
      "The paragraph names the outcome and the passage that supports it.",
    );

    // Markdown renders, raw HTML does not: the synthetic script never becomes an element.
    expect(regionText("Lesson")).toContain("Recording the outcome");
    expect(container.querySelector("script")).toBeNull();

    // No claim about mastery, a score or a hiring outcome appears anywhere on the page.
    expect(normalised(container.textContent)).not.toMatch(/mastery|hiring|probability|score\b|percentage/i);
  });

  it("repeats the bootstrap as a resume and keeps the prepared pack version", async () => {
    const recorder = serve();
    const first = renderPage();
    await waitForReady();
    first.unmount();

    // The page is mounted again with the same journey, as a reload would. Both preparations are
    // resumes: the same plan pin and objective, and neither body carries research_again.
    renderPage();
    await waitForReady();
    expect(recorder.preparations).toHaveLength(2);
    expect(recorder.preparations[0]?.body).toEqual({
      schema_version: 1,
      plan_id: PLAN_ID,
      plan_version: 2,
      objective_id: OBJECTIVE_ID,
    });
    expect(recorder.preparations[1]?.body).toEqual(recorder.preparations[0]?.body);
    expect(recorder.preparations[1]?.body).not.toHaveProperty("research_again");

    // The second bootstrap pins the pack version its own preparation returned, not a new pack.
    expect(recorder.lessons).toHaveLength(2);
    expect(recorder.lessons[0]?.body).toMatchObject({
      pack: { pack_id: PACK_ID, version: PACK_VERSION },
    });
    expect(recorder.lessons[1]?.body).toMatchObject({
      pack: { pack_id: PACK_ID, version: PACK_VERSION },
    });
  });

  it("restores the last turn and the interrupted draft from the session's own records", async () => {
    const draft: SessionDraft = {
      schema_version: 1,
      role: "tutor",
      text: INTERRUPTED_DRAFT,
      interrupted: true,
    };
    const lastTurn = tutorTurn("The synthetic answer that was committed before the reload.", {
      index: RESTORED_TURN_INDEX,
      citations: [],
    });
    const recorder = serve({
      sessions: () => ok(sessionStart({ lastTurn, draft, resumed: true, resumption: "unrendered_turn" })),
    });
    renderPage();
    await waitForReady();

    const conversation = regionText("Tutor conversation");
    expect(conversation).toContain(lastTurn.text);
    expect(conversation).toContain("restored from your session");
    expect(conversation).toContain("Interrupted draft");
    expect(conversation).toContain(INTERRUPTED_DRAFT);
    expect(conversation).toContain("never validated");
    expect(conversation).toContain("Your previous session was resumed");
    // A resume repeats the same session route; nothing was written into browser storage.
    expect(recorder.sessions).toHaveLength(1);
    expect(window.localStorage.length).toBe(0);
  });

  it("announces a null recommendation without preparing a pack", async () => {
    const recorder = serve({ progress: () => ok(EMPTY_REPORT) });
    renderPage();

    await screen.findByText("No activity is recommended");
    expect(recorder.progress).toHaveLength(1);
    expect(recorder.preparations).toHaveLength(0);
    expect(recorder.lessons).toHaveLength(0);
    expect(screen.queryByRole("region", { name: "Lesson" })).toBeNull();
  });

  it("stops a blocked pack with an announced refusal and materialises nothing", async () => {
    const recorder = serve({ prepare: () => ok(preparation("blocked")) });
    renderPage();

    const alert = await screen.findByRole("alert");
    const text = normalised(alert.textContent);
    expect(text).toContain("The source pack is blocked");
    expect(text).toContain(BLOCKED_REASON);
    expect(recorder.lessons).toHaveLength(0);
    expect(recorder.sessions).toHaveLength(0);
  });

  it("announces the step that failed with its typed code and retries the sequence", async () => {
    let attempts = 0;
    const recorder = serve({
      progress: () => {
        attempts += 1;
        return attempts === 1
          ? jsonResponse(404, failureBody("NOT_FOUND", "No approved plan version is reportable."))
          : ok(nextActionReport());
      },
    });
    renderPage();

    const alert = await screen.findByRole("alert");
    expect(normalised(alert.textContent)).toContain("NOT_FOUND");
    expect(screen.queryByRole("region", { name: "Lesson" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Try the five steps again" }));
    await waitForReady();
    expect(recorder.progress).toHaveLength(2);
  });

  it("reads nothing when no session is presented", async () => {
    const recorder = serve({
      auth: () =>
        jsonResponse(401, failureBody("UNAUTHENTICATED", "No valid session was presented.")),
    });
    renderPage();

    await screen.findByText(/No session is presented/);
    expect(recorder.progress).toHaveLength(0);
    expect(recorder.preparations).toHaveLength(0);
    expect(screen.queryByRole("region", { name: "Lesson" })).toBeNull();
  });
});

describe("NotebookPage limited mode", () => {
  it("stops at a limited pack and materialises nothing before the learner accepts", async () => {
    const recorder = serve({ prepare: () => ok(preparation("limited")) });
    renderPage();

    const state = await screen.findByRole("status", { name: "A limited pack is ready" });
    const text = normalised(state.textContent);
    expect(text).toContain("limited");
    expect(text).toContain(LIMITED_REASON);
    expect(text).toContain("states one limit");
    expect(text).toContain("No lesson has been materialised");
    expect(
      within(state).getByRole("button", { name: "Continue with a limited pack" }),
    ).not.toBeNull();

    // No lesson route call, no session and no exposure happened before the explicit action.
    expect(recorder.lessons).toHaveLength(0);
    expect(recorder.sessions).toHaveLength(0);
    expect(recorder.exposures).toHaveLength(0);
    expect(recorder.turns).toHaveLength(0);
    expect(screen.queryByRole("region", { name: "Lesson" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Tutor conversation" })).toBeNull();
  });

  it("materialises with the confirmed acceptance exactly once and shows the accepted state", async () => {
    const recorder = serve({
      prepare: () => ok(preparation("limited")),
      lessons: () =>
        jsonResponse(
          201,
          successBody(
            materialisation({
              packStatus: "limited",
              limited: [OBJECTIVE_ID],
              acceptedLimited: true,
            }),
          ),
        ),
    });
    renderPage();

    const state = await screen.findByRole("status", { name: "A limited pack is ready" });
    fireEvent.click(within(state).getByRole("button", { name: "Continue with a limited pack" }));
    await waitForReady();

    // One confirmation, one materialisation, and that one request carries the acceptance.
    expect(recorder.lessons).toHaveLength(1);
    expect(recorder.lessons[0]?.body).toHaveProperty("accept_limited_pack", true);
    expect(recorder.sessions).toHaveLength(1);
    expect(recorder.exposures).toHaveLength(0);
    expect(recorder.sessions[0]?.body).toMatchObject({
      activity_id: ACTIVITY_ID,
      lesson_version: LESSON_VERSION,
      pack: { pack_id: PACK_ID, version: PACK_VERSION },
    });

    // The accepted lesson states its own acceptance and the objectives it is limited for.
    const banner = screen.getByRole("status", { name: "Limited mode" });
    const text = normalised(banner.textContent);
    expect(text).toContain("limited");
    expect(text).toContain("accepted_limited_pack: true");
    expect(text).toContain("limited_objective_ids");
    expect(text).toContain(OBJECTIVE_ID);
    expect(recorder.lessons).toHaveLength(1);
  });

  it("sends no lesson request when the limited state is left or reloaded", async () => {
    const recorder = serve({ prepare: () => ok(preparation("limited")) });
    const first = renderPage();
    await screen.findByRole("status", { name: "A limited pack is ready" });

    // Leaving the page without confirming sends nothing beyond the reads that found the pack.
    first.unmount();
    const progressBeforeReload = recorder.progress.length;
    const preparationsBeforeReload = recorder.preparations.length;
    expect(recorder.lessons).toHaveLength(0);
    expect(recorder.sessions).toHaveLength(0);
    expect(recorder.exposures).toHaveLength(0);
    await waitFor(() => expect(recorder.progress).toHaveLength(progressBeforeReload));
    expect(recorder.preparations).toHaveLength(preparationsBeforeReload);

    // A reload is a fresh mount: it re-reads the recommendation and the pack, stops at the same
    // limited state again, and still materialises nothing.
    renderPage();
    await screen.findByRole("status", { name: "A limited pack is ready" });
    expect(recorder.progress).toHaveLength(progressBeforeReload + 1);
    expect(recorder.lessons).toHaveLength(0);
    expect(recorder.sessions).toHaveLength(0);
  });
});

describe("NotebookPage conversation", () => {
  it("shows a provisional delta as provisional and commits only the terminal frame's turn", async () => {
    const stream = streamHandle();
    const recorder = serve({ events: () => stream.response });
    renderPage();
    await waitForReady();

    await sendMessage(recorder, LEARNER_MESSAGE);
    expect(recorder.turns[0]?.body).toMatchObject({
      expected_turn_index: 1,
      message: LEARNER_MESSAGE,
      requested_assistance: "unassisted",
    });
    expect(recorder.turns[0]?.headers.get("Idempotency-Key")).not.toBeNull();

    // The learner's message appears once, with the turn index the session expected.
    const conversation = screen.getByRole("region", { name: "Tutor conversation" });
    expect(normalised(conversation.textContent)).toContain(`Turn 1`);
    expect(within(conversation).getAllByText(LEARNER_MESSAGE)).toHaveLength(1);

    stream.push(deltaFrame(DELTA_TEXT));
    await waitFor(() => {
      expect(regionText("Tutor conversation")).toContain(DELTA_TEXT);
    });
    // The delta is labelled provisional and sits outside the live region that announces state.
    expect(regionText("Tutor conversation")).toContain("Provisional text · not a committed answer");
    expect(regionText("Tutor conversation")).not.toContain(COMMITTED_TEXT);
    expect(screen.getAllByRole("status").some((entry) => entry.textContent?.includes(DELTA_TEXT))).toBe(
      false,
    );

    stream.push(completedFrame(tutorTurn(COMMITTED_TEXT, { assistance: "unassisted" })));
    stream.close();
    await waitFor(() => {
      expect(regionText("Tutor conversation")).toContain(COMMITTED_TEXT);
    });
    // The provisional block is gone and the committed answer is the frame's own turn text.
    expect(regionText("Tutor conversation")).not.toContain(DELTA_TEXT);
    expect(regionText("Tutor conversation")).not.toContain("Provisional text");
    expect(regionText("Tutor conversation")).toContain("The tutor's answer is committed");
    // The committed turn's own citations are markers, not pasted excerpts.
    expect(
      within(conversation).getByRole("button", { name: /Source 1: Synthetic documentation page/ }),
    ).not.toBeNull();
  });

  it("falls back to the operation status when the stream ends without a terminal frame", async () => {
    const recorder = serve({
      events: () => streamResponse([deltaFrame(DELTA_TEXT)]),
      operation: () => ok(operation("complete", { turn: tutorTurn(POLLED_TEXT) })),
    });
    renderPage();
    await waitForReady();
    await sendMessage(recorder, LEARNER_MESSAGE);

    await waitFor(() => {
      expect(regionText("Tutor conversation")).toContain(POLLED_TEXT);
    });
    expect(recorder.operations.length).toBeGreaterThanOrEqual(1);
    expect(regionText("Tutor conversation")).not.toContain(DELTA_TEXT);
  });

  it("shows the retained draft as a draft when the operation is interrupted", async () => {
    const recorder = serve({
      events: () => streamResponse([deltaFrame(DELTA_TEXT)]),
      operation: () =>
        ok(
          operation("interrupted", {
            draft: {
              schema_version: 1,
              role: "tutor",
              text: INTERRUPTED_DRAFT,
              interrupted: true,
            },
          }),
        ),
    });
    renderPage();
    await waitForReady();
    await sendMessage(recorder, LEARNER_MESSAGE);

    await waitFor(() => {
      expect(regionText("Tutor conversation")).toContain("Interrupted draft");
    });
    const conversation = regionText("Tutor conversation");
    expect(conversation).toContain(INTERRUPTED_DRAFT);
    expect(conversation).toContain(LEARNER_MESSAGE);
    // The provisional stream text is never promoted: the committed draft replaces it.
    expect(conversation).not.toContain(DELTA_TEXT);
    expect(conversation).not.toContain("The tutor's answer is committed");
  });

  it("shows a typed error frame and keeps the learner's message", async () => {
    const recorder = serve({
      events: () => streamResponse([errorFrame("PROVIDER_UNAVAILABLE", "The model gateway did not answer.")]),
    });
    renderPage();
    await waitForReady();
    await sendMessage(recorder, LEARNER_MESSAGE);

    await waitFor(() => {
      expect(regionText("Tutor conversation")).toContain("PROVIDER_UNAVAILABLE");
    });
    const conversation = screen.getByRole("region", { name: "Tutor conversation" });
    expect(normalised(conversation.textContent)).toContain("The model gateway did not answer.");
    expect(normalised(conversation.textContent)).toContain(LEARNER_MESSAGE);
    expect(normalised(conversation.textContent)).toContain("not committed");

    // The refused message can be put back into the composer without being retyped.
    fireEvent.click(
      within(conversation).getByRole("button", { name: "Put this message back in the composer" }),
    );
    expect((screen.getByLabelText("Your message") as HTMLTextAreaElement).value).toBe(LEARNER_MESSAGE);
  });

  it("ignores an unrecognised frame and never renders it", async () => {
    const recorder = serve({
      events: () =>
        streamResponse([
          deltaFrame(DELTA_TEXT),
          { schema_version: 1, event: "future_frame", text: "A frame from a later contract." },
          completedFrame(tutorTurn(COMMITTED_TEXT)),
        ]),
    });
    renderPage();
    await waitForReady();
    await sendMessage(recorder, LEARNER_MESSAGE);

    await waitFor(() => {
      expect(regionText("Tutor conversation")).toContain(COMMITTED_TEXT);
    });
    expect(regionText("Tutor conversation")).not.toContain("A frame from a later contract.");
  });
});

describe("NotebookPage assistance", () => {
  it("requests a hint and records the hint exposure with the lesson version and objective", async () => {
    const recorder = serve({
      events: () =>
        streamResponse([completedFrame(tutorTurn("A synthetic hint.", { assistance: "hints" }))]),
      exposure: () => jsonResponse(201, successBody(exposureReceipt("hint_viewed"))),
    });
    renderPage();
    await waitForReady();

    fireEvent.click(screen.getByRole("button", { name: "Ask for a hint" }));
    expect(screen.getByRole("button", { name: "Ask for a hint" }).getAttribute("aria-pressed")).toBe(
      "true",
    );
    expect(regionText("Tutor conversation")).toContain("A hint is requested with your next message.");

    await sendMessage(recorder, LEARNER_MESSAGE);
    expect(recorder.turns[0]?.body).toMatchObject({ requested_assistance: "hints" });
    await waitFor(() => expect(recorder.exposures).toHaveLength(1));
    expect(recorder.exposures[0]?.body).toMatchObject({
      kind: "hint_viewed",
      lesson_version: LESSON_VERSION,
      objective_id: OBJECTIVE_ID,
    });
    expect(recorder.exposures[0]?.headers.get("Idempotency-Key")).not.toBeNull();
    expect(regionText("Tutor conversation")).toContain("Assistance:");
    expect(regionText("Tutor conversation")).toContain("hints");
    expect(regionText("Tutor conversation")).toContain("The hint view was recorded");
  });

  it("requests the direct solution and records the solution exposure", async () => {
    const recorder = serve({
      events: () =>
        streamResponse([
          completedFrame(tutorTurn("The synthetic direct solution.", { assistance: "direct_solution" })),
        ]),
      exposure: () => jsonResponse(201, successBody(exposureReceipt("solution_viewed"))),
    });
    renderPage();
    await waitForReady();

    fireEvent.click(screen.getByRole("button", { name: "Show the direct solution" }));
    expect(
      screen.getByRole("button", { name: "Show the direct solution" }).getAttribute("aria-pressed"),
    ).toBe("true");
    expect(regionText("Tutor conversation")).toContain(
      "The direct solution is requested with your next message.",
    );

    await sendMessage(recorder, LEARNER_MESSAGE);
    expect(recorder.turns[0]?.body).toMatchObject({ requested_assistance: "direct_solution" });
    await waitFor(() => expect(recorder.exposures).toHaveLength(1));
    expect(recorder.exposures[0]?.body).toMatchObject({ kind: "solution_viewed" });
    expect(regionText("Tutor conversation")).toContain("direct_solution");
    expect(regionText("Tutor conversation")).toContain("The direct-solution view was recorded");

    // The request is spent with the turn it armed, so the next message is unassisted.
    expect(
      screen.getByRole("button", { name: "Show the direct solution" }).getAttribute("aria-pressed"),
    ).toBe("false");
  });
});

describe("NotebookPage citations", () => {
  it("opens the exact stored excerpt in the inspector and never quotes it in the chat", async () => {
    const recorder = serve();
    renderPage();
    await waitForReady();
    // The rail lists the notebook's material, which supplies the selection state the inspector names.
    await screen.findByRole("region", { name: "Material for this activity" });
    await waitFor(() => expect(recorder.notebookReads.length).toBeGreaterThanOrEqual(1));

    // The rail keeps every lesson citation one click away now that the card prints no markers.
    const railCitations = screen.getByRole("region", { name: "Citations in this activity" });
    const marker = within(railCitations).getByRole("button", {
      name: /Source 1: Synthetic documentation page/,
    });
    fireEvent.click(marker);
    // The inspector opens as a labelled dialog, which is where the stored passage is read.
    expect(screen.getByRole("dialog", { name: "Source inspector" })).not.toBeNull();
    await waitFor(() => {
      expect(regionText("Source inspector")).toContain(PASSAGE_TEXT);
    });
    expect(recorder.passages).toHaveLength(1);
    expect(recorder.passages[0]?.url).toBe(PASSAGE_PATH);

    const inspector = regionText("Source inspector");
    expect(inspector).toContain(PASSAGE_LOCATOR);
    expect(inspector).toContain(SPAN_ID);
    expect(inspector).toContain(SOURCE_ID);
    expect(inspector).toContain("version 2");
    expect(inspector).toContain(PUBLISHER);
    expect(inspector).toContain("2026-12-01T09:00:00Z");
    expect(inspector).toContain("available");
    expect(inspector).toContain("metadata_only");
    expect(inspector).toContain("selected");
    expect(inspector).toContain(PASSAGE.created_at);

    // The excerpt is the inspector's only copy: the transcript never quotes it.
    expect(regionText("Tutor conversation")).not.toContain(PASSAGE_TEXT);
    expect(regionText("Lesson")).not.toContain(PASSAGE_TEXT);
  });

  it("shows the citation's own state and span when the passage read is refused", async () => {
    const recorder = serve({
      passage: () =>
        jsonResponse(
          404,
          failureBody("NOT_FOUND", "No passage with that identifier is stored for this journey."),
        ),
    });
    renderPage();
    await waitForReady();

    fireEvent.click(
      within(screen.getByRole("region", { name: "Citations in this activity" })).getByRole("button", {
        name: /Source 1: Synthetic documentation page/,
      }),
    );
    const alert = await within(screen.getByRole("region", { name: "Source inspector" })).findByRole(
      "alert",
    );
    const text = normalised(alert.textContent);
    expect(text).toContain("NOT_FOUND");
    expect(text).toContain(SPAN_ID);
    expect(text).toContain("validated");
    expect(text).toContain("no other passage is shown in its place");
    expect(text).not.toContain(PASSAGE_TEXT);
    expect(recorder.passages).toHaveLength(1);
  });
});

describe("NotebookPage assessment action", () => {
  it("opens the assessment step with the exact frozen target the session started on", async () => {
    // The session names a newer lesson than the one it pinned: the target is the pinned version the
    // learner worked through, never the newest record.
    const newer = LESSON_VERSION + 2;
    const recorder = serve({
      sessions: () => ok({ ...sessionStart(), latest_lesson_version: newer }),
    });
    renderPage();
    await waitForReady();
    // The shared notebook read settles before the action is taken, so its request cannot be
    // mistaken for something the action triggered.
    await waitFor(() => expect(recorder.notebookReads.length).toBeGreaterThanOrEqual(1));

    const action = screen.getByRole("link", { name: ASSESSMENT_LABEL });
    expect(action.getAttribute("href")).toBe(ASSESSMENT_PATH);
    // The address names no identifier: the frozen target travels in the router entry, not the URL.
    expect(action.getAttribute("href")).not.toContain("?");

    // Nothing was written into browser storage while the page was showing the action.
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);

    const bootstrapReads = {
      progress: recorder.progress.length,
      preparations: recorder.preparations.length,
      lessons: recorder.lessons.length,
      sessions: recorder.sessions.length,
    };
    fireEvent.click(action);

    const arrival = await screen.findByRole("region", { name: "Assessment opened" });
    const text = normalised(arrival.textContent);
    // The destination is the assessment address and nothing else.
    expect(text).toContain(`Address: ${ASSESSMENT_PATH}`);
    expect(text).not.toContain("carried no valid assessment target");
    // Every member is the value the bootstrap held, and the shared validator accepted it.
    expect(text).toContain(`Journey: ${JOURNEY_ID}`);
    expect(text).toContain(`Activity: ${ACTIVITY_ID}`);
    expect(text).toContain(`Session: ${SESSION_ID}`);
    expect(text).toContain(`Lesson version: ${LESSON_VERSION}`);
    expect(text).toContain(`Pack: ${PACK_ID} at version ${PACK_VERSION}`);
    expect(text).toContain(`Rubric: ${RUBRIC.id} at version ${RUBRIC.version}`);
    expect(text).toContain(
      "rubric:criterion-evidence: The paragraph records the outcome and the evidence it rests on.",
    );
    expect(text).toContain(
      "rubric:criterion-limit: The paragraph states one limit of the recorded approach.",
    );

    // The action re-read nothing: the four bootstrap documents were the only source of the target.
    expect(recorder.progress).toHaveLength(bootstrapReads.progress);
    expect(recorder.preparations).toHaveLength(bootstrapReads.preparations);
    expect(recorder.lessons).toHaveLength(bootstrapReads.lessons);
    expect(recorder.sessions).toHaveLength(bootstrapReads.sessions);
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it("offers the action only after the lesson and session are ready", async () => {
    let release = (): void => undefined;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    const recorder = serve({
      sessions: async () => {
        await held;
        return ok(sessionStart());
      },
    });
    renderPage();

    // The session request is in flight: no lesson, no rubric and therefore no action.
    await waitFor(() => expect(recorder.sessions).toHaveLength(1));
    expect(screen.queryByRole("region", { name: "Lesson" })).toBeNull();
    expect(screen.queryByRole("link", { name: ASSESSMENT_LABEL })).toBeNull();
    expect(screen.queryByRole("region", { name: "Assessment" })).toBeNull();

    release();
    await waitForReady();
    expect(screen.getByRole("link", { name: ASSESSMENT_LABEL })).not.toBeNull();
  });

  it("offers no action while the pack is blocked", async () => {
    serve({ prepare: () => ok(preparation("blocked")) });
    renderPage();

    await screen.findByRole("alert");
    expect(screen.queryByRole("region", { name: "Assessment" })).toBeNull();
    expect(screen.queryByRole("link", { name: ASSESSMENT_LABEL })).toBeNull();
  });

  it("offers no action while a limited pack waits for the learner's decision", async () => {
    serve({ prepare: () => ok(preparation("limited")) });
    renderPage();

    await screen.findByRole("status", { name: "A limited pack is ready" });
    expect(screen.queryByRole("region", { name: "Assessment" })).toBeNull();
    expect(screen.queryByRole("link", { name: ASSESSMENT_LABEL })).toBeNull();
  });

  it("offers no action when a bootstrap step was refused", async () => {
    serve({
      progress: () =>
        jsonResponse(404, failureBody("NOT_FOUND", "No approved plan version is reportable.")),
    });
    renderPage();

    await screen.findByRole("alert");
    expect(screen.queryByRole("link", { name: ASSESSMENT_LABEL })).toBeNull();
  });

  it("offers no action when the rubric the session started on has no criterion", async () => {
    serve({ sessions: () => ok({ ...sessionStart(), rubric: { ...RUBRIC, criteria: [] } }) });
    renderPage();
    await waitForReady();

    // The lesson renders, but the target the action would carry is incomplete, so nothing is
    // offered rather than a state the assessment page would reject.
    expect(screen.queryByRole("region", { name: "Assessment" })).toBeNull();
    expect(screen.queryByRole("link", { name: ASSESSMENT_LABEL })).toBeNull();
  });

  it("offers the action once a limited pack is explicitly confirmed", async () => {
    serve({
      prepare: () => ok(preparation("limited")),
      lessons: () =>
        jsonResponse(
          201,
          successBody(
            materialisation({
              packStatus: "limited",
              limited: [OBJECTIVE_ID],
              acceptedLimited: true,
            }),
          ),
        ),
    });
    renderPage();

    const state = await screen.findByRole("status", { name: "A limited pack is ready" });
    fireEvent.click(within(state).getByRole("button", { name: "Continue with a limited pack" }));
    await waitForReady();

    // The confirmed lesson and session make the target complete, so the action is offered then.
    const action = screen.getByRole("link", { name: ASSESSMENT_LABEL });
    expect(action.getAttribute("href")).toBe(ASSESSMENT_PATH);
    expect(window.localStorage.length).toBe(0);
  });
});

describe("NotebookPage activity choice", () => {
  it("teaches an assessable activity when the runtime recommends a reading one", async () => {
    const recorder = serve({
      progress: () => ok(readingReport()),
      activities: () => ok(planActivities(READING_FIRST_PLAN)),
    });
    renderPage();
    await waitForReady();

    // The plan was read once, for the report's own plan version.
    expect(recorder.activityReads).toHaveLength(1);
    expect(recorder.activityReads[0]?.url).toBe(ACTIVITIES_PATH);

    // The chain ran for the exercise, the first scheduled activity that carries a rubric.
    expect(recorder.preparations).toHaveLength(1);
    expect(recorder.preparations[0]?.url).toBe(PREPARE_PATH);
    expect(recorder.preparations[0]?.body).toMatchObject({
      plan_id: PLAN_ID,
      plan_version: 2,
      objective_id: OBJECTIVE_ID,
    });
    expect(recorder.lessons.map((request) => request.url)).toEqual([LESSONS_PATH]);
    expect(recorder.sessions[0]?.body).toMatchObject({ activity_id: ACTIVITY_ID });

    // The page rendered the exercise rather than an error for the reading recommendation.
    expect(screen.queryByRole("alert")).toBeNull();
    expect(detailsText()).toContain(RUBRIC.id);

    // The reading activity is named as the runtime's recommendation, described as reading.
    openPlanActivities();
    const panel = regionText("Plan activities");
    expect(panel).toContain(READING_TITLE);
    expect(panel).toContain("The runtime recommended this activity next.");
    expect(panel).toContain("This is a reading activity");
    expect(panel).toContain(EXERCISE_TITLE);

    // Its row names no rubric at all, so none was borrowed from the exercise beside it.
    const rows = within(screen.getByRole("region", { name: "Plan activities" })).getAllByRole(
      "listitem",
    );
    const readingRow = rows.find((row) => normalised(row.textContent).includes(READING_TITLE));
    expect(normalised(readingRow?.textContent)).toContain("Reading");
    expect(normalised(readingRow?.textContent)).toContain("froze no rubric");
    expect(normalised(readingRow?.textContent)).not.toContain(RUBRIC.id);
    expect(normalised(readingRow?.textContent)).not.toContain(PROJECT_RUBRIC_ID);

    // A reading activity offers no lesson control, and no request named it.
    expect(screen.queryByRole("button", { name: `Open ${READING_TITLE}` })).toBeNull();
    const requested = [...recorder.preparations, ...recorder.lessons].map((request) => request.url);
    expect(requested.some((url) => url.includes(encodeURIComponent(READING_ID)))).toBe(false);
  });

  it("announces a plan that schedules no assessed activity and prepares nothing", async () => {
    const recorder = serve({
      progress: () => ok(readingReport()),
      activities: () => ok(planActivities([readingActivity()])),
    });
    renderPage();

    const state = await screen.findByRole("region", { name: "No assessed activity in this plan" });
    const text = normalised(state.textContent);
    expect(text).toContain(PLAN_ID);
    expect(text).toContain("version 2");
    expect(text).toContain("schedules 1 activity");
    expect(text).toContain("froze no rubric");

    // The plan and its one reading activity were read; nothing was materialised for it.
    expect(recorder.activityReads).toHaveLength(1);
    expect(recorder.preparations).toHaveLength(0);
    expect(recorder.lessons).toHaveLength(0);
    expect(recorder.sessions).toHaveLength(0);
    expect(screen.queryByRole("region", { name: "Lesson" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button", { name: `Open ${READING_TITLE}` })).toBeNull();
    // The list is still reachable, which is what tells the learner why nothing was taught.
    openPlanActivities();
    expect(regionText("Plan activities")).toContain("no rubric");
  });

  it("opens another assessable activity with its own pack, objective and rubric", async () => {
    const recorder = serve({
      progress: () => ok(readingReport()),
      activities: () => ok(planActivities(READING_FIRST_PLAN)),
    });
    renderPage();
    await waitForReady();
    expect(detailsText()).toContain(RUBRIC.id);

    openPlanActivities();
    fireEvent.click(screen.getByRole("button", { name: `Open ${PROJECT_TITLE}` }));
    // The chain re-ran for the project, so its own preparation was requested before the page was
    // ready again; the old lesson had stopped rendering by then.
    await waitFor(() =>
      expect(
        recorder.preparations.some((request) => request.url === PROJECT_PREPARE_PATH),
      ).toBe(true),
    );
    await waitForReady();

    expect(recorder.preparations.at(-1)?.url).toBe(PROJECT_PREPARE_PATH);
    expect(recorder.preparations.at(-1)?.body).toMatchObject({
      plan_id: PLAN_ID,
      plan_version: 2,
      objective_id: PROJECT_OBJECTIVE_ID,
    });
    expect(recorder.lessons.at(-1)?.url).toBe(PROJECT_LESSONS_PATH);
    expect(recorder.sessions.at(-1)?.body).toMatchObject({
      activity_id: PROJECT_ID,
      pack: { pack_id: PACK_ID, version: PACK_VERSION },
    });

    // The rubric shown is the chosen activity's, read for it and published by its own session.
    const rubricRegion = regionText(RUBRIC_REGION);
    expect(rubricRegion).toContain("The project states the scope it covers");
    const pins = detailsText();
    expect(pins).toContain(PROJECT_RUBRIC_ID);
    expect(pins).toContain(PROJECT_RUBRIC_VERSION);
    expect(pins).not.toContain(RUBRIC.id);
    expect(pins).not.toContain("rubric:criterion-evidence");

    // The list marks the project as the one taught, names its rubric, and keeps the reading activity
    // as the runtime's own recommendation.
    openPlanActivities();
    const panel = regionText("Plan activities");
    expect(panel).toContain(PROJECT_TITLE);
    expect(panel).toContain(PROJECT_RUBRIC_ID);
    expect(panel).toContain("This page teaches it");
    expect(panel).toContain("The runtime recommended this activity next.");

    // Nothing was requested for the reading activity, whose row still names no rubric.
    const rows = within(screen.getByRole("region", { name: "Plan activities" })).getAllByRole(
      "listitem",
    );
    const readingRow = rows.find((row) => normalised(row.textContent).includes(READING_TITLE));
    expect(normalised(readingRow?.textContent)).toContain("froze no rubric");
    expect(normalised(readingRow?.textContent)).not.toContain(PROJECT_RUBRIC_ID);
    const requested = [...recorder.preparations, ...recorder.lessons].map((request) => request.url);
    expect(requested.some((url) => url.includes(encodeURIComponent(READING_ID)))).toBe(false);
  });
});

/*
 * The chat-first layout.
 *
 * These tests own the three columns, the lesson card, the drawers and the notes region. The
 * bootstrap, the conversation, the assistance, the citations and the activity choice are proven by
 * the suites above; nothing here restates them, and every existing assertion those suites make is
 * kept. What is asserted here is what this change introduced: which landmarks exist, what the card's
 * disclosure does, that the answer action leads the page above the card, what a drawer does to
 * focus, and that the notes region is the private preparation panel, which reads its listing on
 * mount as the other rail regions do and offers a read control only as the retry after a refused
 * read.
 */

/** The viewport query the rail becomes a drawer below; restated so a rename fails this file too. */
const RAIL_QUERY = NARROW_NOTEBOOK_QUERY;

/**
 * Installs a `matchMedia` that answers one query and reports the answer a test changes.
 *
 * The rail's shape is a behavioural decision rather than a stylesheet one, so the layout tests
 * decide it the way a resize does: `useMediaQuery` reads the query once during the first render and
 * subscribes to its change event, and this stub supplies both.
 * @param matches The answer the query gives when a component first reads it.
 * @returns A setter that changes the answer and dispatches the event a resize would.
 */
function installViewport(matches: boolean): (next: boolean) => void {
  let current = matches;
  const listeners = new Set<(event: MediaQueryListEvent) => void>();
  const list = {
    get matches() {
      return current;
    },
    media: RAIL_QUERY,
    /** Registers one listener the setter below calls. */
    addEventListener: (_type: string, listener: (event: MediaQueryListEvent) => void) => {
      listeners.add(listener);
    },
    /** Removes the listener the hook's cleanup drops. */
    removeEventListener: (_type: string, listener: (event: MediaQueryListEvent) => void) => {
      listeners.delete(listener);
    },
  } as unknown as MediaQueryList;

  vi.stubGlobal("matchMedia", (query: string) => {
    expect(query).toBe(RAIL_QUERY);
    return list;
  });

  return (next: boolean): void => {
    current = next;
    for (const listener of listeners) {
      listener({ matches: next, media: RAIL_QUERY } as MediaQueryListEvent);
    }
  };
}

describe("NotebookPage layout", () => {
  it("renders three named landmarks and keeps the lesson and the chat inside the tutor column", async () => {
    const recorder = serve();
    renderPage();
    await waitForReady();

    // The three regions a reader navigates between: the chat, the rail, and the notes region in it.
    const chat = screen.getByRole("region", { name: "Tutor chat" });
    const rail = screen.getByRole("complementary", { name: "Sources and your notes" });
    const sources = within(rail).getByRole("region", { name: "Sources" });
    expect(within(rail).getByRole("region", { name: "Your notes" })).not.toBeNull();

    // The lesson card and the conversation are both inside the chat column, not beside it.
    expect(within(chat).getByRole("region", { name: "Lesson" })).not.toBeNull();
    expect(within(chat).getByRole("region", { name: "Tutor conversation" })).not.toBeNull();
    expect(within(rail).queryByRole("region", { name: "Lesson" })).toBeNull();

    // The source list is the rail's, and it is the same notebook read the page made once.
    expect(within(sources).getByRole("region", { name: "Material for this activity" })).not.toBeNull();
    expect(recorder.notebookReads).toHaveLength(1);

    // The assessment action leads the page above the lesson card it belongs to.
    const lesson = within(chat).getByRole("region", { name: "Lesson" });
    const action = screen.getByRole("link", { name: ASSESSMENT_LABEL });
    expect(within(lesson).queryByRole("link", { name: ASSESSMENT_LABEL })).toBeNull();
    expect(precedes(action, lesson)).toBe(true);
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });

  it("opens the lesson card by default for an assessable activity and collapses it from the keyboard", async () => {
    serve();
    renderPage();
    await waitForReady();

    const lesson = screen.getByRole("region", { name: "Lesson" });
    const toggle = within(lesson).getByRole("button", { name: "Collapse the lesson" });
    // The rubric is visible before anything is submitted, and the toggle says the region is open.
    // The rubric is the page header's now, not the card's.
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("region", { name: RUBRIC_REGION })).not.toBeNull();
    expect(screen.getByRole("heading", { name: /Criterion 1:/ })).not.toBeNull();

    // The disclosure names the region it controls and the sentence that states its state.
    const bodyId = toggle.getAttribute("aria-controls");
    expect(bodyId).not.toBeNull();
    const describedBy = toggle.getAttribute("aria-describedby");
    expect(describedBy).not.toBeNull();
    expect(normalised(document.getElementById(describedBy ?? "")?.textContent)).toContain(
      "are showing",
    );

    // Collapsing removes the body, its exercise and the rubric together, and says so politely.
    fireEvent.click(toggle);
    const expand = within(lesson).getByRole("button", { name: "Expand the lesson" });
    expect(expand.getAttribute("aria-expanded")).toBe("false");
    expect(document.getElementById(bodyId ?? "")).toBeNull();
    expect(within(lesson).queryByRole("region", { name: "Exercise" })).toBeNull();
    // The rubric stays visible: collapsing the lesson never hides the criteria.
    expect(screen.getByRole("region", { name: RUBRIC_REGION })).not.toBeNull();
    expect(normalised(document.getElementById(describedBy ?? "")?.textContent)).toContain(
      "collapsed",
    );
    // The page header keeps naming the activity and its pins while the card is collapsed.
    expect(normalised(screen.getByRole("heading", { level: 1 }).textContent)).toBe(EXERCISE_TITLE);
    expect(detailsText()).toContain(RUBRIC.id);

    // Expanding restores the same three regions, with no request behind either change.
    fireEvent.click(expand);
    expect(
      within(lesson).getByRole("button", { name: "Collapse the lesson" }).getAttribute(
        "aria-expanded",
      ),
    ).toBe("true");
    expect(within(lesson).getByRole("region", { name: "Reading" })).not.toBeNull();
  });

  it("keeps the lesson's citations in the rail and prints no marker list inside the card", async () => {
    serve();
    renderPage();
    await waitForReady();

    const lesson = screen.getByRole("region", { name: "Lesson" });
    // The card carries no inline marker and no citation list: the passage is one click away.
    expect(within(lesson).queryByRole("button", { name: /Source [0-9]+:/ })).toBeNull();
    expect(normalised(lesson.textContent)).not.toContain("Section 3");

    // The rail lists the citation the lesson declares, with the marker that opens the passage.
    const citations = screen.getByRole("region", { name: "Citations in this activity" });
    expect(
      within(citations).getByRole("button", { name: /Source 1: Synthetic documentation page/ }),
    ).not.toBeNull();
    expect(normalised(citations.textContent)).toContain("Section 3");
    // The card holds no second citation list of its own, and no heading names one.
    expect(within(lesson).queryByRole("region", { name: "Citations in this activity" })).toBeNull();
  });

  it("replaces the notes placeholder with the panel that reads the journey's notes on mount", async () => {
    const recorder = serve();
    renderPage();
    await waitForReady();

    const notes = screen.getByRole("region", { name: "Your notes" });
    const text = normalised(notes.textContent);
    // The placeholder is gone; the panel states the rule in words and lists what the read returned.
    expect(text).not.toContain("not part of this page yet");
    expect(text).toContain("Private preparation, never evidence.");
    expect(text).toContain("no note reaches the assessment record");

    // The panel read the listing on mount, as the other rail regions do, with no control pressed.
    await waitFor(() => {
      expect(recorder.noteReads).toHaveLength(1);
    });
    expect(recorder.noteReads[0]?.url).toBe(NOTES_PATH);
    expect(recorder.noteReads[0]?.method).toBe("GET");
    // No read control is offered beside a listing that was already read, and no write was sent.
    expect(within(notes).queryByRole("button", { name: /^Read your notes/u })).toBeNull();
    expect(normalised(notes.textContent)).toContain(
      "You have written no note for this journey yet, so the listing is empty.",
    );
    const written = [
      ...recorder.progress,
      ...recorder.activityReads,
      ...recorder.preparations,
      ...recorder.lessons,
      ...recorder.sessions,
      ...recorder.notebookReads,
      ...recorder.noteReads,
      ...recorder.passages,
      ...recorder.turns,
      ...recorder.streams,
      ...recorder.operations,
      ...recorder.exposures,
    ].filter((request) => request.method !== "GET");
    expect(written.some((request) => /notes/iu.test(request.url))).toBe(false);
  });
});

/*
 * The hierarchy.
 *
 * The ready view leads with the activity and its rubric, so these tests assert the reading order the
 * learner meets: the eyebrow and the activity's title, the published task, the answer action, the
 * whole rubric, and only then the lesson's reading. They also own the one place the pinned
 * identifiers may appear, that collapsing the lesson never hides the criteria, and the composer's
 * docked geometry.
 */

/**
 * The one member of Node's file-system module the stylesheet check calls.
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
 * an object whose keys are the hashed class names, and the docked composer's geometry is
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
    return reader.readFileSync(`${directory}/NotebookPage.module.css`, "utf8");
  } catch {
    return null;
  }
}

/**
 * Splits a stylesheet into one entry per block, so a rule's own declarations can be read.
 *
 * Comments are removed first, so a comment above a rule cannot become part of the selector the
 * check looks up.
 * @param css Stylesheet text.
 * @returns One entry per selector block, with its declarations joined into one string.
 */
function blocksOf(css: string): readonly { selector: string; body: string }[] {
  const declarations = css.replace(/\/\*[\s\S]*?\*\//gu, "");
  return [...declarations.matchAll(/([^{}]+)\{([^{}]*)\}/gu)].map((match) => ({
    selector: (match[1] ?? "").trim(),
    body: match[2] ?? "",
  }));
}

/**
 * Reads one class's own declarations from the module stylesheet.
 * @param css Stylesheet text.
 * @param selector The class selector to find, including its leading dot.
 * @returns The block's declarations, or undefined when the stylesheet does not declare it.
 */
function blockFor(
  css: string,
  selector: string,
): { selector: string; body: string } | undefined {
  return blocksOf(css).find((entry) =>
    entry.selector.split(",").map((part) => part.trim()).includes(selector),
  );
}

describe("NotebookPage hierarchy", () => {
  it("test_the_ready_view_leads_with_the_activity_title_and_task", async () => {
    serve();
    renderPage();
    await waitForReady();

    // One top-level heading, and it names the activity rather than the page.
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    const heading = screen.getByRole("heading", { level: 1 });
    expect(normalised(heading.textContent)).toBe(EXERCISE_TITLE);

    // The eyebrow states the plan's own minutes and the stored type, never elapsed time.
    const eyebrow = screen.getByText(
      `Notebook · ${String(ACTIVITY.minutes)} min planned · Exercise`,
    );
    expect(precedes(eyebrow, heading)).toBe(true);

    // One line carries the published deliverable, and it comes before the reading.
    const task = screen.getByText(/^One paragraph\.$/u);
    expect(normalised(task.textContent)).toBe("Your task: One paragraph.");
    expect(within(task).getByText("Your task:")).toBeDefined();
    expect(precedes(heading, task)).toBe(true);
    expect(precedes(task, screen.getByRole("region", { name: "Lesson" }))).toBe(true);

    // No objective identifier is presented as an objective name, and no elapsed time is claimed.
    expect(normalised(heading.textContent)).not.toContain(OBJECTIVE_ID);
    expect(normalised(document.body.textContent)).not.toMatch(/\belapsed\b/u);
  });

  it("test_the_answer_action_and_rubric_are_reachable_before_the_lesson_body", async () => {
    serve();
    renderPage();
    await waitForReady();

    const action = screen.getByRole("link", { name: ASSESSMENT_LABEL });
    const rubric = screen.getByRole("region", { name: RUBRIC_REGION });
    const lesson = screen.getByRole("region", { name: "Lesson" });

    // The action and the whole rubric come before the lesson body, and neither is a second copy.
    expect(action.getAttribute("href")).toBe(ASSESSMENT_PATH);
    expect(precedes(action, rubric)).toBe(true);
    expect(precedes(rubric, lesson)).toBe(true);
    expect(within(lesson).queryByRole("link", { name: ASSESSMENT_LABEL })).toBeNull();
    expect(within(lesson).queryByRole("region", { name: RUBRIC_REGION })).toBeNull();

    // Every criterion the session published is listed, with its evidence and its flags.
    const titles = within(rubric).getAllByRole("heading", { level: 3 });
    expect(titles.map((title) => normalised(title.textContent))).toEqual([
      "Criterion 1: The paragraph records the outcome and the evidence it rests on.",
      "Criterion 2: The paragraph states one limit of the recorded approach.",
    ]);
    const text = normalised(rubric.textContent);
    expect(text).toContain("The paragraph names the outcome and the passage that supports it.");
    expect(text).toContain("The paragraph names a limit that the evidence itself establishes.");
    expect(text).toContain("required");
    expect(text).toContain("optional");

    // The raw identifiers are not in the rubric region: one disclosure owns them.
    expect(text).not.toContain(RUBRIC.id);
    expect(text).not.toContain("rubric:criterion-evidence");
  });

  it("test_lesson_metadata_and_identifiers_sit_in_one_labelled_disclosure", async () => {
    serve();
    const { container } = renderPage();
    await waitForReady();

    // One disclosure, a native `details` element labelled `Lesson details`, closed until asked.
    const disclosures = container.querySelectorAll("details");
    expect(disclosures).toHaveLength(1);
    const disclosure = disclosures[0];
    expect(disclosure).toBeDefined();
    if (disclosure === undefined) {
      return;
    }
    expect(disclosure.open).toBe(false);
    expect(container.querySelectorAll("summary")).toHaveLength(1);
    const summary = within(disclosure).getByText("Lesson details");
    expect(summary.tagName).toBe("SUMMARY");

    // Every pin and every identifier is inside it.
    const text = normalised(disclosure.textContent);
    expect(text).toMatch(/Lesson version\s*4/u);
    expect(text).toContain(`${OBJECTIVE_ID} at version 2`);
    expect(text).toContain(`${PACK_ID} at version ${String(PACK_VERSION)}`);
    expect(text).toContain(`${RUBRIC.id} at version ${RUBRIC.version}`);
    expect(text).toContain("rubric:criterion-evidence, rubric:criterion-limit");

    // Nothing in front of the reading repeats them: the heading, the task and the rubric are free
    // of every raw identifier, and the lesson card carries no second copy.
    const rubric = screen.getByRole("region", { name: RUBRIC_REGION });
    const heading = screen.getByRole("heading", { level: 1 });
    const task = screen.getByText(/^One paragraph\.$/u);
    const lesson = screen.getByRole("region", { name: "Lesson" });
    for (const identifier of [OBJECTIVE_ID, PACK_ID, RUBRIC.id, "rubric:criterion-evidence"]) {
      expect(normalised(heading.textContent)).not.toContain(identifier);
      expect(normalised(task.textContent)).not.toContain(identifier);
      expect(normalised(rubric.textContent)).not.toContain(identifier);
      expect(normalised(lesson.textContent)).not.toContain(identifier);
    }
  });

  it("test_collapsing_the_lesson_keeps_the_rubric_visible", async () => {
    serve();
    renderPage();
    await waitForReady();

    const lesson = screen.getByRole("region", { name: "Lesson" });
    fireEvent.click(within(lesson).getByRole("button", { name: "Collapse the lesson" }));

    // The reading and its exercise left the document; the rubric and the action did not.
    expect(within(lesson).queryByRole("region", { name: "Reading" })).toBeNull();
    expect(within(lesson).queryByRole("region", { name: "Exercise" })).toBeNull();
    const rubric = screen.getByRole("region", { name: RUBRIC_REGION });
    expect(within(rubric).getAllByRole("heading", { level: 3 })).toHaveLength(
      RUBRIC.criteria.length,
    );
    expect(screen.getByRole("link", { name: ASSESSMENT_LABEL })).not.toBeNull();

    // The disclosure says in words what is hidden, so the state is not a glyph or a colour.
    expect(normalised(lesson.textContent)).toContain("collapsed");
  });

  it("test_the_composer_keeps_its_scroll_margin_and_docked_position", async () => {
    serve();
    renderPage();
    await waitForReady();

    // The composer is the last thing in the conversation, and it is the only message box.
    const conversation = screen.getByRole("region", { name: "Tutor conversation" });
    const composer = screen.getByLabelText("Your message");
    const form = composer.closest("form");
    expect(composer.tagName).toBe("TEXTAREA");
    expect(form).not.toBeNull();
    expect(conversation.lastElementChild).toBe(form);

    // Focusing it scrolls nothing of the page's own accord, and no stream forces a scroll.
    const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);
    try {
      composer.focus();
      expect(document.activeElement).toBe(composer);
      expect(scrollTo).not.toHaveBeenCalled();
    } finally {
      scrollTo.mockRestore();
    }

    // The stylesheet docks the composer and reserves the room a phone keyboard covers.
    const css = await readStylesheet();
    expect(css).not.toBeNull();
    const text = css ?? "";
    const composerBlock = blockFor(text, ".composer");
    expect(composerBlock?.body).toMatch(/position:\s*sticky/u);
    expect(composerBlock?.body).toMatch(/inset-block-end:\s*0/u);
    const textareaBlock = blockFor(text, ".textarea");
    expect(textareaBlock?.body).toMatch(/scroll-margin-block:\s*6rem/u);
  });
});

describe("NotebookPage drawers", () => {
  it("opens the research and selection drawer, moves focus in, and closes on Escape to the opener", async () => {
    const recorder = serve();
    renderPage();
    await waitForReady();
    const sources = screen.getByRole("region", { name: "Sources" });
    const opener = within(sources).getByRole("button", { name: "Research and selection" });

    // Act: the drawer the rail's control opens.
    opener.focus();
    expect(document.activeElement).toBe(opener);
    fireEvent.click(opener);

    // Assert: one labelled dialog, focus on its close control, and the panel's own regions inside.
    const dialog = screen.getByRole("dialog", { name: "Research and selection" });
    const close = within(dialog).getByRole("button", {
      name: "Close the research and selection drawer",
    });
    expect(document.activeElement).toBe(close);
    expect(within(dialog).getByRole("region", { name: "Sources for this objective" })).not.toBeNull();

    // Act: Escape closes it.
    fireEvent.keyDown(close, { key: "Escape" });

    // Assert: the drawer left the document and focus returned to the control that opened it.
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(opener);
    // Two notebook reads only: the page's own and the panel's shared cached one.
    expect(recorder.notebookReads.length).toBeLessThanOrEqual(2);
  });

  it("opens the source upload drawer and closes it from its own control", async () => {
    serve();
    renderPage();
    await waitForReady();
    const opener = within(screen.getByRole("region", { name: "Sources" })).getByRole("button", {
      name: "Add a private source",
    });

    fireEvent.click(opener);
    const dialog = screen.getByRole("dialog", { name: "Add a private source" });
    const close = within(dialog).getByRole("button", {
      name: "Close the source upload drawer",
    });
    expect(within(dialog).getByRole("heading", { level: 2, name: "Add a private source" })).not.toBeNull();

    fireEvent.click(close);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(opener);
  });

  it("opens the plan activities drawer from the lesson card and lists every activity", async () => {
    serve({
      progress: () => ok(readingReport()),
      activities: () => ok(planActivities(READING_FIRST_PLAN)),
    });
    renderPage();
    await waitForReady();

    const lesson = screen.getByRole("region", { name: "Lesson" });
    const opener = within(lesson).getByRole("button", { name: "Choose a plan activity" });
    fireEvent.click(opener);

    const dialog = screen.getByRole("dialog", { name: "Plan activities" });
    const rows = within(dialog).getAllByRole("listitem");
    expect(rows.length).toBe(READING_FIRST_PLAN.length);

    // Escape closes it and returns focus to the lesson's own control.
    fireEvent.keyDown(
      within(dialog).getByRole("button", { name: "Close the plan activities drawer" }),
      { key: "Escape" },
    );
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(opener);
  });

  it("opens the source inspector as a drawer from a tutor answer and returns focus to its marker", async () => {
    const recorder = serve();
    renderPage();
    await waitForReady();
    await sendMessage(recorder, LEARNER_MESSAGE);

    const conversation = screen.getByRole("region", { name: "Tutor conversation" });
    const marker = await within(conversation).findByRole("button", {
      name: /Source 1: Synthetic documentation page/,
    });
    marker.focus();
    fireEvent.click(marker);

    const dialog = screen.getByRole("dialog", { name: "Source inspector" });
    await waitFor(() => {
      expect(normalised(dialog.textContent)).toContain(PASSAGE_TEXT);
    });

    fireEvent.keyDown(within(dialog).getByRole("button", { name: "Close the source inspector drawer" }), {
      key: "Escape",
    });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(marker);
  });

  it("makes the rail a drawer below the breakpoint and keeps the chat the whole width", async () => {
    const setMatches = installViewport(true);
    try {
      serve();
      renderPage();
      await waitForReady();

      // The rail is not a second column on a narrow viewport; its opener is offered instead.
      expect(screen.queryByRole("complementary", { name: "Sources and your notes" })).toBeNull();
      const opener = screen.getByRole("button", { name: "Open the sources and your notes" });
      expect(within(screen.getByRole("region", { name: "Tutor chat" })).getByRole(
        "region",
        { name: "Tutor conversation" },
      )).not.toBeNull();

      fireEvent.click(opener);
      const dialog = screen.getByRole("dialog", { name: "Sources and your notes" });
      expect(within(dialog).getByRole("region", { name: "Sources" })).not.toBeNull();
      expect(within(dialog).getByRole("region", { name: "Your notes" })).not.toBeNull();

      setMatches(false);
      fireEvent.keyDown(
        within(dialog).getByRole("button", { name: "Close the sources and your notes drawer" }),
        { key: "Escape" },
      );
      expect(screen.queryByRole("dialog")).toBeNull();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

/*
 * The launch.
 *
 * The card's contract: a link names one activity, and the page opens exactly that activity or
 * refuses with the reason it cannot. Every refusal here asserts the request list rather than the
 * absence of a rendered lesson, because the point is that no write was sent at all: a refused
 * launch has the two authorised reads and nothing else. The ordinary entry is asserted beside them
 * so the launch cannot have widened by accident.
 */

/** The search a link writes for one activity at one plan version, encoded as the producer writes it. */
function launchSearch(activityId: string, planVersion: number): string {
  return `?activity=${encodeURIComponent(activityId)}&plan=${String(planVersion)}`;
}

describe("NotebookPage launch", () => {
  it("opens the named activity even when the recommendation names a different one", async () => {
    // The runtime recommends the reading activity; the link names the project activity instead.
    const recorder = serve({
      progress: () => ok(readingReport()),
      activities: () => ok(planActivities(READING_FIRST_PLAN)),
    });
    renderPage(launchSearch(PROJECT_ID, 2));
    await waitForReady();

    // The two reads ran, and the chain that followed is the named activity's own.
    expect(recorder.progress).toHaveLength(1);
    expect(recorder.activityReads).toHaveLength(1);
    expect(recorder.activityReads[0]?.url).toBe(ACTIVITIES_PATH);
    expect(recorder.preparations).toHaveLength(1);
    expect(recorder.preparations[0]?.url).toBe(PROJECT_PREPARE_PATH);
    expect(recorder.preparations[0]?.body).toMatchObject({
      plan_id: PLAN_ID,
      plan_version: 2,
      objective_id: PROJECT_OBJECTIVE_ID,
    });
    expect(recorder.lessons.map((request) => request.url)).toEqual([PROJECT_LESSONS_PATH]);
    expect(recorder.sessions[0]?.body).toMatchObject({ activity_id: PROJECT_ID });

    // The lesson and rubric are the named activity's, not the recommendation's.
    expect(screen.queryByRole("alert")).toBeNull();
    expect(detailsText()).toContain(PROJECT_RUBRIC_ID);
    expect(detailsText()).toContain(PROJECT_RUBRIC_VERSION);
    expect(detailsText()).not.toContain(RUBRIC.id);
    expect(regionText(RUBRIC_REGION)).toContain("The project states the scope it covers");
    expect(screen.queryByRole("status", { name: "This activity has no assessed lesson" })).toBeNull();
  });

  it("opens the named activity when the runtime recommends nothing", async () => {
    // The report recommends nothing at this watermark, and the link still names a scheduled one.
    const recorder = serve({ progress: () => ok(EMPTY_REPORT) });
    renderPage(launchSearch(ACTIVITY_ID, 2));
    await waitForReady();

    // The null recommendation is not this page's state: all five steps ran for the named activity.
    expect(recorder.progress).toHaveLength(1);
    expect(recorder.activityReads).toHaveLength(1);
    expect(recorder.preparations.map((request) => request.url)).toEqual([PREPARE_PATH]);
    expect(recorder.lessons.map((request) => request.url)).toEqual([LESSONS_PATH]);
    expect(recorder.sessions[0]?.body).toMatchObject({ activity_id: ACTIVITY_ID });
    expect(detailsText()).toContain(RUBRIC.id);
    expect(screen.queryByText("No activity is recommended")).toBeNull();
  });

  it("refuses a stale plan version without preparing a pack or starting a session", async () => {
    const recorder = serve();
    renderPage(launchSearch(ACTIVITY_ID, 3));

    const region = await screen.findByRole("status", { name: "This link is out of date" });
    const text = normalised(region.textContent);
    expect(text).toContain("Your approved plan changed after this link was made.");
    expect(text).toContain("plan version 3");
    expect(text).toContain("version 2");
    expect(text).toContain(ACTIVITY_ID);
    // The current document publishes that id, so the read's own title is stated beside it.
    expect(text).toContain(EXERCISE_TITLE);
    expect(
      within(region).getByRole("button", { name: "Open the current recommendation" }),
    ).not.toBeNull();
    expect(
      within(region).getByRole("link", { name: "Open your plan" }).getAttribute("href"),
    ).toBe("/app/journey/plan");

    // Only the two authorised reads happened: no pack, lesson or session was requested.
    expect(recorder.progress).toHaveLength(1);
    expect(recorder.activityReads).toHaveLength(1);
    expect(recorder.preparations).toHaveLength(0);
    expect(recorder.lessons).toHaveLength(0);
    expect(recorder.sessions).toHaveLength(0);
    expect(screen.queryByRole("region", { name: "Lesson" })).toBeNull();
  });

  it("refuses an activity the approved plan does not schedule without any write", async () => {
    const recorder = serve();
    renderPage(launchSearch(ABSENT_ID, 2));

    const region = await screen.findByRole("status", {
      name: "This activity is not in your approved plan",
    });
    const text = normalised(region.textContent);
    expect(text).toContain("schedules no activity with the stored reference");
    expect(text).toContain(ABSENT_ID);
    expect(text).toContain("version 2");
    expect(
      within(region).getByRole("button", { name: "Open the current recommendation" }),
    ).not.toBeNull();
    expect(
      within(region).getByRole("button", { name: "Choose another activity" }),
    ).not.toBeNull();
    expect(
      within(region).getByRole("link", { name: "Open your path" }).getAttribute("href"),
    ).toBe("/app/journey/path");

    expect(recorder.preparations).toHaveLength(0);
    expect(recorder.lessons).toHaveLength(0);
    expect(recorder.sessions).toHaveLength(0);
    expect(screen.queryByRole("region", { name: "Lesson" })).toBeNull();
  });

  it("refuses a reading activity with no assessed lesson without any write", async () => {
    const recorder = serve({ activities: () => ok(planActivities(READING_FIRST_PLAN)) });
    renderPage(launchSearch(READING_ID, 2));

    const region = await screen.findByRole("status", {
      name: "This activity has no assessed lesson",
    });
    expect(normalised(region.textContent)).toContain(
      "This activity is a reading. Notebook has no assessed lesson for it.",
    );
    // The facts are the read's own values for the entry, rendered as stored references.
    expect(within(region).getByText(READING_TITLE)).not.toBeNull();
    expect(within(region).getByText(READING_ID)).not.toBeNull();
    expect(within(region).getByText("reading")).not.toBeNull();
    expect(within(region).getByText("20 minutes")).not.toBeNull();
    expect(
      within(region).getByRole("link", { name: "Open your path" }),
    ).not.toBeNull();
    expect(
      within(region).getByRole("button", { name: "Choose another activity" }),
    ).not.toBeNull();
    // No recommendation control: this refusal does not offer one.
    expect(
      within(region).queryByRole("button", { name: "Open the current recommendation" }),
    ).toBeNull();

    expect(recorder.preparations).toHaveLength(0);
    expect(recorder.lessons).toHaveLength(0);
    expect(recorder.sessions).toHaveLength(0);
    expect(screen.queryByRole("region", { name: "Lesson" })).toBeNull();
  });

  it("renders an incomplete link without sending any request and clears it on the action", async () => {
    const recorder = serve();
    const { router } = renderPage(`?activity=${encodeURIComponent(ACTIVITY_ID)}`);

    const region = await screen.findByRole("status", { name: "This link is incomplete" });
    expect(normalised(region.textContent)).toContain(
      "This link names an activity but no plan version",
    );
    expect(within(region).getByRole("link", { name: "Plan" }).getAttribute("href")).toBe(
      "/app/journey/plan",
    );

    // No bootstrap request of any kind was sent, and none of the three writes.
    expect(recorder.progress).toHaveLength(0);
    expect(recorder.activityReads).toHaveLength(0);
    expect(recorder.preparations).toHaveLength(0);
    expect(recorder.lessons).toHaveLength(0);
    expect(recorder.sessions).toHaveLength(0);
    expect(router.state.location.search).toBe(`?activity=${encodeURIComponent(ACTIVITY_ID)}`);

    // Act: the one action the region offers removes the whole query string.
    fireEvent.click(
      within(region).getByRole("button", { name: "Clear the link and open Notebook" }),
    );

    // Assert: the address is the bare pathname and the ordinary entry ran its chain.
    await waitForReady();
    expect(router.state.location.pathname).toBe(NOTEBOOK_ROUTE);
    expect(router.state.location.search).toBe("");
    expect(screen.queryByRole("status", { name: "This link is incomplete" })).toBeNull();
    expect(recorder.progress).toHaveLength(1);
    expect(recorder.preparations).toHaveLength(1);
    expect(detailsText()).toContain(RUBRIC.id);
  });

  it("writes a chosen activity into the address and re-runs the chain for it", async () => {
    const recorder = serve({
      progress: () => ok(readingReport()),
      activities: () => ok(planActivities(READING_FIRST_PLAN)),
    });
    const { router } = renderPage();
    await waitForReady();
    expect(router.state.location.search).toBe("");
    const readsBeforeChoice = recorder.activityReads.length;

    openPlanActivities();
    fireEvent.click(screen.getByRole("button", { name: `Open ${PROJECT_TITLE}` }));
    await waitFor(() =>
      expect(recorder.preparations.some((request) => request.url === PROJECT_PREPARE_PATH)).toBe(
        true,
      ),
    );
    await waitForReady();

    // The address names the chosen activity and the activities read's own plan version.
    expect(router.state.location.pathname).toBe(NOTEBOOK_ROUTE);
    expect(router.state.location.search).toBe(launchSearch(PROJECT_ID, 2));
    // The re-parse started a chain: the plan was read again for the new address, and the project's
    // own pack, lesson and session were requested after it.
    expect(recorder.activityReads.length).toBe(readsBeforeChoice + 1);
    expect(recorder.preparations.at(-1)?.url).toBe(PROJECT_PREPARE_PATH);
    expect(recorder.lessons.at(-1)?.url).toBe(PROJECT_LESSONS_PATH);
    expect(recorder.sessions.at(-1)?.body).toMatchObject({ activity_id: PROJECT_ID });
    expect(detailsText()).toContain(PROJECT_RUBRIC_ID);
  });

  it("retries the same named activity after a failed activities read", async () => {
    let reads = 0;
    const recorder = serve({
      activities: () => {
        reads += 1;
        return reads === 1
          ? jsonResponse(404, failureBody("NOT_FOUND", "The plan version is not available."))
          : ok(planActivities());
      },
    });
    const { router } = renderPage(launchSearch(ACTIVITY_ID, 2));

    const alert = await screen.findByRole("alert");
    expect(normalised(alert.textContent)).toContain("NOT_FOUND");
    expect(recorder.preparations).toHaveLength(0);
    expect(recorder.lessons).toHaveLength(0);
    expect(recorder.sessions).toHaveLength(0);
    // The intent stays in the address, so the retry names the same target.
    expect(router.state.location.search).toBe(launchSearch(ACTIVITY_ID, 2));

    fireEvent.click(screen.getByRole("button", { name: "Try the five steps again" }));

    await waitForReady();
    expect(recorder.activityReads).toHaveLength(2);
    expect(recorder.preparations.at(-1)?.url).toBe(PREPARE_PATH);
    expect(recorder.sessions.at(-1)?.body).toMatchObject({ activity_id: ACTIVITY_ID });
    expect(router.state.location.search).toBe(launchSearch(ACTIVITY_ID, 2));
  });

  it("withdraws a pending limited pack when the address names another activity", async () => {
    // The ordinary entry stops at a limited pack, so a confirmation is pending for the exercise.
    const recorder = serve({
      progress: () => ok(readingReport()),
      activities: () => ok(planActivities(READING_FIRST_PLAN)),
      prepare: () => ok(preparation("limited")),
    });
    renderPage();
    await screen.findByRole("status", { name: "A limited pack is ready" });
    expect(recorder.lessons).toHaveLength(0);

    // Act: the learner leaves the limited pack for another activity instead of confirming it.
    openPlanActivities();
    fireEvent.click(screen.getByRole("button", { name: `Open ${PROJECT_TITLE}` }));

    // Assert: the address's own chain ran, and the pending decision was not materialised for an
    // activity the learner had moved away from.
    await waitForReady();
    expect(recorder.preparations.map((request) => request.url)).toEqual([
      PREPARE_PATH,
      PROJECT_PREPARE_PATH,
    ]);
    expect(recorder.lessons.map((request) => request.url)).toEqual([PROJECT_LESSONS_PATH]);
    expect(recorder.sessions).toHaveLength(1);
    expect(recorder.sessions[0]?.body).toMatchObject({ activity_id: PROJECT_ID });
    expect(detailsText()).toContain(PROJECT_RUBRIC_ID);
  });

  it("keeps the ordinary entry and its no-next-action and no-assessable states unchanged", async () => {
    // 1. The ordinary entry teaches by the rule and writes no address of its own.
    const ordinary = serve();
    const first = renderPage();
    await waitForReady();
    expect(ordinary.activityReads).toHaveLength(1);
    expect(ordinary.preparations.map((request) => request.url)).toEqual([PREPARE_PATH]);
    expect(detailsText()).toContain(RUBRIC.id);
    expect(first.router.state.location.search).toBe("");
    first.unmount();

    // 2. A null recommendation is still announced before the activities read.
    const noRecommendation = serve({ progress: () => ok(EMPTY_REPORT) });
    const second = renderPage();
    await screen.findByText("No activity is recommended");
    expect(noRecommendation.activityReads).toHaveLength(0);
    expect(noRecommendation.preparations).toHaveLength(0);
    expect(second.router.state.location.search).toBe("");
    second.unmount();

    // 3. A plan with no assessable activity is still announced before any pack is prepared.
    const noAssessable = serve({
      progress: () => ok(readingReport()),
      activities: () => ok(planActivities([readingActivity()])),
    });
    renderPage();
    await screen.findByRole("region", { name: "No assessed activity in this plan" });
    expect(noAssessable.activityReads).toHaveLength(1);
    expect(noAssessable.preparations).toHaveLength(0);
    expect(noAssessable.lessons).toHaveLength(0);
    expect(noAssessable.sessions).toHaveLength(0);
  });
});
