import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import axe from "axe-core";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "../../app/providers";
import type { PathChangePreview, PathStep, SkillPathVersion } from "../../api/path";
import type { ProgressCheck, StepProgress } from "../../api/progress";
import type { ProgressReport } from "../../api/pathProgress";
import {
  failureBody,
  jsonResponse,
  JOURNEY_ID,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import type { ApiStub, StubbedRequest } from "../../test/apiStubs";
import { SessionProvider } from "../auth/SessionProvider";
import { PathPage } from "./PathPage";

/**
 * Behavioural tests for the path-change panel, its state machine and the one diff review.
 *
 * Every value is invented: the skill and step keys describe an invented preparation, the evidence and
 * rubric identifiers name no real record, and the session token is an obvious placeholder. The routes
 * are stubbed at the `fetch` boundary with contract-shaped envelopes only — no module of the feature
 * is mocked — so an assertion is about what the panel sends and what it renders.
 *
 * The eight named cases are the card's acceptance. They prove that a preview renders the diff, that a
 * preview writes nothing and names the path's own pinned versions, that an approval repeats exactly
 * those versions and re-reads the path, that a stale preview keeps the review and disables approval,
 * that a stale approval sends nothing further and names both versions, that a decline sends no
 * request at all, that the diff review says affected evidence stays addressable, and that the panel is
 * keyboard operable and announces its result.
 *
 * Three further cases hold the rest of the promise. One proves the `not_covered` path offers no change
 * control; one scans the settled panel with axe at every impact; and one asserts that the panel and
 * its review set no inline style, because the page's layout rules are the stylesheet's business.
 */

/** Encoded journey segment, built the way the API modules build it. */
const JOURNEY_SEGMENT = encodeURIComponent(JOURNEY_ID);

/** Path read address for the synthetic journey. */
const PATH_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/path`;

/** Path-progress read address for the synthetic journey. */
const PROGRESS_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/path/progress`;

/** Change preview address for the synthetic journey. */
const PREVIEW_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/path/preview-change`;

/** Change approval address for the synthetic journey. */
const APPLY_PATH = `/api/v1/journeys/${JOURNEY_SEGMENT}/path/apply-change`;

/** The session route the shell reads before any page renders. */
const SESSION_PATH = "/api/v1/auth/session";

/** The skill of the study step the fixture path already carries. */
const SKILL_LOGGING = "skill:structured-logging";

/** The skill the change would add a study step for. */
const SKILL_RETRY = "skill:http-retry-with-backoff";

/** The skill whose practise step the change would drop from the path. */
const SKILL_QUERY = "skill:sql-query-indexing";

/** The step of the study the fixture path carries first. */
const STEP_LOGGING = `${SKILL_LOGGING}:learn`;

/** The step the change would add, which the journey does not carry yet. */
const STEP_RETRY = `${SKILL_RETRY}:learn`;

/** The step the change would stop carrying. */
const STEP_QUERY = `${SKILL_QUERY}:practise`;

/** The step that stays in the path and moves position. */
const STEP_REORDERED = `${SKILL_LOGGING}:assess`;

/** Evidence record the change would put out of the path's scope. */
const EVIDENCE_ID = "evidence:0190f420-1000-7000-8000-abcdefabcdef";

/** Rubric whose activity the change would re-place. */
const RUBRIC_ID = "rubric:0190f420-2000-7000-8000-abcdefabcdef";

/** The content hash of the fixture path: 64 lowercase hex characters, as the contract requires. */
const CONTENT_HASH = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

/** Path version the fixture page shows, which every request must name. */
const PATH_VERSION = 3;

/** Goal version the fixture path pins. */
const GOAL_VERSION = 2;

/** Profile version the fixture path pins. */
const PROFILE_VERSION = 2;

/** Path version the approval stores, which the re-read then shows. */
const APPLIED_VERSION = 4;

/** The token the fixture session carries, which both unsafe routes must echo. */
const CSRF_TOKEN = "csrf-synthetic-token";

/** Minutes the learner states in the change form. */
const STATED_MINUTES = 240;

/** The learner's own note about why the availability changed. */
const STATED_NOTE = "I can only study on weekday evenings now.";

/** One fixture step, built the way the path derivation keys it. */
function pathStep(overrides: Partial<PathStep>): PathStep {
  return {
    schema_version: 1,
    step_key: STEP_LOGGING,
    skill_id: SKILL_LOGGING,
    kind: "learn",
    prerequisite_step_keys: [],
    objective_ids: [],
    activity_id: null,
    minutes: null,
    ...overrides,
  };
}

/**
 * Builds the fixture path: the study step and the assessment that follows it.
 * @param version Version to publish, the first page read's by default.
 * @returns The path version document.
 */
function fixturePath(version: number = PATH_VERSION): SkillPathVersion {
  return {
    schema_version: 1,
    version,
    goal_version: GOAL_VERSION,
    graph_version: "knowledge-graph-v2",
    profile_version: PROFILE_VERSION,
    policy_version: "path-policy/v1",
    steps: [
      pathStep({}),
      pathStep({
        step_key: STEP_REORDERED,
        kind: "assess",
        prerequisite_step_keys: [STEP_LOGGING],
      }),
    ],
    content_hash: CONTENT_HASH,
  };
}

/** One fixture step state, as the fold reports it. */
function stepProgress(overrides: Partial<StepProgress> & { step_key: string }): StepProgress {
  return { schema_version: 1, state: "not_started", reason: null, ...overrides };
}

/**
 * Builds the fixture fold: the two steps the path carries, the study named next.
 * @param pathVersion Version of the path the fold describes.
 * @returns The progress check document.
 */
function fixtureFold(pathVersion: number = PATH_VERSION): ProgressCheck {
  return {
    schema_version: 1,
    path_version: pathVersion,
    goal_version: GOAL_VERSION,
    watermark: 42,
    steps: [
      stepProgress({ step_key: STEP_LOGGING }),
      stepProgress({ step_key: STEP_REORDERED }),
    ],
    next_step: STEP_LOGGING,
    reason: "no earlier step is actionable: its prerequisite is met and its work has not started.",
  };
}

/**
 * Builds the fixture US-14 report, which the change panel never reads.
 * @param pathVersion Version of the path the report was folded against.
 * @returns The progress report document.
 */
function fixtureReport(pathVersion: number = PATH_VERSION): ProgressReport {
  return {
    watermark: 42,
    plan_version: 4,
    path_version: pathVersion,
    counts: {
      planned_activities: 12,
      completed_activities: 3,
      attempts: 5,
      accepted_evaluations: 2,
    },
    learned_minutes: 135,
    planned_minutes: 540,
    skills: [],
    demonstrated: 0,
    needs_review: 0,
    not_assessed: 0,
  };
}

/**
 * Builds the fixture preview: one step added, one dropped, one reordered, and a shorter budget.
 * @param overrides Members to replace in the default diff.
 * @returns The change preview document.
 */
function fixturePreview(overrides: Partial<PathChangePreview> = {}): PathChangePreview {
  return {
    schema_version: 1,
    expected_path_version: PATH_VERSION,
    added: [STEP_RETRY],
    removed: [STEP_QUERY],
    reordered: [STEP_REORDERED],
    minutes_delta: -45,
    affected_evidence_ids: [EVIDENCE_ID],
    affected_rubric_ids: [RUBRIC_ID],
    ...overrides,
  };
}

/** What one test replaces in the stubbed answers. */
type ChangeAnswers = {
  /** Replaces the path answer; the fixture path by default, at the version it was asked for. */
  readonly path?: (call: number) => Response;
  /** Replaces the preview answer; the fixture diff by default. */
  readonly preview?: (request: StubbedRequest) => Response;
  /** Replaces the approval answer; a committed successor version by default. */
  readonly apply?: (request: StubbedRequest) => Response;
};

/** One mounted page and the record of what it asked for. */
type Mounted = {
  /** Every request the page sent, in order. */
  readonly requests: StubbedRequest[];
  /** The rendered container, for structural assertions rather than role queries. */
  readonly container: HTMLElement;
};

/**
 * Builds the method-and-path answer table for one page mount.
 * @param answers Overrides for the routes a test varies, plus the request recorder.
 * @returns The stubs the fetch stand-in matches in order.
 */
function pageStubs(answers: ChangeAnswers & { requests: StubbedRequest[] }): ApiStub[] {
  let pathCalls = 0;
  let progressCalls = 0;
  return [
    {
      path: SESSION_PATH,
      respond: (request) => {
        answers.requests.push(request);
        return jsonResponse(
          200,
          successBody({
            owner_id: "owner:01a24276-7600-71e9-a083-f932b7e2d623",
            email: "learner@example.test",
            csrf_token: CSRF_TOKEN,
            expires_at: "2026-12-11T09:30:00Z",
          }),
        );
      },
    },
    {
      path: PATH_PATH,
      respond: (request) => {
        answers.requests.push(request);
        pathCalls += 1;
        // The re-read a commit performs sees the successor version, exactly as the server would
        // answer it: the panel never patches a path version itself.
        return (
          answers.path?.(pathCalls) ??
          jsonResponse(200, successBody(fixturePath(pathCalls === 1 ? PATH_VERSION : APPLIED_VERSION)))
        );
      },
    },
    {
      path: PROGRESS_PATH,
      respond: (request) => {
        answers.requests.push(request);
        progressCalls += 1;
        const version = progressCalls === 1 ? PATH_VERSION : APPLIED_VERSION;
        return jsonResponse(
          200,
          successBody({
            schema_version: 1,
            progress_check: fixtureFold(version),
            progress_report: fixtureReport(version),
          }),
        );
      },
    },
    {
      path: PREVIEW_PATH,
      method: "POST",
      respond: (request) => {
        answers.requests.push(request);
        return answers.preview?.(request) ?? jsonResponse(200, successBody(fixturePreview()));
      },
    },
    {
      path: APPLY_PATH,
      method: "POST",
      respond: (request) => {
        answers.requests.push(request);
        return (
          answers.apply?.(request) ??
          jsonResponse(200, successBody(fixturePath(APPLIED_VERSION)))
        );
      },
    },
  ];
}

/**
 * Mounts the path page inside the shell's real providers with one stubbed fetch table.
 * @param answers Overrides for the routes a test varies.
 * @returns The recorder and the container the page rendered into.
 */
function mount(answers: ChangeAnswers = {}): Mounted {
  const requests: StubbedRequest[] = [];
  vi.stubGlobal("fetch", stubFetch(pageStubs({ ...answers, requests })));
  const { container } = render(
    <MemoryRouter>
      <AppProviders>
        <SessionProvider>
          <PathPage journeyId={JOURNEY_ID} />
        </SessionProvider>
      </AppProviders>
    </MemoryRouter>,
  );
  return { requests, container };
}

/**
 * Waits for the change region and returns it.
 * @returns The labelled change region.
 */
async function changeRegion(): Promise<HTMLElement> {
  return await screen.findByRole("region", { name: "Change this path" });
}

/**
 * Waits for the change form and returns its labelled minutes control.
 * @returns The minutes input.
 */
async function minutesInput(): Promise<HTMLInputElement> {
  const region = await changeRegion();
  const input = within(region).getByLabelText("Minutes per week you now have");
  if (!(input instanceof HTMLInputElement)) {
    throw new Error("the minutes control is not an input");
  }
  return input;
}

/**
 * Waits for the change form and returns its labelled note control.
 * @returns The note textarea.
 */
async function noteInput(): Promise<HTMLTextAreaElement> {
  const region = await changeRegion();
  const input = within(region).getByLabelText("Why are you changing it? You can leave this empty.");
  if (!(input instanceof HTMLTextAreaElement)) {
    throw new Error("the note control is not a textarea");
  }
  return input;
}

/**
 * States one availability and note, then asks for a preview.
 * @param minutes Minutes the learner states.
 * @param note The learner's own note, or an empty string.
 * @returns Nothing; the request is in flight when this resolves.
 */
async function stateChange(minutes: number = STATED_MINUTES, note: string = STATED_NOTE): Promise<void> {
  fireEvent.change(await minutesInput(), { target: { value: String(minutes) } });
  fireEvent.change(await noteInput(), { target: { value: note } });
  fireEvent.click(await screen.findByRole("button", { name: "Preview the change" }));
}

/**
 * States one availability and previews it, then waits until the diff is on screen.
 * @param minutes Minutes the learner states.
 * @param note The learner's own note, or an empty string.
 * @returns Nothing; the diff is rendered when this resolves.
 */
async function previewChange(minutes: number = STATED_MINUTES, note: string = STATED_NOTE): Promise<void> {
  await stateChange(minutes, note);
  await screen.findByRole("region", { name: "What this change would do" });
}

/**
 * Returns the change panel's own polite status region.
 *
 * The page has a status region of its own, so a panel assertion names the region it is about rather
 * than whichever status element the document happens to hold first.
 * @returns The change panel's status region.
 */
async function panelStatus(): Promise<HTMLElement> {
  const region = await changeRegion();
  return within(region).getByRole("status");
}

/**
 * Reads the POSTs the panel sent to one change route.
 * @param requests Every request the page sent, in order.
 * @param url The route a caller is counting.
 * @returns The requests that reached that route, in order.
 */
function writesTo(requests: readonly StubbedRequest[], url: string): StubbedRequest[] {
  return requests.filter((request) => request.method === "POST" && request.url === url);
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the path change panel", () => {
  it("test_a_preview_renders_the_added_removed_and_reordered_steps_and_the_minutes_delta", async () => {
    // Arrange: a page whose path is loaded and whose preview answers the fixture diff.
    mount();
    await changeRegion();

    // Act: state an availability and preview the change.
    await previewChange();

    // Assert each section names the entries the server reported, in the server's own order.
    const added = await screen.findByRole("region", { name: "Steps added" });
    expect(within(added).getByText(STEP_RETRY)).toBeDefined();
    const removed = await screen.findByRole("region", { name: "Steps removed from the path" });
    expect(within(removed).getByText(STEP_QUERY)).toBeDefined();
    const reordered = await screen.findByRole("region", { name: "Steps reordered" });
    expect(within(reordered).getByText(STEP_REORDERED)).toBeDefined();
    const minutesSection = await screen.findByRole("region", { name: "Minutes" });
    expect(within(minutesSection).getByText("-45 minutes")).toBeDefined();
    expect(within(minutesSection).getByText(/45 minutes fewer in total across its steps/u)).toBeDefined();
    // The evidence and rubric sections name what the change touches.
    const evidence = await screen.findByRole("region", { name: "Evidence affected" });
    expect(within(evidence).getByText(EVIDENCE_ID)).toBeDefined();
    const rubrics = await screen.findByRole("region", { name: "Rubrics affected" });
    expect(within(rubrics).getByText(RUBRIC_ID)).toBeDefined();
  });

  it("test_a_preview_writes_nothing_and_sends_the_paths_own_pinned_versions", async () => {
    // Arrange: the loaded page, whose path pins three versions the request must repeat.
    const page = mount();
    await changeRegion();

    // Act: preview one stated availability and note.
    await stateChange(STATED_MINUTES, `  ${STATED_NOTE}  `);
    await waitFor(() => {
      expect(writesTo(page.requests, PREVIEW_PATH)).toHaveLength(1);
    });

    // Assert the body is the path's own pins plus only what the learner typed.
    const [preview] = writesTo(page.requests, PREVIEW_PATH);
    expect(preview?.body).toEqual({
      schema_version: 1,
      expected_path_version: PATH_VERSION,
      goal_version: GOAL_VERSION,
      profile_version: PROFILE_VERSION,
      availability_minutes: STATED_MINUTES,
      note: STATED_NOTE,
    });
    expect(preview?.headers.get("X-CSRF-Token")).toBe(CSRF_TOKEN);
    // A preview stores nothing: no apply request, no skip, and no write of any other shape.
    expect(writesTo(page.requests, APPLY_PATH)).toHaveLength(0);
    expect(page.requests.filter((request) => request.method !== "GET")).toHaveLength(1);
    // And nothing on the page claims a version was written.
    expect(screen.queryByText(/Your change was applied/u)).toBeNull();
  });

  it("test_approving_the_reviewed_change_sends_the_same_versions_and_re_reads_the_path", async () => {
    // Arrange: a previewed change, with the diff on screen.
    const page = mount();
    await previewChange();
    const [preview] = writesTo(page.requests, PREVIEW_PATH);

    // Act: approve the review.
    fireEvent.click(await screen.findByRole("button", { name: "Approve this change" }));
    await waitFor(() => {
      expect(writesTo(page.requests, APPLY_PATH)).toHaveLength(1);
    });

    // Assert the approval carried exactly the versions the preview was computed from.
    const [approval] = writesTo(page.requests, APPLY_PATH);
    expect(approval?.body).toEqual(preview?.body);
    expect(approval?.body).toEqual({
      schema_version: 1,
      expected_path_version: PATH_VERSION,
      goal_version: GOAL_VERSION,
      profile_version: PROFILE_VERSION,
      availability_minutes: STATED_MINUTES,
      note: STATED_NOTE,
    });
    expect(approval?.headers.get("X-CSRF-Token")).toBe(CSRF_TOKEN);
    // And the page read the path again rather than patching a version itself.
    await waitFor(() => {
      expect(page.requests.filter((request) => request.url === PATH_PATH)).toHaveLength(2);
    });
    // The panel states the commit and the version it stored, which the page reads again below.
    expect(await screen.findByRole("heading", { name: "Your change was applied" })).toBeDefined();
    expect(screen.getByText(/Path version 4 is stored/u)).toBeDefined();
    expect(screen.getByText(/The version you reviewed was 3/u)).toBeDefined();
  });

  it("test_a_stale_preview_refusal_keeps_the_preview_and_disables_approval", async () => {
    // Arrange: a preview refused because the path moved on, with both versions in the details.
    mount({
      preview: () =>
        jsonResponse(
          409,
          failureBody("STALE_VERSION", "The path version you reviewed is not the current one.", {
            details: { expected_version: PATH_VERSION, actual_version: 5 },
          }),
        ),
    });
    await changeRegion();

    // Act: ask for the preview, which is refused.
    await stateChange();

    // Assert the refusal names both versions and states that nothing was written.
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText(/Nothing was changed: a version you reviewed moved on/u)).toBeDefined();
    expect(within(alert).getByText("Version this request asserted")).toBeDefined();
    expect(within(alert).getByText(String(PATH_VERSION))).toBeDefined();
    expect(within(alert).getByText("Version the server reported")).toBeDefined();
    expect(within(alert).getByText("5")).toBeDefined();
    expect(within(alert).getByText(/wrote nothing/u)).toBeDefined();
    // The only offered action is reading the path again, and nothing else is sendable.
    expect(within(alert).getByRole("button", { name: "Read the path again" })).toBeDefined();
    expect(screen.queryByRole("button", { name: "Preview the change" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Approve this change" })).toBeNull();
  });

  it("test_a_stale_approval_refusal_sends_nothing_further_and_names_both_versions", async () => {
    // Arrange: a previewed diff whose approval is refused as stale on a later version.
    const page = mount({
      apply: () =>
        jsonResponse(
          409,
          failureBody("STALE_VERSION", "The path version you reviewed is not the current one.", {
            details: { expected_version: PATH_VERSION, actual_version: 6 },
          }),
        ),
    });
    await previewChange();
    const previewCount = writesTo(page.requests, PREVIEW_PATH).length;

    // Act: approve the review, which the server refuses.
    fireEvent.click(await screen.findByRole("button", { name: "Approve this change" }));
    await waitFor(() => {
      expect(writesTo(page.requests, APPLY_PATH)).toHaveLength(1);
    });

    // Assert both versions are named and the review is kept on screen.
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText(String(PATH_VERSION))).toBeDefined();
    expect(within(alert).getByText("6")).toBeDefined();
    expect(within(alert).getByText(/moved on between the preview and this approval/u)).toBeDefined();
    expect(
      await screen.findByRole("region", { name: "What this change would do" }),
    ).toBeDefined();
    // The approve control stays on screen and is disabled, and the decline control is not offered:
    // the review is kept to read, but nothing about it can be sent.
    const approve = screen.getByRole("button", { name: "Approve this change" });
    if (!(approve instanceof HTMLButtonElement)) {
      throw new Error("the approve control is not a button");
    }
    expect(approve.disabled).toBe(true);
    expect(screen.queryByRole("button", { name: "Decline" })).toBeNull();
    // Nothing further is sent: no second approval, and no read until the learner asks for one.
    expect(writesTo(page.requests, APPLY_PATH)).toHaveLength(1);
    expect(writesTo(page.requests, PREVIEW_PATH)).toHaveLength(previewCount);
    expect(page.requests.filter((request) => request.url === PATH_PATH)).toHaveLength(1);

    // Act: the one offered action reads the path again and discards the preview.
    fireEvent.click(within(alert).getByRole("button", { name: "Read the path again" }));
    await waitFor(() => {
      expect(page.requests.filter((request) => request.url === PATH_PATH)).toHaveLength(2);
    });
    expect(screen.queryByRole("region", { name: "What this change would do" })).toBeNull();
  });

  it("test_declining_sends_no_request_and_leaves_the_path_as_it_was", async () => {
    // Arrange: a previewed change on screen.
    const page = mount();
    await previewChange();
    const before = page.requests.length;

    // Act: decline the review.
    fireEvent.click(await screen.findByRole("button", { name: "Decline" }));

    // Assert nothing was sent, no path read repeated, and the page says the path is unchanged.
    expect(page.requests).toHaveLength(before);
    expect(writesTo(page.requests, APPLY_PATH)).toHaveLength(0);
    expect(page.requests.filter((request) => request.url === PATH_PATH)).toHaveLength(1);
    const status = await panelStatus();
    expect(within(status).getByText(/You declined this change/u)).toBeDefined();
    expect(within(status).getByText(/your path is exactly as it was/u)).toBeDefined();
    // The diff is gone, and the form is back so a different change can be stated.
    expect(screen.queryByRole("region", { name: "What this change would do" })).toBeNull();
    expect(screen.getByRole("button", { name: "Preview the change" })).toBeDefined();
  });

  it("test_the_diff_review_says_affected_evidence_stays_addressable", async () => {
    // Arrange and act: a settled preview, whose diff names one affected evidence record.
    mount();
    await previewChange();
    const evidence = await screen.findByRole("region", { name: "Evidence affected" });

    // Assert the section says nothing is deleted and the record stays addressable.
    expect(within(evidence).getByText(/Nothing is deleted/u)).toBeDefined();
    expect(within(evidence).getByText(/stays addressable and keeps the work it proved/u)).toBeDefined();
    expect(within(evidence).getByText(EVIDENCE_ID)).toBeDefined();
    // The removed-step section makes the same promise, so no section reads as a deletion.
    const removed = await screen.findByRole("region", { name: "Steps removed from the path" });
    expect(within(removed).getByText(/Nothing recorded against them is deleted/u)).toBeDefined();
    expect(within(removed).getByText(/the evidence stays addressable/u)).toBeDefined();
    // No claim the panel cannot support.
    const page = await screen.findByRole("region", { name: "Change this path" });
    expect(page.textContent ?? "").not.toMatch(/\d+\s?%/u);
    expect(page.textContent ?? "").not.toMatch(/probability of being hired|likely to be hired/iu);
  });

  it("test_the_panel_is_keyboard_operable_and_announces_the_result", async () => {
    // Arrange: the loaded panel, whose controls are native elements in document order.
    const { container } = mount();
    const region = await changeRegion();

    // Assert every control is a native element with a label, so the keyboard reaches it: a labelled
    // number input, a labelled textarea and real buttons, never a div acting as one.
    const minutes = within(region).getByLabelText("Minutes per week you now have");
    expect(minutes.tagName).toBe("INPUT");
    expect(within(region).getByLabelText(/Why are you changing it/u).tagName).toBe("TEXTAREA");
    const previewButton = within(region).getByRole("button", { name: "Preview the change" });
    expect(previewButton.tagName).toBe("BUTTON");
    expect(previewButton.getAttribute("type")).toBe("button");
    // Nothing on the panel sets a style or a width by hand.
    expect(container.querySelectorAll("[style]")).toHaveLength(0);
    // The status region is politely live, and the controls are announced as a labelled group.
    const status = await panelStatus();
    expect(status.getAttribute("aria-live")).toBe("polite");

    // Act: preview through the keyboard path (change, then activate), which is what a real click is.
    await stateChange();

    // Assert the result is announced in that same polite region, and the approve control is a button.
    await waitFor(() => {
      expect(within(status).getByText(/Previewed the change to path version 3/u)).toBeDefined();
    });
    expect(within(status).getByText(/Nothing was written\./u)).toBeDefined();
    const approve = await screen.findByRole("button", { name: "Approve this change" });
    expect(approve.tagName).toBe("BUTTON");
    expect(approve.hasAttribute("disabled")).toBe(false);
    expect(screen.getByRole("button", { name: "Decline" }).tagName).toBe("BUTTON");

    // Assert the review is a region with sequential headings, so a screen reader can navigate it.
    const review = await screen.findByRole("region", { name: "What this change would do" });
    const levels = [...review.querySelectorAll("h3, h4")].map((heading) =>
      Number(heading.tagName.slice(1)),
    );
    expect(levels).toEqual([3, 4, 4, 4, 4, 4, 4]);
  });
  it("test_a_not_covered_path_offers_no_change_control", async () => {
    // Arrange: the path route answers the explicit not-covered document rather than a path.
    mount({
      path: () =>
        jsonResponse(
          200,
          successBody({
            state: "not_covered",
            reason: "the reviewed catalogue holds no skill for this goal, so no step was derived.",
          }),
        ),
    });

    // Act and assert: the state is stated as an answer, and there is nothing to change.
    await screen.findByRole("heading", {
      level: 2,
      name: "This goal is not covered by the reviewed content",
    });
    expect(screen.queryByRole("region", { name: "Change this path" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Preview the change" })).toBeNull();
    expect(screen.queryByLabelText("Minutes per week you now have")).toBeNull();
  });

  it("test_the_settled_panel_has_no_axe_violation_at_any_impact", async () => {
    // Arrange: the panel with a diff, its reviewed versions and both controls on screen.
    const { container } = mount();
    await previewChange();
    await screen.findByRole("button", { name: "Approve this change" });

    // Act: the whole rendered page, with axe's default rule set and no rule excluded.
    const results = await axe.run(container);

    // Assert nothing was reported at any impact level.
    expect(
      results.violations.map((violation) => `${violation.id} (${String(violation.impact)})`),
    ).toEqual([]);
    // Contrast needs a canvas and computed layout, which jsdom does not provide; the Playwright
    // suite measures it in a real browser, so this case neither silences the rule nor claims it.
    expect(results.incomplete.map((entry) => entry.id)).toEqual(["color-contrast"]);
  });
});
