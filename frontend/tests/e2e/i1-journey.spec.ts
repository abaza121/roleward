import AxeBuilder from "@axe-core/playwright";
import { expect, test as base } from "@playwright/test";
import type { ConsoleMessage, Locator, Page, Route } from "@playwright/test";
import type { components, operations } from "../../src/api/generated";

/**
 * The one Node global this suite needs, declared here as the browser build's `tsconfig` types do
 * not include Node's ambient declarations.
 *
 * Playwright runs the test in Node, where `Buffer` exists; `playwright.config.ts` declares the one
 * environment value it reads for the same reason rather than widening the application's types. The
 * returned value is a real `Buffer` at runtime, which is what Playwright's file payload requires.
 */
declare const Buffer: { from(input: string): Uint8Array };

/**
 * Browser journey of the I1 review: intake, both analyses, the gap read, the requirements proof,
 * a correction, a reload, stale-version recovery, keyboard operation, a mobile viewport and axe.
 *
 * Every response is stubbed at the HTTP boundary and built from the generated contract, so the run
 * needs no backend, database or provider and still exercises the page through `src/api/client.ts`,
 * `src/api/i1Inputs.ts` and `src/api/i1Analysis.ts` — including their envelope narrowing. The
 * synthetic posting, experience text, identifiers, hashes and claim text describe an invented
 * practice project; no value is a real advert, CV, person, credential or provider output.
 *
 * Three rules hold for every test.
 *
 * **The console is part of the contract.** A console error that is not one of the refusals this
 * suite deliberately provokes, an uncaught page error or a failed module load fails the test, so a
 * React warning is never read past.
 *
 * **Nothing is stored.** Every assertion about a draft, a decision or the session checks that it
 * lives in React state only: the browser's storage is empty and the address carries no identifier
 * or draft the flow did not legitimately produce.
 *
 * **The refusals are provoked, not routed around.** The stale decision, the refused job locator,
 * the refused PDF and the failed start are answered by the stubs with the envelopes the contract
 * publishes, so the page's recovery states are what the browser actually renders.
 */

/** Component schemas the generated contract publishes, read as one alias. */
type Schemas = components["schemas"];

/** Success document of one requirements read. */
type RequirementsEnvelope =
  operations["readJourneyAnalysisRequirements"]["responses"][200]["content"]["application/json"];

/** Success document of one gap result read. */
type GapsEnvelope =
  operations["readJourneyAnalysisGaps"]["responses"][200]["content"]["application/json"];

/** Success document of one analysis start. */
type StartEnvelope =
  operations["startJourneyAnalysis"]["responses"][201]["content"]["application/json"];

/** Success document of one run status read. */
type StatusEnvelope =
  operations["readJourneyAnalysisStatus"]["responses"][200]["content"]["application/json"];

/** Success document of one input list read. */
type InputListEnvelope =
  operations["listJourneyInputs"]["responses"][200]["content"]["application/json"];

/** Success document of one stored input. */
type SavedInputEnvelope =
  operations["createJourneyInput"]["responses"][201]["content"]["application/json"];

/** Success document of one saved-review read. */
type ReviewReadEnvelope =
  operations["readJourneyGapReview"]["responses"][200]["content"]["application/json"];

/** Success document of one committed decision. */
type ReviewEnvelope =
  operations["reviewJourneyGap"]["responses"][200]["content"]["application/json"];

/** One persisted run document, as the status route publishes it. */
type RunStatus = Schemas["AnalysisRunStatusDocument"];

/** One gap finding, as the gap analysis publishes it. */
type GapFinding = Schemas["GapFindingDocument"];

/** One stored input's metadata, as the list route publishes it. */
type InputSummary = Schemas["InputSummaryResult"];

/** One JSON object parsed from a request body, before any member is trusted. */
type JsonObject = Record<string, unknown>;

/** A success envelope: the discriminant every operation route answers with. */
type Success<T> = { schema_version: 1; status: "complete"; result: T };

/** The session view the stubbed auth routes answer with; the token is a synthetic placeholder. */
const SESSION: Schemas["SessionResult"] = {
  schema_version: 1,
  owner_id: "owner:01a24276-7600-71e9-a083-f932b7e2d623",
  email: "learner@example.test",
  csrf_token: "csrf-synthetic-token",
  expires_at: "2026-12-11T09:30:00Z",
};

/** Address the sign-in form is filled with; the reserved `.test` domain keeps it synthetic. */
const EMAIL = "learner@example.test";

/** Password the sign-in form is filled with; it satisfies the documented policy. */
const PASSWORD = "synthetic passphrase 12";

/** The `/api/v1/meta` document, shaped as the route publishes it (no envelope). */
const META: Schemas["MetaResponse"] = {
  schema_version: 1,
  build_id: "roleward/e2e",
  mode: "fixture",
  environment: "dev",
  feature_flags: {
    schema_version: 1,
    dev_fixtures: true,
    live_provider: false,
    streaming_chat: false,
  },
  contract: { schema_version: 1, contract_schema_version: 1, exported_models: [] },
  policies: {
    schema_version: 1,
    evidence_policy_version: "evidence-policy-v1",
    source_policy_version: "source-policy-v1",
  },
  prompts: { schema_version: 1, prompt_manifest_version: 1 },
};

/** Journey identifier every journey stub serves. */
const JOURNEY_ID = "journey:01a24276-7600-71e9-a083-f932b7e2d623";

/** Path of that journey below the versioned API, decoded once by the dispatcher. */
const JOURNEY_PATH = `/api/v1/journeys/${JOURNEY_ID}`;

/**
 * The additive analysis-operation collection, which the build these stubs serve predates.
 *
 * The client probes this route once when the goal page mounts and starts a durable job through it;
 * a build that predates the additive routes answers both with the contract's own scoped `404`, which
 * is exactly what makes the client fall back to the legacy synchronous analysis path.
 */
const OPERATIONS_PATH = `${JOURNEY_PATH}/analysis-operations`;

/** The account's one journey, as the list route reports it. */
const JOURNEY_SUMMARY: Schemas["JourneySummaryResult"] = {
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

/** The same journey as the detail route reports it, which the journey page resumes. */
const JOURNEY_DETAIL: Schemas["JourneyDetailResult"] = {
  schema_version: 1,
  journey_id: JOURNEY_ID,
  title: "Career transition",
  status: "active",
  hours_per_week: 4,
  final_week_capacity_minutes: null,
  constraints: {
    schema_version: 1,
    mode: "career_transition",
    starts_on: "2026-12-04",
    duration_weeks: 6,
    target_date: null,
    week_capacity_minutes: [240, 240, 240, 240, 240, 240],
    total_cap_minutes: null,
  },
  updated_at: "2026-12-04T10:14:00Z",
  version: 1,
};

/**
 * The goal the suite's journey states, read by the journey page's `Start learning` card.
 *
 * The card enables its one action for a role goal only, so this journey states a role goal with no
 * target. The card's own decisions per goal kind belong to its component test.
 */
const ROLE_GOAL: Schemas["Goal"] = {
  schema_version: 1,
  type: "role",
  title: "Backend service engineer",
  outcome: "Design, ship and operate one documented HTTP service.",
  job_snapshot_ref: null,
  template_slug: null,
  template_version: null,
  graph_version: "knowledge-graph/v1",
  version: 1,
  targets: [],
};

/** Snapshot identifier the stubbed job save commits. */
const JOB_INPUT_ID = "source:0190f3a0-1000-7000-8000-abcdefabcdef";

/** Snapshot identifier the stubbed experience save commits. */
const CANDIDATE_INPUT_ID = "source:0190f3a0-2000-7000-8000-abcdefabcdef";

/** Run identifier the job start receipt names. */
const JOB_RUN_ID = "run:0190f3a0-3000-7000-8000-abcdefabcdef";

/** Run identifier the candidate start receipt names. */
const CANDIDATE_RUN_ID = "run:0190f3a0-4000-7000-8000-abcdefabcdef";

/** Run identifier the gap start receipt names. */
const GAPS_RUN_ID = "run:0190f3a0-5000-7000-8000-abcdefabcdef";

/** Requirement record the gap findings pin. */
const REQUIREMENT_ID = "requirement:0190f3a0-6000-7000-8000-abcdefabcdef";

/** Skill the posted requirement maps to. */
const DOCUMENTED_SKILL_ID = "skill:test-automation";

/** Related ability the transfer hypothesis starts from. */
const RELATED_SKILL_ID = "skill:game-networking";

/** Skill the inferred transfer is made about. */
const TRANSFER_SKILL_ID = "skill:distributed-systems";

/** Skill only the learner's own statement mentions. */
const SELF_SKILL_ID = "skill:sql-tuning";

/** Skill no claim and no stored source mentions. */
const UNKNOWN_SKILL_ID = "skill:kubernetes-operations";

/** Claim behind the documented finding, pinned at version 2. */
const DOCUMENTED_CLAIM_ID = "claim:0190f3a0-7000-7000-8000-abcdefabcdef";

/** The learner's own claim behind the self-reported finding, pinned at version 2. */
const SELF_CLAIM_ID = "claim:0190f3a0-a000-7000-8000-abcdefabcdef";

/** `gap:<uuid7>` record the documented finding minted. */
const DOCUMENTED_GAP_ID = "gap:0190f3a0-8000-7000-8000-abcdefabcdef";

/** `gap:<uuid7>` record the transfer hypothesis minted. */
const TRANSFER_GAP_ID = "gap:0190f3a0-8100-7000-8000-abcdefabcdef";

/** `gap:<uuid7>` record the self-reported finding minted. */
const SELF_GAP_ID = "gap:0190f3a0-9000-7000-8000-abcdefabcdef";

/** `gap:<uuid7>` record the unknown finding minted. */
const UNKNOWN_GAP_ID = "gap:0190f3a0-9100-7000-8000-abcdefabcdef";

/** Synthetic job advert the intake page saves and the requirements document quotes. */
const JOB_POSTING = [
  "Synthetic posting for a practice role that exists only in these tests.",
  "You will build deterministic fixtures for every browser check, and review each span.",
  "Familiarity with synthetic evidence is desirable but not stated as required.",
].join("\n");

/** Exact phrase inside the posting that the stubbed requirement quotes as its source span. */
const SPAN_QUOTE = "deterministic fixtures for every browser check";

/** Synthetic experience text the intake page saves. */
const EXPERIENCE_TEXT = [
  "Synthetic experience: I built a fixture pipeline for a practice project and wrote its checks.",
  "I also owned the networking layer of a practice game.",
  "I claim no production experience.",
].join("\n");

/** Exact phrase inside the experience text that the documented finding quotes. */
const EXPERIENCE_QUOTE = "built a fixture pipeline for a practice project";

/** Address the refused job locator stub answers NOT_FOUND for. */
const REFUSED_URL = "https://jobs.example.test/synthetic-advert";

/** Message the stubbed stale decision reports; the form must render its text and both versions. */
const STALE_MESSAGE = "The saved review moved on from the version this decision was stated against.";

/** UUID shape a replay key must have; the server accepts any URL-safe identifier of that length. */
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** Run identifiers indexed by the analysis kind each start receipt names. */
const RUN_IDS: Readonly<Record<Schemas["AnalysisKind"], string>> = {
  job: JOB_RUN_ID,
  candidate: CANDIDATE_RUN_ID,
  gaps: GAPS_RUN_ID,
};

/** Registered operation name each run belongs to, as a status read reports it. */
const RUN_OPERATIONS: Readonly<Record<string, string>> = {
  [JOB_RUN_ID]: "analyse_job",
  [CANDIDATE_RUN_ID]: "analyse_candidate",
  [GAPS_RUN_ID]: "analyse_gaps",
};

/**
 * Reports whether a value is a non-null JSON object.
 * @param value Parsed request body or response document, still untrusted.
 * @returns True when members may be read from the value.
 */
function isRecord(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Wraps a typed payload in the success envelope every operation route answers with.
 * @param result Payload the route documents for its success response.
 * @returns The enveloped document.
 */
function success<T>(result: T): Success<T> {
  return { schema_version: 1, status: "complete", result };
}

/**
 * Builds the shared failure envelope one documented refusal is answered with.
 * @param code Closed error code the route publishes for the refusal.
 * @param message Safe message the server publishes; rendered as text and never as markup.
 * @param details Allowlisted structured facts, empty when the refusal carries none.
 * @param retryable Whether another attempt may succeed.
 * @returns The failure envelope document.
 */
function failure(
  code: Schemas["ErrorCode"],
  message: string,
  details: Schemas["OperationFailure"]["details"] = {},
  retryable = false,
): { schema_version: 1; status: "failed"; result: Schemas["OperationFailure"] } {
  return {
    schema_version: 1,
    status: "failed",
    result: { schema_version: 1, code, message, details, retryable },
  };
}

/**
 * Reads the offset of one synthetic quote inside a synthetic text.
 *
 * The test asserts the rendered span against `slice(start, end)` of the same text, so a wrong
 * offset in the stub fails instead of being quoted as if it were evidence.
 * @param text Stored synthetic text.
 * @param quote Exact phrase the analysis quotes from it.
 * @returns The inclusive start offset of the phrase.
 */
function offsetOf(text: string, quote: string): number {
  const offset = text.indexOf(quote);
  if (offset < 0) {
    throw new Error("the synthetic quote is not part of the synthetic text");
  }
  return offset;
}

/** Inclusive start offset of the quoted posting phrase. */
const SPAN_START = offsetOf(JOB_POSTING, SPAN_QUOTE);

/** Exclusive end offset of the quoted posting phrase. */
const SPAN_END = SPAN_START + SPAN_QUOTE.length;

/**
 * Reads one string member of a parsed request body, refusing anything else.
 * @param body Parsed request body.
 * @param key Member name the stub reads.
 * @returns The string member.
 */
function stringOf(body: JsonObject, key: string): string {
  const value = body[key];
  if (typeof value !== "string") {
    throw new Error(`the request body member ${key} was not a string`);
  }
  return value;
}

/**
 * Reads one integer version member of a parsed decision body, refusing anything else.
 * @param body Parsed decision body.
 * @param key Member name the stub reads.
 * @returns The version the decision asserted.
 */
function versionOf(body: JsonObject, key: string): number {
  const value = body[key];
  if (typeof value !== "number" || !Number.isInteger(value) || value < 1) {
    throw new Error(`the request body member ${key} was not a record version`);
  }
  return value;
}

/**
 * Reads the nullable profile version a decision asserted.
 * @param body Parsed decision body.
 * @returns The asserted profile version, or null when the decision asserted none.
 */
function profileVersionOf(body: JsonObject): number | null {
  const value = body.expected_profile_version;
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value !== "number" || !Number.isInteger(value) || value < 1) {
    throw new Error("the request body member expected_profile_version was not a record version");
  }
  return value;
}

/**
 * Builds one saved input's metadata, as the list route reports it.
 * @param overrides Members to replace in the default entry.
 * @returns The metadata entry.
 */
function inputSummary(overrides: Partial<InputSummary> = {}): InputSummary {
  return {
    schema_version: 1,
    input_id: JOB_INPUT_ID,
    kind: "job_text",
    title: "Pasted job advert",
    applicability: "the job this journey targets",
    content_hash: "1".repeat(64),
    byte_count: 96,
    created_at: "2026-12-05T09:00:00Z",
    version: 1,
    visibility: "journey_private",
    publisher: null,
    ...overrides,
  };
}

/**
 * Builds the saved job advert entry the review reads.
 * @returns The job input metadata.
 */
function jobInput(): InputSummary {
  return inputSummary();
}

/**
 * Builds the saved experience entry the review reads.
 * @returns The candidate input metadata.
 */
function candidateInput(): InputSummary {
  return inputSummary({
    input_id: CANDIDATE_INPUT_ID,
    kind: "candidate_text",
    title: "Pasted experience",
    applicability: "the learner's own experience for this journey",
    content_hash: "2".repeat(64),
    byte_count: 84,
  });
}

/**
 * Builds the committed requirements document the detail route publishes.
 *
 * The first requirement is a quotation with one verified passage whose offsets address the exact
 * phrase in the synthetic posting; the second is an inferred topic with no passage, so the panel's
 * two basis labels and its absent-evidence state are both exercised.
 * @returns The job analysis result.
 */
function requirementsDocument(): Schemas["AnalyseJobResult"] {
  return {
    schema_version: 1,
    analysis_run_id: JOB_RUN_ID,
    source_id: JOB_INPUT_ID,
    source_version: 1,
    content_hash: "3".repeat(64),
    policy_version: "analysis-policy-v2",
    prompt_version: "analyse-job/v2",
    model: "scripted-fixture",
    output_schema_name: "analyse-job",
    output_schema_version: 2,
    repairs: 0,
    usage: { schema_version: 1, unknown: true },
    unknowns: ["The posting does not state the expected depth."],
    replayed: false,
    duration_ms: 12,
    requirements: [
      {
        schema_version: 1,
        logical_key: "synthetic-requirement-1",
        text: "Build deterministic fixtures for every browser check.",
        priority: "essential",
        basis: "explicit",
        basis_note: null,
        uncertainty: null,
        spans: [
          {
            schema_version: 1,
            snapshot_id: JOB_INPUT_ID,
            start: SPAN_START,
            end: SPAN_END,
            excerpt: SPAN_QUOTE,
          },
        ],
      },
      {
        schema_version: 1,
        logical_key: "synthetic-requirement-2",
        text: "Review test evidence before publishing a result.",
        priority: "desirable",
        basis: "inferred",
        basis_note: "Inferred from the posting's review step.",
        uncertainty: null,
        spans: [],
      },
    ],
  };
}

/**
 * Builds the one passage the documented finding quotes from the saved experience.
 * @returns The verified source span.
 */
function experienceSpan(): Schemas["SpanDocument"] {
  const start = offsetOf(EXPERIENCE_TEXT, EXPERIENCE_QUOTE);
  return {
    schema_version: 1,
    snapshot_id: CANDIDATE_INPUT_ID,
    start,
    end: start + EXPERIENCE_QUOTE.length,
    excerpt: EXPERIENCE_QUOTE,
  };
}

/**
 * Builds the four findings of the frozen scenario: one per basis, each with its own identity.
 *
 * The documented row rests on a source-backed claim and quotes one passage; the transfer row is a
 * scoped hypothesis about a related ability; the self-reported row rests only on the learner's own
 * claim and is the row a correction can cite; the unknown row carries no claim, source or span.
 * @returns The findings, in the order the panel renders them.
 */
function gapFindings(): readonly GapFinding[] {
  return [
    {
      schema_version: 1,
      gap_id: DOCUMENTED_GAP_ID,
      gap_version: 1,
      requirement: { schema_version: 1, id: REQUIREMENT_ID, version: 2 },
      skill_id: DOCUMENTED_SKILL_ID,
      priority: "essential",
      depth: "working depth",
      classification: "supported",
      basis: "documented",
      rationale: "The saved experience states one fixture pipeline built for a practice project.",
      uncertainty: "The posting does not state the expected depth.",
      transfer_scope: null,
      mapping: {
        schema_version: 1,
        relation_type: "MAPS_TO_SKILL",
        from_id: REQUIREMENT_ID,
        to_id: DOCUMENTED_SKILL_ID,
      },
      claim_refs: [
        { schema_version: 1, id: DOCUMENTED_CLAIM_ID, version: 2, skill_id: DOCUMENTED_SKILL_ID },
      ],
      source_refs: [{ schema_version: 1, id: CANDIDATE_INPUT_ID, version: 1 }],
      evidence_refs: [],
      spans: [experienceSpan()],
      recommendation: {
        schema_version: 1,
        kind: "objective",
        text: "Practise one more fixture pipeline.",
      },
    },
    {
      schema_version: 1,
      gap_id: TRANSFER_GAP_ID,
      gap_version: 1,
      requirement: { schema_version: 1, id: REQUIREMENT_ID, version: 2 },
      skill_id: TRANSFER_SKILL_ID,
      priority: "desirable",
      depth: null,
      classification: "transferable_needs_validation",
      basis: "inferred_transfer",
      rationale:
        "The practice game's networking work is a related ability, so a transfer is hypothesised.",
      uncertainty: "The hypothesis needs validation and is not proof of competence.",
      transfer_scope:
        "Holds only for read and write conflict reasoning over shared state, not for deployment.",
      mapping: {
        schema_version: 1,
        relation_type: "TRANSFERABLE_TO",
        from_id: RELATED_SKILL_ID,
        to_id: TRANSFER_SKILL_ID,
      },
      claim_refs: [],
      source_refs: [],
      evidence_refs: [],
      spans: [],
      recommendation: {
        schema_version: 1,
        kind: "diagnostic",
        text: "Ask one question about conflict resolution.",
      },
    },
    {
      schema_version: 1,
      gap_id: SELF_GAP_ID,
      gap_version: 1,
      requirement: { schema_version: 1, id: REQUIREMENT_ID, version: 2 },
      skill_id: SELF_SKILL_ID,
      priority: "essential",
      depth: null,
      classification: "confirmed_learning_gap",
      basis: "self_reported",
      rationale: "Only the learner's own synthetic claim mentions this skill.",
      uncertainty: "No stored source states this, so the claim is not documentation.",
      transfer_scope: null,
      mapping: {
        schema_version: 1,
        relation_type: "MAPS_TO_SKILL",
        from_id: REQUIREMENT_ID,
        to_id: SELF_SKILL_ID,
      },
      claim_refs: [{ schema_version: 1, id: SELF_CLAIM_ID, version: 2, skill_id: SELF_SKILL_ID }],
      source_refs: [],
      evidence_refs: [],
      spans: [],
      recommendation: {
        schema_version: 1,
        kind: "diagnostic",
        text: "Ask one question about query plans.",
      },
    },
    {
      schema_version: 1,
      gap_id: UNKNOWN_GAP_ID,
      gap_version: 1,
      requirement: { schema_version: 1, id: REQUIREMENT_ID, version: 2 },
      skill_id: UNKNOWN_SKILL_ID,
      priority: "desirable",
      depth: null,
      classification: "unknown",
      basis: "unknown",
      rationale: "Nothing in the saved experience or its claims mentions this skill.",
      uncertainty: "A missing mention is unknown, not a confirmed gap.",
      transfer_scope: null,
      mapping: {
        schema_version: 1,
        relation_type: "MAPS_TO_SKILL",
        from_id: REQUIREMENT_ID,
        to_id: UNKNOWN_SKILL_ID,
      },
      claim_refs: [],
      source_refs: [],
      evidence_refs: [],
      spans: [],
      recommendation: {
        schema_version: 1,
        kind: "objective",
        text: "Plan one first step without assuming a gap.",
      },
    },
  ];
}

/**
 * Finds one finding by the gap record it minted.
 * @param gapId `gap:<uuid7>` identifier the gaps read published.
 * @returns The finding.
 */
function findingOf(gapId: string): GapFinding {
  const finding = gapFindings().find((candidate) => candidate.gap_id === gapId);
  if (finding === undefined) {
    throw new Error(`no synthetic finding was built for ${gapId}`);
  }
  return finding;
}

/**
 * Builds the committed gap document the gaps route publishes.
 * @returns The gap result with its four findings.
 */
function gapsDocument(): Schemas["AnalyseGapsResult"] {
  return {
    schema_version: 1,
    analysis_run_id: GAPS_RUN_ID,
    policy_version: "gap-policy-v2",
    findings: [...gapFindings()],
  };
}

/**
 * Builds the stored version-3 analysis document a saved-review read reports.
 * @param gapId `gap:<uuid7>` identifier of the analysis.
 * @returns The stored analysis at contract version 3.
 */
function gapAnalysisOf(gapId: string): Schemas["GapAnalysis"] {
  const finding = findingOf(gapId);
  return {
    schema_version: 3,
    id: finding.gap_id,
    requirement: finding.requirement,
    skill_id: finding.skill_id,
    objective_ids: [],
    classification: finding.classification,
    basis: finding.basis,
    rationale: finding.rationale,
    transfer_scope: finding.transfer_scope ?? null,
    mapping: finding.mapping,
    claim_refs: finding.claim_refs.map((claim) => ({
      schema_version: 1,
      id: claim.id,
      version: claim.version,
    })),
    source_refs: finding.source_refs.map((source) => ({
      schema_version: 1,
      id: source.id,
      version: source.version,
    })),
    review_status: "pending_review",
  };
}

/**
 * Builds one persisted run status document.
 * @param runId Run the document describes.
 * @param sourceId Snapshot the run pinned.
 * @param overrides Members to replace, for example a `needs_input` state.
 * @returns The typed status document.
 */
function statusDocument(
  runId: string,
  sourceId: string,
  overrides: Partial<RunStatus> = {},
): RunStatus {
  return {
    schema_version: 1,
    run_id: runId,
    operation: RUN_OPERATIONS[runId] ?? "analyse_job",
    status: "complete",
    inputs: [{ schema_version: 1, source_id: sourceId, version: 1 }],
    checkpoints: 3,
    stage: "result_ready",
    resumable: false,
    result_available: true,
    started_at: "2026-12-05T10:00:00Z",
    finished_at: "2026-12-05T10:00:01Z",
    ...overrides,
  };
}

/**
 * Builds the start envelope one analysis returns, naming the receipt its body asked for.
 * @param kind Analysis kind the start requested.
 * @param runId Run identifier the receipt names.
 * @param body Parsed start body the request carried.
 * @returns The start document.
 */
function startEnvelope(
  kind: Schemas["AnalysisKind"],
  runId: string,
  body: JsonObject,
): StartEnvelope {
  const receipt: Schemas["AnalysisStartReceipt"] =
    kind === "gaps"
      ? {
          schema_version: 1,
          replayed: false,
          job_run_id: stringOf(body, "job_run_id"),
          candidate_run_id: stringOf(body, "candidate_run_id"),
          source_id: null,
          source_version: null,
        }
      : {
          schema_version: 1,
          replayed: false,
          source_id: stringOf(body, "source_id"),
          source_version: 1,
          job_run_id: null,
          candidate_run_id: null,
        };
  return {
    schema_version: 1,
    status: "complete",
    operation: `analyse_${kind}`,
    run_id: runId,
    result: receipt,
  };
}

/**
 * One request the page sent, kept so a test can assert on the bytes that left the browser.
 */
type RecordedRequest = {
  /** Upper-case HTTP method. */
  readonly method: string;
  /** Decoded path below the API base. */
  readonly path: string;
  /** Headers the client sent, readable case-insensitively by lower-case key. */
  readonly headers: Record<string, string>;
  /** Parsed JSON body, or undefined for a request that carried none. */
  readonly body: JsonObject | undefined;
};

/** The one identity a committed decision gave a saved review. */
type CommittedReview = {
  /** Analysis version the commit assigned. */
  readonly analysisVersion: number;
  /** Profile version the commit assigned. */
  readonly profileVersion: number;
  /** Reviewed profile identifier the decision named. */
  readonly profileId: string;
};

/** The in-memory server every test talks to; each test mutates the state it needs. */
type JourneyServer = {
  /** Whether the session route answers with a session or with the documented 401. */
  signedIn: boolean;
  /** Inputs the journey holds, in the order the list route reports them. */
  inputs: InputSummary[];
  /** Routes a request reached that no stub describes, asserted empty after every test. */
  unexpected: string[];
  /** Saves the intake page sent, in order. */
  saves: RecordedRequest[];
  /** Starts the review page sent, in order. */
  starts: RecordedRequest[];
  /** Decisions the form sent, in order. */
  decisions: RecordedRequest[];
  /** Saved-review reads, in order, with the `version` query the read carried. */
  reviewReads: string[];
  /** Whether the job run finishes or stops needing input. */
  jobOutcome: "complete" | "needs_input";
  /** Whether the next start fails with a retryable refusal. */
  startFailure: boolean;
  /** Whether the first decision is answered with `409 STALE_VERSION`. */
  staleDecision: boolean;
  /** Record version the next saved-review read reports. */
  reviewVersion: number;
  /** Reviewed profile the next saved-review read reports, or null before a first commit. */
  reviewedProfile: CommittedReview | null;
};

/**
 * Builds the state every test starts from: an anonymous visitor and a journey with no inputs.
 * @returns The server state.
 */
function createServer(): JourneyServer {
  return {
    signedIn: false,
    inputs: [],
    unexpected: [],
    saves: [],
    starts: [],
    decisions: [],
    reviewReads: [],
    jobOutcome: "complete",
    startFailure: false,
    staleDecision: false,
    reviewVersion: 1,
    reviewedProfile: null,
  };
}

/**
 * Reads the decoded path of one stubbed request.
 *
 * Decoding the whole path is safe here because no synthetic identifier contains an encoded slash;
 * it keeps the journey identifier's `journey:` prefix comparable in one form on both sides.
 * @param route The intercepted request.
 * @returns The decoded path, for example `/api/v1/journeys/journey:.../inputs`.
 */
function pathOf(route: Route): string {
  return decodeURIComponent(new URL(route.request().url()).pathname);
}

/**
 * Records one request for the assertions that read it.
 * @param method Upper-case HTTP method.
 * @param path Decoded request path.
 * @param route The intercepted request.
 * @param body Parsed JSON body, or undefined for a request that carried none.
 * @returns The recorded request.
 */
function recordRequest(
  method: string,
  path: string,
  route: Route,
  body: JsonObject | undefined,
): RecordedRequest {
  return { method, path, headers: route.request().headers(), body };
}

/**
 * Parses one JSON request body and refuses anything that is not an object.
 * @param route The intercepted request.
 * @returns The parsed body.
 */
function jsonBodyOf(route: Route): JsonObject {
  const body: unknown = route.request().postDataJSON();
  if (!isRecord(body)) {
    throw new Error("the recorded request body was not a JSON object");
  }
  return body;
}

/**
 * Builds the committed snapshot the save route answers with.
 * @param input The metadata entry the save committed.
 * @returns The committed source document.
 */
function savedSource(input: InputSummary): Schemas["IngestedSourceResult"] {
  return {
    schema_version: 1,
    source_id: input.input_id,
    version: input.version,
    kind: input.kind,
    title: input.title,
    locator: `paste:${input.input_id}`,
    applicability: input.applicability,
    content_hash: input.content_hash,
    byte_count: input.byte_count,
    created_at: input.created_at,
    replayed: false,
  };
}

/**
 * Builds the metadata one save commits from the body the intake page sent.
 * @param body Parsed save body.
 * @returns The metadata entry, with the identifier the kind owns.
 */
function inputFromSave(body: JsonObject): InputSummary {
  const kind = stringOf(body, "kind");
  const text = typeof body.text === "string" ? body.text : "";
  const isJob = kind === "job_text";
  return inputSummary({
    input_id: isJob ? JOB_INPUT_ID : CANDIDATE_INPUT_ID,
    kind,
    title: stringOf(body, "title"),
    applicability: stringOf(body, "applicability"),
    content_hash: (isJob ? "1" : "2").repeat(64),
    byte_count: text.length,
  });
}

/**
 * Answers one input save with the document the route publishes.
 * @param route The intercepted request.
 * @param server State the save extends.
 */
async function saveInput(route: Route, server: JourneyServer): Promise<void> {
  const body = jsonBodyOf(route);
  const path = pathOf(route);
  server.saves.push(recordRequest("POST", path, route, body));
  if (typeof body.url === "string") {
    // The locator path: this build has no copy of that address, which is the refusal the intake
    // page offers paste for. Nothing is stored.
    await route.fulfill({
      status: 404,
      json: failure("NOT_FOUND", "This build has no copy of that address."),
    });
    return;
  }
  const input = inputFromSave(body);
  server.inputs = [...server.inputs, input];
  const envelope: SavedInputEnvelope = {
    schema_version: 1,
    status: "complete",
    operation: "ingest_source",
    run_id: `run:${input.input_id}`,
    result: savedSource(input),
  };
  await route.fulfill({ status: 201, json: envelope });
}

/**
 * Answers one analysis start, one run status read or one result read.
 * @param route The intercepted request.
 * @param server State the start or read concerns.
 * @param path Decoded request path.
 * @returns True when the route was answered.
 */
async function answerAnalysis(route: Route, server: JourneyServer, path: string): Promise<boolean> {
  const method = route.request().method();
  if (path === `${JOURNEY_PATH}/analyses` && method === "POST") {
    const body = jsonBodyOf(route);
    server.starts.push(recordRequest(method, path, route, body));
    if (server.startFailure) {
      server.startFailure = false;
      await route.fulfill({
        status: 503,
        json: failure("SOURCE_UNAVAILABLE", "The analysis source is unavailable.", {}, true),
      });
      return true;
    }
    const kind = stringOf(body, "kind");
    if (kind !== "job" && kind !== "candidate" && kind !== "gaps") {
      throw new Error(`the start body carried an unknown analysis kind: ${kind}`);
    }
    await route.fulfill({ status: 201, json: startEnvelope(kind, RUN_IDS[kind], body) });
    return true;
  }
  const prefix = `${JOURNEY_PATH}/analyses/`;
  if (method !== "GET" || !path.startsWith(prefix)) {
    return false;
  }
  const [runId, detail] = path.slice(prefix.length).split("/");
  if (runId === undefined || detail === undefined) {
    return false;
  }
  if (detail === "status") {
    const needsInput = runId === JOB_RUN_ID && server.jobOutcome === "needs_input";
    const status = needsInput
      ? statusDocument(runId, JOB_INPUT_ID, {
          status: "needs_input",
          stage: "inputs_pinned",
          checkpoints: 1,
          resumable: true,
          result_available: false,
          finished_at: null,
        })
      : statusDocument(runId, runId === CANDIDATE_RUN_ID ? CANDIDATE_INPUT_ID : JOB_INPUT_ID);
    const envelope: StatusEnvelope = { schema_version: 1, status: "complete", result: status };
    await route.fulfill({ json: envelope });
    return true;
  }
  if (detail === "requirements") {
    const envelope: RequirementsEnvelope = {
      schema_version: 1,
      status: "complete",
      result: requirementsDocument(),
    };
    await route.fulfill({ json: envelope });
    return true;
  }
  if (detail === "gaps") {
    const envelope: GapsEnvelope = {
      schema_version: 1,
      status: "complete",
      result: gapsDocument(),
    };
    await route.fulfill({ json: envelope });
    return true;
  }
  return false;
}

/**
 * Answers one saved-review read with the version and profile the server currently holds.
 * @param route The intercepted request.
 * @param server State the read concerns.
 * @param gapId `gap:<uuid7>` identifier from the path.
 */
async function answerReviewRead(route: Route, server: JourneyServer, gapId: string): Promise<void> {
  const version = new URL(route.request().url()).searchParams.get("version") ?? "current";
  server.reviewReads.push(`${gapId}@${version}`);
  const reviewed = server.reviewedProfile;
  const envelope: ReviewReadEnvelope = {
    schema_version: 1,
    status: "complete",
    result: {
      schema_version: 1,
      gap_id: gapId,
      version: server.reviewVersion,
      is_current: true,
      profile:
        reviewed === null
          ? null
          : {
              schema_version: 1,
              profile_id: reviewed.profileId,
              profile_version: reviewed.profileVersion,
            },
      analysis: gapAnalysisOf(gapId),
    },
  };
  await route.fulfill({ json: envelope });
}

/**
 * Builds the committed review document one decision returns.
 * @param body Parsed decision body.
 * @param committed The versions and profile identity the commit assigned.
 * @returns The committed result document.
 */
function reviewedResult(body: JsonObject, committed: CommittedReview): ReviewEnvelope {
  const gapId = stringOf(body, "gap_id");
  const intent = stringOf(body, "intent");
  if (intent !== "confirm" && intent !== "correct" && intent !== "remove") {
    throw new Error(`the decision body carried an unknown intent: ${intent}`);
  }
  const note = stringOf(body, "note");
  const correctedAt = stringOf(body, "corrected_at");
  return {
    schema_version: 1,
    status: "complete",
    operation: "review_analysis",
    run_id: `review:${gapId}`,
    result: {
      schema_version: 1,
      policy_version: "gap-review-policy-v1",
      run_id: `review:${gapId}`,
      intent,
      analysis: { ...gapAnalysisOf(gapId), review_status: "accepted" },
      analysis_version: committed.analysisVersion,
      profile: {
        schema_version: 1,
        id: committed.profileId,
        version: committed.profileVersion,
        source_ids: [CANDIDATE_INPUT_ID],
        claimed_skill_ids: [],
        experiences: [],
        corrections: [
          { schema_version: 1, kind: intent, note, target_id: gapId, corrected_at: correctedAt },
        ],
        reviewed_at: correctedAt,
      },
      profile_version: committed.profileVersion,
      correction: {
        schema_version: 1,
        kind: intent,
        note,
        target_id: gapId,
        corrected_at: correctedAt,
      },
      changed_input_refs: [
        { schema_version: 1, record_id: gapId, record_type: "gap", version: committed.analysisVersion },
        {
          schema_version: 1,
          record_id: committed.profileId,
          record_type: "profile",
          version: committed.profileVersion,
        },
      ],
      replayed: false,
    },
  };
}

/**
 * Answers one decision: a replay-safe commit, or the stale refusal the test asked for.
 * @param route The intercepted request.
 * @param server State the decision concerns.
 * @param path Decoded request path.
 */
async function answerDecision(route: Route, server: JourneyServer, path: string): Promise<void> {
  const body = jsonBodyOf(route);
  server.decisions.push(recordRequest("PUT", path, route, body));
  const expected = versionOf(body, "expected_version");
  if (server.staleDecision) {
    // The store moved on between the read and the send, which is exactly the state the form must
    // explain without writing anything.
    server.staleDecision = false;
    server.reviewVersion = expected + 1;
    await route.fulfill({
      status: 409,
      json: failure("STALE_VERSION", STALE_MESSAGE, {
        expected_version: expected,
        actual_version: expected + 1,
      }),
    });
    return;
  }
  const assertedProfile = profileVersionOf(body);
  const committed: CommittedReview = {
    analysisVersion: expected + 1,
    profileVersion: (assertedProfile ?? 0) + 1,
    profileId: stringOf(body, "profile_id"),
  };
  server.reviewVersion = committed.analysisVersion;
  server.reviewedProfile = committed;
  await route.fulfill({ json: reviewedResult(body, committed) });
}

/**
 * Answers one request from the journey, intake, analysis and review routes.
 *
 * Every response is the document the generated contract publishes, so the page's own transport
 * narrows a real envelope rather than a hand-built shape. A route no stub describes is recorded and
 * answered with the documented `NOT_FOUND` envelope; the fixture asserts the record is empty.
 * @param route The intercepted request.
 * @param server The in-memory server for this test.
 */
async function dispatch(route: Route, server: JourneyServer): Promise<void> {
  const method = route.request().method();
  const path = pathOf(route);
  if (method === "GET" && path === "/api/v1/meta") {
    await route.fulfill({ json: META });
    return;
  }
  if (method === "GET" && path === "/api/v1/auth/session") {
    await route.fulfill(
      server.signedIn
        ? { json: success(SESSION) }
        : { status: 401, json: failure("UNAUTHENTICATED", "Authentication is required.") },
    );
    return;
  }
  if (method === "POST" && path === "/api/v1/auth/login") {
    server.signedIn = true;
    await route.fulfill({ json: success(SESSION) });
    return;
  }
  if (method === "GET" && path === "/api/v1/journeys") {
    await route.fulfill({
      json: success({ schema_version: 1, journeys: [JOURNEY_SUMMARY] }),
    });
    return;
  }
  if (method === "GET" && path === JOURNEY_PATH) {
    await route.fulfill({ json: success(JOURNEY_DETAIL) });
    return;
  }
  if (method === "GET" && path === `${JOURNEY_PATH}/goal`) {
    // The journey page's start card reads that journey's goal kind, which decides whether its one
    // action is enabled. This suite's journey states a role goal, so the action it renders is the
    // enabled one; the card's own decisions per kind belong to its component test.
    await route.fulfill({ json: success(ROLE_GOAL) });
    return;
  }
  if (method === "GET" && path === `${JOURNEY_PATH}/progress`) {
    // The progress read answers the documented absence for a journey with no approved plan version,
    // which is this suite's journey: the journey page keeps its first-start shape and offers no
    // recommendation. The refusal is the route's own answer, so it is not an unmatched request.
    await route.fulfill({
      status: 404,
      json: failure("NOT_FOUND", "The requested record is not available."),
    });
    return;
  }
  if (path === `${JOURNEY_PATH}/inputs`) {
    if (method === "GET") {
      const envelope: InputListEnvelope = {
        schema_version: 1,
        status: "complete",
        result: { schema_version: 1, inputs: server.inputs },
      };
      await route.fulfill({ json: envelope });
      return;
    }
    if (method === "POST") {
      await saveInput(route, server);
      return;
    }
  }
  if (method === "POST" && path === `${JOURNEY_PATH}/inputs/pdf-preview`) {
    // A document the parse gate refuses: the intake controls offer the paste fallback for it.
    await route.fulfill({
      status: 422,
      json: failure("INVALID_DOCUMENT", "The PDF could not be read.", { field: "signature" }),
    });
    return;
  }
  if (await answerAnalysis(route, server, path)) {
    return;
  }
  const reviewPrefix = `${JOURNEY_PATH}/gap-review`;
  if (method === "PUT" && path === reviewPrefix) {
    await answerDecision(route, server, path);
    return;
  }
  if (method === "GET" && path.startsWith(`${reviewPrefix}/`)) {
    const gapId = path.slice(reviewPrefix.length + 1);
    await answerReviewRead(route, server, gapId);
    return;
  }
  if (path === OPERATIONS_PATH || path.startsWith(`${OPERATIONS_PATH}/`)) {
    // The additive analysis-operation routes are not part of the build these stubs serve, so every
    // one of them answers the contract's scoped `404` for a record that is not there. That absence is
    // what makes the client's one-probe fallback run; it is a described answer, not an unexpected
    // request, and the console gate still fails on any answer the flow did not provoke.
    await route.fulfill({
      status: 404,
      json: failure("NOT_FOUND", "The requested record is not available."),
    });
    return;
  }
  server.unexpected.push(`${method} ${path}`);
  await route.fulfill({
    status: 404,
    json: failure("NOT_FOUND", "The requested record is not available."),
  });
}

/** Text the browser logs for one HTTP response Chrome treats as a console error. */
const RESOURCE_FAILURE_PATTERN =
  /^Failed to load resource: the server responded with a status of (\d{3}) \(.+\)$/;

/** One refusal the suite deliberately provokes, with the status and route that answer it. */
type ExpectedResourceFailure = {
  /** HTTP status Chrome logs. */
  readonly status: string;
  /** Path the refused request was sent to. */
  readonly path: RegExp;
};

/**
 * The refusals this suite asks the stubs for, status and route each.
 *
 * Only these exact pairs are tolerated: the anonymous session read that sends a visitor to the
 * sign-in form, the stale decision, the refused locator, the refused PDF, the failed start, the
 * progress read of a journey that has no approved plan, and the analysis-operation probe a build
 * without those additive routes answers with its scoped `404`. A console error for any other status,
 * route or message still fails the test.
 */
const EXPECTED_RESOURCE_FAILURES: readonly ExpectedResourceFailure[] = [
  { status: "401", path: /^\/api\/v1\/auth\/session$/ },
  { status: "409", path: /^\/api\/v1\/journeys\/[^/]+\/gap-review$/ },
  { status: "404", path: /^\/api\/v1\/journeys\/[^/]+\/inputs$/ },
  { status: "422", path: /^\/api\/v1\/journeys\/[^/]+\/inputs\/pdf-preview$/ },
  { status: "503", path: /^\/api\/v1\/journeys\/[^/]+\/analyses$/ },
  /** The journey has no approved plan version, and the progress read documents 404 for it. */
  { status: "404", path: /^\/api\/v1\/journeys\/[^/]+\/progress$/ },
  /**
   * These stubs serve a build that predates the additive analysis-operation routes, so the goal
   * page's one probe is answered the contract's scoped `404` and the page keeps its existing path.
   */
  { status: "404", path: /^\/api\/v1\/journeys\/[^/]+\/analysis-operations(?:\/|$)/ },
];

/**
 * Reports whether one console message is the browser logging a refusal this suite provoked.
 * @param message Console message reported by the browser.
 * @returns True when the message is a documented resource log for an expected status and route.
 */
function isExpectedResourceLog(message: ConsoleMessage): boolean {
  if (message.type() !== "error") {
    return false;
  }
  const match = RESOURCE_FAILURE_PATTERN.exec(message.text());
  if (match === null) {
    return false;
  }
  const status = match[1];
  const path = new URL(message.location().url).pathname;
  return EXPECTED_RESOURCE_FAILURES.some(
    (expected) => expected.status === status && expected.path.test(path),
  );
}

/** One console or page error observed during a test. */
type ConsoleGate = {
  /** Every unexpected console error and uncaught page error reported by the browser. */
  readonly errors: string[];
};

/**
 * Attaches the console gate before the page is used.
 * @param page The browser page under test.
 * @param gate Mutable message list asserted when the test finishes.
 */
function attachConsoleGate(page: Page, gate: ConsoleGate): void {
  page.on("console", (message) => {
    if (message.type() === "error" && !isExpectedResourceLog(message)) {
      gate.errors.push(`console: ${message.text()} (${message.location().url})`);
    }
  });
  page.on("pageerror", (error) => {
    gate.errors.push(`page error: ${error.message}`);
  });
}

/**
 * Installs the in-memory server and the console gate, and asserts both after the test body.
 *
 * The fixture is automatic, so no test can opt out of the clean-console rule or of the requirement
 * that every request it made was described by a stub.
 */
const test = base.extend<{ server: JourneyServer }>({
  server: [
    async ({ page }, use) => {
      const gate: ConsoleGate = { errors: [] };
      attachConsoleGate(page, gate);
      const server = createServer();
      await page.route("**/api/v1/**", (route) => dispatch(route, server));
      await use(server);
      // The assertions carry the values as their received side, so a failure prints the route, the
      // console line or the page error that caused it instead of only a boolean.
      expect(server.unexpected).toEqual([]);
      expect(gate.errors).toEqual([]);
    },
    { auto: true },
  ],
});

/**
 * Signs in through the form and returns to the protected page that sent the visitor there.
 * @param page The browser page under test.
 * @param target Protected path to visit first, for example `/app/journey/inputs`.
 */
async function signInAt(page: Page, target: string): Promise<void> {
  await page.goto(target);
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
  await page.getByLabel("Email address").fill(EMAIL);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL((url) => url.pathname === target);
}

/**
 * Saves a pasted job advert and experience text through the intake controls.
 * @param page The browser page under test.
 * @param jobText Advert text exactly as the learner pastes it.
 * @param experienceText Experience text exactly as the learner pastes it.
 */
async function savePastedInputs(
  page: Page,
  jobText: string,
  experienceText: string,
): Promise<void> {
  await expect(
    page.getByRole("heading", { level: 1, name: "Job and experience" }),
  ).toBeVisible();
  await page.getByLabel("By pasting the advert text").check();
  await page.getByLabel("Job advert text").fill(jobText);
  await page.getByLabel("Experience text").fill(experienceText);
  await page.getByRole("button", { name: "Save these inputs" }).click();
  await expect(page.getByText(/Saved as a private job source titled/)).toBeVisible();
  await expect(page.getByText(/Saved as a private experience source titled/)).toBeVisible();
}

/**
 * Activates the two saved inputs the review reads, in the order the page offers them.
 *
 * The page opens its experience step only after an advert activation and reveals its start control
 * only after an experience activation, so every test that starts an analysis performs both
 * activations instead of reaching for a control the page has not offered yet. Each activation is a
 * click on the option: the newest saved input is already rendered selected, so `check()` would skip
 * a control that is selected but not yet activated, and the step would stay uncommitted.
 * @param page The browser page under test.
 */
async function activateSavedInputs(page: Page): Promise<void> {
  await page.getByRole("radio", { name: /Pasted job advert/u }).click();
  await page.getByRole("radio", { name: /Pasted experience/u }).click();
}

/**
 * Starts the three analyses and waits for both authoritative result panels.
 * @param page The browser page under test.
 */
async function startAnalyses(page: Page): Promise<void> {
  await activateSavedInputs(page);
  await page.getByRole("button", { name: "Start the analyses" }).click();
  await expect(
    page.getByRole("status").filter({ hasText: "All three analyses finished" }),
  ).toBeVisible();
  await expect(page.getByRole("region", { name: "Requirements" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Candidate mappings" })).toBeVisible();
}

/**
 * Opens one mapping's saved review and returns the decision form it mounted.
 * @param page The browser page under test.
 * @param skillId Canonical skill the mapping is about.
 * @returns The correction form's region.
 */
async function openDecisionForm(page: Page, skillId: string): Promise<Locator> {
  await page.getByRole("button", { name: `Review this mapping for ${skillId}` }).click();
  const form = page.getByRole("region", { name: "Your review of this mapping" });
  await expect(form).toBeVisible();
  return form;
}

/**
 * Reads one definition-list fact of a region.
 *
 * The selector matches the exact term text, so a value is read from the fact it belongs to rather
 * than from the first definition list on the page.
 * @param scope Region that owns the definition list.
 * @param label Term text exactly as the panel renders it.
 * @returns The definition that follows the term.
 */
function factValue(scope: Locator, label: string): Locator {
  return scope
    .locator(`dt:text-is("${label}")`)
    .first()
    .locator("xpath=following-sibling::dd[1]");
}

/**
 * Fills the correction form with one self-reported claim and sends it.
 * @param form The decision form's region.
 * @param note The learner's own words, kept across a refusal.
 * @param claimId The self-reported claim the correction rests on.
 */
async function fillCorrection(form: Locator, note: string, claimId: string): Promise<void> {
  await form.getByRole("radio", { name: "Correct my statement" }).check();
  await form.getByLabel("The statement your correction makes").selectOption("supported");
  await form.getByRole("checkbox", { name: claimId }).check();
  await form.getByLabel("The change in your own words").fill(note);
}

/**
 * Asserts that no draft, credential or identifier was written to browser storage or the address.
 *
 * The session cookie is `HttpOnly` and every draft lives in React state, so a non-empty storage or
 * a query string would mean one of those rules was broken by the page under test.
 * @param page The browser page under test.
 * @param expectedPath Path the page may legitimately be on.
 */
async function expectNothingStored(page: Page, expectedPath: string): Promise<void> {
  const state = await page.evaluate(() => ({
    local: window.localStorage.length,
    session: window.sessionStorage.length,
    search: window.location.search,
    hash: window.location.hash,
    path: window.location.pathname,
  }));
  expect(state.local).toBe(0);
  expect(state.session).toBe(0);
  expect(state.search).toBe("");
  expect(state.hash).toBe("");
  expect(state.path).toBe(expectedPath);
}

/**
 * Presses Tab until one control has focus, failing when it is unreachable.
 *
 * The bound is a reachability assertion, not a timing workaround: a control outside the shell's own
 * focus order is a keyboard defect, and a fixed number of presses would hide it. A radio choice is
 * one tab stop per group, so a test that wants a non-selected member moves inside the group with an
 * arrow key instead of asking this function for the member directly.
 * @param page The browser page under test.
 * @param target Control that must receive focus.
 */
async function tabTo(page: Page, target: Locator): Promise<void> {
  for (let presses = 0; presses < 40; presses += 1) {
    const focused = await target.evaluate((element) => element === document.activeElement);
    if (focused) {
      return;
    }
    await page.keyboard.press("Tab");
  }
  throw new Error(`the control ${target.toString()} was not reachable with the Tab key`);
}

/** One axe violation, narrowed to the members this suite reports. */
type AxeViolation = {
  /** Rule identifier, for example `color-contrast`. */
  readonly id: string;
  /** Impact axe assigned, or null when it assigned none. */
  readonly impact?: string | null;
  /** One-sentence description of the rule. */
  readonly help: string;
  /** The nodes the rule matched. */
  readonly nodes: readonly unknown[];
};

/**
 * Describes axe findings one line each.
 * @param violations Findings to describe.
 * @returns A readable list including the rule, its impact and the affected node count.
 */
function describeViolations(violations: readonly AxeViolation[]): string {
  return violations
    .map(
      (violation) =>
        `${violation.id} (${violation.impact ?? "unknown"}): ${violation.help}, ` +
        `${violation.nodes.length} node(s)`,
    )
    .join("; ");
}

/**
 * Reports whether one axe finding is at the impact level this gate blocks on.
 * @param violation One axe violation.
 * @returns True for `critical` and `serious` findings.
 */
function isBlockingImpact(violation: AxeViolation): boolean {
  return violation.impact === "critical" || violation.impact === "serious";
}

/**
 * Audits the rendered page in one state and records the lower-impact counts it observed.
 *
 * The whole document is audited with axe's default rule set: no part is excluded and no rule is
 * disabled. Only critical and serious findings fail the run; every other finding is printed and
 * attached to the report, so a regression below the threshold stays visible.
 * @param page The browser page under test.
 * @param state Name of the state being audited, used in the report.
 */
async function auditState(page: Page, state: string): Promise<void> {
  const results = await new AxeBuilder({ page }).analyze();
  const blocking = results.violations.filter(isBlockingImpact);
  const advisory = results.violations.filter((violation) => !isBlockingImpact(violation));
  const counts = `0 critical or serious, ${advisory.length} lower-impact`;
  const description =
    advisory.length === 0
      ? `${state}: ${counts}`
      : `${state}: ${counts} — ${describeViolations(advisory)}`;
  console.info(`axe ${description}`);
  test.info().annotations.push({ type: "axe", description });
  // A failure prints the offending rules rather than only the filtered list, so the report names
  // what blocked instead of asking the reader to rerun the audit.
  // A soft assertion keeps the later states' audits running when one state is refused, so the run
  // reports every state's evidence instead of only the first defect it met.
  expect
    .soft(
      blocking.map(
        (violation) =>
          `${state}: ${violation.id} (${violation.impact ?? "unknown"}): ${violation.help}`,
      ),
    )
    .toEqual([]);
}

/**
 * Names the controls of the main landmark that are clipped horizontally by the viewport.
 *
 * A hidden control is skipped: it is not reachable in that state by design. Every visible control
 * must sit inside the viewport's horizontal bounds, which is what "no horizontal overflow, every
 * control reachable" means on a phone-width screen.
 * @param page The browser page under test.
 * @returns One description per control that leaves the viewport.
 */
async function clippedControls(page: Page): Promise<readonly string[]> {
  return page.evaluate(() => {
    const main = document.querySelector("main");
    if (main === null) {
      return ["the page rendered no main landmark"];
    }
    const clipped: string[] = [];
    for (const control of main.querySelectorAll("button, a[href], input, select, textarea")) {
      const rect = control.getBoundingClientRect();
      if (rect.width === 0 && rect.height === 0) {
        continue;
      }
      if (rect.left < -1 || rect.right > window.innerWidth + 1) {
        clipped.push(
          `${control.tagName.toLowerCase()}#${control.id || "-"} ` +
            `[${Math.round(rect.left)}, ${Math.round(rect.right)}]`,
        );
      }
    }
    return clipped;
  });
}

/**
 * Names the enabled controls of the main landmark that cannot take focus.
 * @param page The browser page under test.
 * @returns One description per control the keyboard cannot reach.
 */
async function unfocusableControls(page: Page): Promise<readonly string[]> {
  return page.evaluate(() => {
    const main = document.querySelector("main");
    if (main === null) {
      return ["the page rendered no main landmark"];
    }
    const blocked: string[] = [];
    for (const control of main.querySelectorAll("button, a[href], input, select, textarea")) {
      if (!(control instanceof HTMLElement) || control.hasAttribute("disabled")) {
        continue;
      }
      control.focus();
      if (document.activeElement !== control) {
        blocked.push(`${control.tagName.toLowerCase()}#${control.id || "-"}`);
      }
    }
    return blocked;
  });
}

test("saves the job advert and the experience through the intake controls", async ({
  page,
  server,
}) => {
  // Arrange and act: an anonymous visit to the protected intake page is sent to sign in, and the
  // accepted session returns the learner to that page.
  await signInAt(page, "/app/journey/inputs");

  // Assert: the sign-in landed on the protected journey page it was asked for.
  await expect(
    page.getByRole("heading", { level: 1, name: "Job and experience" }),
  ).toBeVisible();
  await expect(page.getByText(`Signed in as ${EMAIL}`)).toBeVisible();

  // Act: the learner pastes the advert and the experience and saves both halves.
  await savePastedInputs(page, JOB_POSTING, EXPERIENCE_TEXT);

  // Assert: each save carried the documented body and both required headers, under one replay key
  // per saved draft.
  expect(server.saves).toHaveLength(2);
  const [jobSave, experienceSave] = server.saves;
  expect(jobSave?.body).toEqual({
    kind: "job_text",
    title: "Pasted job advert",
    applicability: "the job this journey targets",
    text: JOB_POSTING,
  });
  expect(experienceSave?.body).toEqual({
    kind: "candidate_text",
    title: "Pasted experience",
    applicability: "the learner's own experience for this journey",
    text: EXPERIENCE_TEXT,
  });
  for (const save of server.saves) {
    expect(save.headers["x-csrf-token"]).toBe(SESSION.csrf_token);
    expect(save.headers["idempotency-key"]).toMatch(UUID_PATTERN);
  }
  expect(new Set(server.saves.map((save) => save.headers["idempotency-key"])).size).toBe(2);

  // Assert: the list now reports both snapshots, which is the state the review reads.
  expect(server.inputs.map((input) => input.kind)).toEqual(["job_text", "candidate_text"]);

  // Assert: the draft was never stored and the address carries no identifier of its own.
  await expectNothingStored(page, "/app/journey/inputs");
});

test("starts the three analyses and reaches the requirements and gap review", async ({
  page,
  server,
}) => {
  // Arrange: the journey already holds the two saved inputs the review reads.
  server.inputs = [jobInput(), candidateInput()];
  await signInAt(page, "/app/journey/review");

  // Act: the learner starts the chain from the protected review page.
  await startAnalyses(page);

  // Assert: three starts were sent, in dependency order, each with the session token and one replay
  // key of its own, and the gap start named only the two run identifiers its receipts delivered.
  expect(server.starts).toHaveLength(3);
  const [jobStart, candidateStart, gapsStart] = server.starts;
  expect(jobStart?.body).toEqual({ schema_version: 1, kind: "job", source_id: JOB_INPUT_ID });
  expect(candidateStart?.body).toEqual({
    schema_version: 1,
    kind: "candidate",
    source_id: CANDIDATE_INPUT_ID,
  });
  expect(gapsStart?.body).toEqual({
    schema_version: 1,
    kind: "gaps",
    job_run_id: JOB_RUN_ID,
    candidate_run_id: CANDIDATE_RUN_ID,
  });
  for (const start of server.starts) {
    expect(start.headers["x-csrf-token"]).toBe(SESSION.csrf_token);
    expect(start.headers["idempotency-key"]).toMatch(UUID_PATTERN);
  }
  expect(new Set(server.starts.map((start) => start.headers["idempotency-key"])).size).toBe(3);

  // Assert: the review reached the page's own completed state, with both panels rendered from the
  // committed documents rather than from the run metadata.
  const mappings = page.getByRole("region", { name: "Candidate mappings" });
  await expect(
    page.getByRole("status").filter({ hasText: "All three analyses finished" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Build deterministic fixtures for every browser check." }),
  ).toBeVisible();
  await expect(
    mappings.getByRole("heading", { name: DOCUMENTED_SKILL_ID }),
  ).toBeVisible();
  await expectNothingStored(page, "/app/journey/review");
});

test("quotes the posted requirement span exactly and shows all four gap bases", async ({
  page,
  server,
}) => {
  // Arrange
  server.inputs = [jobInput(), candidateInput()];
  await signInAt(page, "/app/journey/review");
  await startAnalyses(page);
  const requirements = page.getByRole("region", { name: "Requirements" });
  const mappings = page.getByRole("region", { name: "Candidate mappings" });

  // Assert: the posted wording, its priority and its basis are the analysis's own values, read
  // from the requirement each fact belongs to.
  const quoted = page
    .getByRole("heading", {
      level: 3,
      name: "Build deterministic fixtures for every browser check.",
    })
    .locator("xpath=ancestor::li[1]");
  await expect(quoted).toBeVisible();
  await expect(factValue(quoted, "Priority")).toHaveText("Must-have");
  await expect(factValue(quoted, "Basis")).toHaveText("Quoted from the posting");
  const inferred = page
    .getByRole("heading", {
      level: 3,
      name: "Review test evidence before publishing a result.",
    })
    .locator("xpath=ancestor::li[1]");
  await expect(inferred).toBeVisible();
  await expect(factValue(inferred, "Priority")).toHaveText("Nice-to-have");
  await expect(factValue(inferred, "Basis")).toHaveText("Inferred, not a direct quote");
  await expect(
    inferred.getByText(
      "Inferred topic: the posting does not state this, so there is no passage to quote.",
    ),
  ).toBeVisible();

  // Act: the learner opens the quoted passage.
  await requirements
    .getByRole("button", { name: /^Show source passage 1 of 1 for requirement 1:/ })
    .click();

  // Assert: the passage states its snapshot and offsets, and the quoted text is exactly the slice
  // those offsets address in the stored posting.
  expect(JOB_POSTING.slice(SPAN_START, SPAN_END)).toBe(SPAN_QUOTE);
  await expect(requirements).toContainText(
    `Exact excerpt from snapshot ${JOB_INPUT_ID}, offsets ${String(SPAN_START)} to ` +
      `${String(SPAN_END)}, end excluded:`,
  );
  await expect(requirements.getByText(SPAN_QUOTE, { exact: true })).toBeVisible();

  // Assert: the gap panel states the four bases of the frozen scenario, including the transfer's
  // scope, and each row carries its own classification.
  await expect(mappings.getByText("Documented experience", { exact: true })).toBeVisible();
  await expect(mappings.getByText("Possible transfer (hypothesis)", { exact: true })).toBeVisible();
  await expect(mappings.getByText("Self-reported", { exact: true })).toBeVisible();
  await expect(mappings.getByText("Unknown", { exact: true })).toBeVisible();
  await expect(mappings.getByText("Transfer scope", { exact: true })).toBeVisible();
  await expect(
    mappings.getByText(
      "Holds only for read and write conflict reasoning over shared state, not for deployment.",
    ),
  ).toBeVisible();
  await expect(mappings.getByText("Supported by the recorded experience")).toBeVisible();
  await expect(mappings.getByText("Transferable, needs validation")).toBeVisible();
  await expect(mappings.getByText("Confirmed learning gap")).toBeVisible();
  await expect(mappings.getByText("Nothing established")).toBeVisible();

  // Assert: no row states a mastery, score or probability, and no scoring surface exists.
  await expect(mappings.locator("progress, meter, output, input")).toHaveCount(0);
  await expect(mappings).not.toContainText(/\d\s*%/);
  for (const row of await mappings.getByRole("listitem").all()) {
    await expect(row).not.toContainText(
      /mastery|mastered|proficien|ready to|qualified|hiring|probability|readiness score|\d\s*%/i,
    );
  }
});

test("records one correction with its gap, versions and replay key", async ({ page, server }) => {
  // Arrange: the review is open on the self-reported mapping, the one basis whose claim a
  // correction may cite.
  server.inputs = [jobInput(), candidateInput()];
  await signInAt(page, "/app/journey/review");
  await startAnalyses(page);
  const form = await openDecisionForm(page, SELF_SKILL_ID);

  // Assert: the form is stated against the version the saved-review read reported.
  await expect(factValue(form, "Analysis version")).toHaveText("1");
  await expect(factValue(form, "Profile version")).toHaveText("None yet");

  // Act: the learner corrects the mapping in their own words and sends it.
  const note = "Synthetic note: my recorded experience partly supports this.";
  await fillCorrection(form, note, SELF_CLAIM_ID);
  await form.getByRole("button", { name: "Send this decision" }).click();

  // Assert: the request carried the gap, both expected versions, the self-reported statement and
  // one replay key. The form replaces its committed block when the page re-reads the saved review,
  // so the request is awaited here and the stored versions are asserted on the page's own notice
  // below.
  await expect.poll(() => server.decisions.length).toBe(1);
  expect(server.decisions).toHaveLength(1);
  const decision = server.decisions[0];
  expect(decision?.body).toMatchObject({
    schema_version: 1,
    gap_id: SELF_GAP_ID,
    expected_version: 1,
    expected_profile_version: null,
    intent: "correct",
    classification: "supported",
    note,
    claim_refs: [{ schema_version: 1, id: SELF_CLAIM_ID, version: 2 }],
    corrected_at: expect.stringMatching(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$/),
  });
  const profileId = decision?.body?.profile_id;
  expect(profileId).toMatch(/^profile:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/);
  expect(decision?.headers["idempotency-key"]).toMatch(UUID_PATTERN);
  expect(decision?.headers["x-csrf-token"]).toBe(SESSION.csrf_token);

  // Assert: the page reports the committed versions the server returned, and it re-read the saved
  // review instead of assuming the write's answer is the stored state.
  await expect(
    page.getByText(
      /Saved decision: corrected\. Committed analysis version 2, profile version 1\./,
    ),
  ).toBeVisible();
  await expect.poll(() => server.reviewReads.length).toBe(2);
  expect(server.reviewReads[1]).toBe(`${SELF_GAP_ID}@current`);

  // Assert: the decision lives in memory only.
  await expectNothingStored(page, "/app/journey/review");
});

test("reads the saved review after a reload instead of resubmitting it", async ({
  page,
  server,
}) => {
  // Arrange: a decision has already been committed at analysis version 2 and profile version 1.
  server.inputs = [jobInput(), candidateInput()];
  await signInAt(page, "/app/journey/review");
  await startAnalyses(page);
  const form = await openDecisionForm(page, SELF_SKILL_ID);
  await fillCorrection(form, "Synthetic note: this is the first decision.", SELF_CLAIM_ID);
  await form.getByRole("button", { name: "Send this decision" }).click();
  await expect(
    page.getByText(/Saved decision: corrected\. Committed analysis version 2, profile version 1\./),
  ).toBeVisible();
  expect(server.decisions).toHaveLength(1);
  const profileId = server.decisions[0]?.body?.profile_id;
  const readsBeforeReload = server.reviewReads.length;

  // Act: the page is reloaded, and the learner starts the analyses and reopens the same mapping.
  await page.reload();
  await expect(
    page.getByRole("heading", { level: 1, name: "Review the analysis" }),
  ).toBeVisible();
  await startAnalyses(page);
  const reopened = await openDecisionForm(page, SELF_SKILL_ID);

  // Assert: the reopened form displays the stored version and profile the read reported.
  await expect(factValue(reopened, "Analysis version")).toHaveText("2");
  await expect(factValue(reopened, "Profile version")).toHaveText("1");

  // Assert: the reload read the saved review and did not resubmit the decision.
  expect(server.reviewReads.length).toBeGreaterThan(readsBeforeReload);
  expect(server.reviewReads.at(-1)).toBe(`${SELF_GAP_ID}@current`);
  expect(server.decisions).toHaveLength(1);
  expect(server.decisions[0]?.body?.profile_id).toBe(profileId);
  await expect(page.getByRole("heading", { name: "Your decision was saved" })).toHaveCount(0);
  await expectNothingStored(page, "/app/journey/review");
});

test("explains a stale review, keeps the unsaved text and submits nothing until the learner acts", async ({
  page,
  server,
}) => {
  // Arrange: the store moves on between the read and the send.
  server.inputs = [jobInput(), candidateInput()];
  server.staleDecision = true;
  await signInAt(page, "/app/journey/review");
  await startAnalyses(page);
  const form = await openDecisionForm(page, SELF_SKILL_ID);
  const note = "Synthetic note: this edit must survive the refusal.";
  await fillCorrection(form, note, SELF_CLAIM_ID);

  // Act
  await form.getByRole("button", { name: "Send this decision" }).click();

  // Assert: the alert names both versions and the server's own explanation, and it has focus.
  const alert = form.getByRole("alert");
  await expect(alert).toBeVisible();
  await expect(alert).toContainText(
    "Nothing was saved, because the saved review moved on from the version you sent.",
  );
  await expect(alert).toContainText("This form sent version 1.");
  await expect(alert).toContainText("The saved review is now version 2.");
  await expect(alert).toContainText(STALE_MESSAGE);
  await expect(alert).toBeFocused();
  const profileId = server.decisions[0]?.body?.profile_id;

  // Assert: the learner's unsaved text is still there and nothing was resubmitted.
  await expect(form.getByLabel("The change in your own words")).toHaveValue(note);
  await page.waitForTimeout(250);
  expect(server.decisions).toHaveLength(1);

  // Act: the learner explicitly reloads the saved review.
  await form.getByRole("button", { name: "Reload the saved review" }).click();

  // Assert: the reload read the stored version and kept the edit; the send control took focus.
  await expect(
    form.getByRole("status").filter({ hasText: "The saved review is version 2." }),
  ).toBeVisible();
  await expect(form.getByLabel("The change in your own words")).toHaveValue(note);
  await expect(form.getByRole("button", { name: "Send this decision" })).toBeFocused();
  expect(server.decisions).toHaveLength(1);
  expect(server.reviewReads.at(-1)).toBe(`${SELF_GAP_ID}@current`);

  // Act: the learner sends the re-based decision.
  await form.getByRole("button", { name: "Send this decision" }).click();

  // Assert: the retry asserted the reloaded version under a fresh replay key, and it committed.
  await expect(
    page.getByText(/Saved decision: corrected\. Committed analysis version 3, profile version 1\./),
  ).toBeVisible();
  expect(server.decisions).toHaveLength(2);
  expect(server.decisions[1]?.body).toMatchObject({
    gap_id: SELF_GAP_ID,
    expected_version: 2,
    intent: "correct",
    note,
  });
  expect(server.decisions[1]?.body?.profile_id).toBe(profileId);
  expect(server.decisions[1]?.headers["idempotency-key"]).toMatch(UUID_PATTERN);
  expect(server.decisions[1]?.headers["idempotency-key"]).not.toBe(
    server.decisions[0]?.headers["idempotency-key"],
  );
  await expectNothingStored(page, "/app/journey/review");
});

test("falls back to pasting when a job URL and a PDF are refused", async ({ page, server }) => {
  // Arrange
  await signInAt(page, "/app/journey/inputs");

  // Act: the learner submits a locator and a PDF, which this build refuses.
  await page.getByLabel("From a job URL").check();
  await page.getByRole("textbox", { name: "Job URL" }).fill(REFUSED_URL);
  await page.getByLabel("From a PDF").check();
  await page.getByLabel("Experience PDF").setInputFiles({
    name: "synthetic-cv.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("%PDF-1.4 synthetic document body"),
  });
  await page.getByRole("button", { name: "Save these inputs" }).click();

  // Assert: both refusals are explained, and neither stored anything.
  const jobRefusal = page.getByRole("alert").filter({ hasText: "The job URL cannot be used" });
  await expect(jobRefusal).toBeVisible();
  await expect(jobRefusal).toContainText("This build has no copy of that page.");
  const pdfRefusal = page.getByRole("alert").filter({ hasText: "The PDF cannot be used" });
  await expect(pdfRefusal).toBeVisible();
  await expect(pdfRefusal).toContainText("The PDF could not be read.");
  expect(server.inputs).toHaveLength(0);
  expect(server.saves.map((save) => save.body?.url)).toEqual([REFUSED_URL]);

  // Act: the paste fallback is chosen for both halves, and each moves focus to its control.
  await page.getByRole("button", { name: "Paste the job text instead" }).click();
  await expect(page.getByLabel("Job advert text")).toBeFocused();
  await page.getByRole("button", { name: "Paste your experience instead" }).click();
  await expect(page.getByLabel("Experience text")).toBeFocused();

  // Act: the pasted text is saved.
  await page.getByLabel("Job advert text").fill(JOB_POSTING);
  await page.getByLabel("Experience text").fill(EXPERIENCE_TEXT);
  await page.getByRole("button", { name: "Save these inputs" }).click();

  // Assert: the fallback committed both halves, and the paste bodies are the ones the contract
  // documents.
  await expect(page.getByText(/Saved as a private job source titled/)).toBeVisible();
  await expect(page.getByText(/Saved as a private experience source titled/)).toBeVisible();
  expect(server.inputs.map((input) => input.kind)).toEqual(["job_text", "candidate_text"]);
  const lastTwo = server.saves.slice(-2).map((save) => save.body);
  expect(lastTwo[0]).toMatchObject({ kind: "job_text", text: JOB_POSTING });
  expect(lastTwo[1]).toMatchObject({ kind: "candidate_text", text: EXPERIENCE_TEXT });
  await expectNothingStored(page, "/app/journey/inputs");
});

test("completes the journey with the keyboard alone and moves focus to the error alert", async ({
  page,
  server,
}) => {
  // Arrange: the store answers the first decision with the stale refusal, so the run has an error
  // state the keyboard must reach. The journey starts with no saved input: this test saves the two
  // through the intake controls, so seeding them here would list each snapshot twice.
  server.staleDecision = true;
  await page.goto("/app/journey");
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();

  // Act: sign-in, the intake form and the review are all operated from the keyboard.
  await tabTo(page, page.getByLabel("Email address"));
  await page.keyboard.type(EMAIL);
  await tabTo(page, page.getByLabel("Password"));
  await page.keyboard.type(PASSWORD);
  await tabTo(page, page.getByRole("button", { name: "Sign in" }));
  await page.keyboard.press("Enter");

  // Assert: the journey page is where the keyboard arrived, and its intake link is reachable.
  await expect(page.getByRole("heading", { level: 1, name: "Journey" })).toBeVisible();
  await tabTo(page, page.getByRole("link", { name: "Add your job and experience" }));
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("heading", { level: 1, name: "Job and experience" }),
  ).toBeVisible();

  await tabTo(page, page.getByRole("radio", { name: "From a job URL" }));
  await page.keyboard.press("ArrowDown");
  await expect(page.getByRole("radio", { name: "By pasting the advert text" })).toBeChecked();
  await tabTo(page, page.getByLabel("Job advert text"));
  await page.keyboard.type(JOB_POSTING);
  await tabTo(page, page.getByLabel("Experience text"));
  await page.keyboard.type(EXPERIENCE_TEXT);
  await tabTo(page, page.getByRole("button", { name: "Save these inputs" }));
  await page.keyboard.press("Enter");
  await expect(page.getByText(/Saved as a private experience source titled/)).toBeVisible();

  // Act: the shell's navigation returns to the journey page, whose own link opens the review page.
  // Both steps are keyboard activations of real links, so the accessibility evidence covers the
  // route a learner has rather than an address typed into the browser.
  await tabTo(page, page.getByRole("link", { name: "Journey", exact: true }));
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { level: 1, name: "Journey" })).toBeVisible();
  await tabTo(
    page,
    page.getByRole("link", { name: "Review the analysis of your job and experience" }),
  );
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL((url) => url.pathname === "/app/journey/review");
  await expect(
    page.getByRole("heading", { level: 1, name: "Review the analysis" }),
  ).toBeVisible();

  // Act: the two saved inputs the page defaults to are committed from the keyboard alone. The page
  // renders each option already selected, and a checked radio reports no activation event, so the
  // commit is the option's own button: Tab reaches it and Enter is the activation every browser
  // dispatches for a native button. Pressing it commits that saved snapshot and opens the next step.
  await tabTo(page, page.getByRole("button", { name: /Use this advert/u }));
  await page.keyboard.press("Enter");
  await tabTo(page, page.getByRole("button", { name: /Use this experience/u }));
  await page.keyboard.press("Enter");

  await tabTo(page, page.getByRole("button", { name: "Start the analyses" }));
  await page.keyboard.press("Enter");
  await expect(page.getByRole("region", { name: "Candidate mappings" })).toBeVisible();

  await tabTo(page, page.getByRole("button", { name: `Review this mapping for ${SELF_SKILL_ID}` }));
  await page.keyboard.press("Enter");
  const form = page.getByRole("region", { name: "Your review of this mapping" });
  await expect(form).toBeVisible();

  // Act: the correction is stated with the keyboard only: a radio, a select, a checkbox, text and
  // the send control. A radio group is one tab stop, so the checked member is reached first and the
  // arrow key moves inside the group.
  await tabTo(page, form.getByRole("radio", { name: "Confirm as proposed" }));
  await page.keyboard.press("ArrowDown");
  await expect(form.getByRole("radio", { name: "Correct my statement" })).toBeChecked();
  await tabTo(page, form.getByLabel("The statement your correction makes"));
  await page.keyboard.press("ArrowDown");
  await tabTo(page, form.getByRole("checkbox", { name: SELF_CLAIM_ID }));
  await page.keyboard.press("Space");
  await tabTo(page, form.getByLabel("The change in your own words"));
  await page.keyboard.type("Synthetic note: stated with the keyboard.");
  await tabTo(page, form.getByRole("button", { name: "Send this decision" }));
  await page.keyboard.press("Enter");

  // Assert: the refusal is announced in a focused alert, which is inside the viewport, and the
  // learner's text is untouched.
  const alert = form.getByRole("alert");
  await expect(alert).toBeFocused();
  await expect(alert).toContainText("The saved review is now version 2.");
  await expect(form.getByLabel("The change in your own words")).toHaveValue(
    "Synthetic note: stated with the keyboard.",
  );
  const inViewport = await alert.evaluate((element) => {
    const rect = element.getBoundingClientRect();
    return rect.top >= -1 && rect.bottom <= window.innerHeight + 1;
  });
  expect(inViewport).toBe(true);

  // Act: the keyboard reloads and sends the re-based decision.
  await tabTo(page, form.getByRole("button", { name: "Reload the saved review" }));
  await page.keyboard.press("Enter");
  await expect(
    form.getByRole("status").filter({ hasText: "The saved review is version 2." }),
  ).toBeVisible();
  await expect(form.getByRole("button", { name: "Send this decision" })).toBeFocused();
  await page.keyboard.press("Enter");

  // Assert: the keyboard path committed the decision, and nothing is stored.
  await expect(
    page.getByText(/Saved decision: corrected\. Committed analysis version 3, profile version 1\./),
  ).toBeVisible();
  expect(server.decisions).toHaveLength(2);
  await expectNothingStored(page, "/app/journey/review");
});

test("fits a 375 by 667 viewport with no horizontal overflow and every control reachable", async ({
  page,
  server,
}) => {
  // Arrange
  server.inputs = [jobInput(), candidateInput()];
  await page.setViewportSize({ width: 375, height: 667 });
  await signInAt(page, "/app/journey/review");
  await startAnalyses(page);
  await openDecisionForm(page, SELF_SKILL_ID);
  await expect(page.getByRole("region", { name: "Requirements" })).toBeVisible();

  // Assert: no visible control of the main landmark is clipped by the viewport, and every enabled
  // control can take focus.
  expect(await clippedControls(page)).toEqual([]);
  expect(await unfocusableControls(page)).toEqual([]);

  // Assert: the keyboard reaches the correction form's send control at this viewport.
  await tabTo(page, page.getByRole("button", { name: "Send this decision" }));
  await expect(page.getByRole("button", { name: "Send this decision" })).toBeFocused();

  // Assert: the document itself does not scroll horizontally at the mobile viewport. The soft
  // assertion is last on purpose: a layout that overflows must not hide whether the controls are
  // reachable, which is the other half of this requirement.
  const overflow = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect.soft(overflow.scrollWidth).toBeLessThanOrEqual(overflow.clientWidth);
});

test("has no critical or serious axe violations in its default, empty, needs-input and error states", async ({
  page,
  server,
}) => {
  // Arrange and act: the default state, with both panels and an open decision form. Each state is
  // audited with axe's full default rule set and its counts are attached to the report.
  server.inputs = [jobInput(), candidateInput()];
  await signInAt(page, "/app/journey/review");
  await startAnalyses(page);
  await openDecisionForm(page, SELF_SKILL_ID);

  // Act and assert: the default state.
  await auditState(page, "default");

  // Arrange and act: the empty state, where the journey has no saved input to analyse.
  server.inputs = [];
  await page.goto("/app/journey/review");
  await expect(
    page.getByText("Save a job advert and your experience first", { exact: true }),
  ).toBeVisible();

  // Act and assert: the empty state.
  await auditState(page, "empty");

  // Arrange and act: a run that stopped needing input before it could finish.
  server.inputs = [jobInput(), candidateInput()];
  server.jobOutcome = "needs_input";
  await page.goto("/app/journey/review");
  await activateSavedInputs(page);
  await page.getByRole("button", { name: "Start the analyses" }).click();
  await expect(
    page.getByText("The job advert analysis needs input", { exact: true }),
  ).toBeVisible();

  // Act and assert: the needs-input state.
  await auditState(page, "needs-input");

  // Arrange and act: a start the server refuses, which the page renders as its error alert.
  server.jobOutcome = "complete";
  server.startFailure = true;
  await page.goto("/app/journey/review");
  await activateSavedInputs(page);
  await page.getByRole("button", { name: "Start the analyses" }).click();
  await expect(
    page.getByRole("heading", { name: "The job advert analysis could not continue" }),
  ).toBeVisible();

  // Act and assert: the error state.
  await auditState(page, "error");
});
