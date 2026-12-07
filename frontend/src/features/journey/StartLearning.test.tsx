import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { RouterProvider, createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "../../app/providers";
import type { Goal, GoalType } from "../../api/goal";
import type { JourneyDetail } from "../../api/client";
import type { components } from "../../api/generated";
import {
  failureBody,
  jsonResponse,
  journeyDetail,
  JOURNEY_ID,
  metaResponse,
  SESSION_VIEW,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import type { ApiStub, StubbedRequest } from "../../test/apiStubs";
import { SessionProvider } from "../auth/SessionProvider";
import { StartLearning } from "./StartLearning";

/**
 * Acceptance tests for the one-click start card, stubbed at the fetch boundary.
 *
 * Every value is synthetic: the journey, the goal, the plan identifier and the two versions are
 * invented, and the routes answer in the envelope shape the contract publishes. No module of the
 * card is mocked, so an assertion is about what the card does with documents the client can read.
 *
 * The eight cases are the card's acceptance. They prove the enablement rule per goal kind, the two
 * writes the click sends (in order, with a fresh replay key each and `acknowledge_uncovered: false`),
 * the three refusals that must stop the card and send the learner to the plan page with nothing else
 * written, and the one answer that opens the notebook. No case lets the card acknowledge an
 * uncovered objective for the learner, retry a refusal or claim a success the server did not send.
 */

/** Path of the journey's goal read and write. */
const GOAL_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/goal`;

/** Path of the journey's plan collection, which generation writes to. */
const PLANS_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/plans`;

/** Version the draft is filed at by the default generation answer. */
const DRAFT_VERSION = 1;

/** Version the approval commits; the route supersedes the draft with it. */
const ACTIVE_VERSION = 2;

/** UUID shape a replay key must have, as both write routes document it. */
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** The journey the card is handed, as the page read it. */
const JOURNEY: JourneyDetail = journeyDetail({ version: 3 });

/**
 * Builds one goal version of one kind.
 * @param type The goal kind this journey states.
 * @returns The goal document the route publishes.
 */
function goalOf(type: GoalType): Goal {
  return {
    schema_version: 1,
    type,
    title: "Backend service engineer",
    outcome: "Design, ship and operate one documented HTTP service.",
    job_snapshot_ref: type === "role" ? "source:0190f420-5000-7000-8000-abcdefabcdef" : null,
    template_slug: type === "role" ? null : "reviewed-template",
    template_version: type === "role" ? null : 1,
    graph_version: "knowledge-graph/v1",
    version: 4,
    targets: [],
  };
}

/** The generation receipt the default answer commits. */
const GENERATION_RECEIPT: components["schemas"]["PlanGenerationReceipt"] = {
  schema_version: 1,
  run_id: "run:0190f500-1000-7000-8000-abcdefabcdef",
  plan_id: "plan:0190f500-2000-7000-8000-abcdefabcdef",
  plan_version: DRAFT_VERSION,
  week_count: 3,
  activity_count: 4,
  scheduled_minutes: 270,
  replayed: false,
};

/** The approval receipt the default answer commits. */
const APPROVAL_RECEIPT: components["schemas"]["PlanApprovalReceipt"] = {
  schema_version: 1,
  run_id: "run:0190f500-3000-7000-8000-abcdefabcdef",
  plan_id: GENERATION_RECEIPT.plan_id,
  plan_version: ACTIVE_VERSION,
  previous_version: DRAFT_VERSION,
  acknowledge_uncovered: false,
  replayed: false,
};

/** What one mounted card asked for, so a test can assert what was not sent as well. */
type Recorder = {
  /** Every request the card sent, in order. */
  readonly requests: StubbedRequest[];
};

/** The answers a test may override, one route each. */
type Answers = {
  /** Answer of the goal read; the default is a role goal. */
  readonly goal?: () => Response;
  /** Answer of the generation write; the default commits the draft receipt. */
  readonly generate?: () => Response;
  /** Answer of the approval write; the default commits the approved receipt. */
  readonly approve?: () => Response;
};

/**
 * Builds the stub table one mounted card reads from.
 *
 * The session and metadata answers are present because the card is rendered inside the shell's own
 * providers, which is how the application mounts it; the card itself reads neither.
 * @param answers Overrides for the routes a test varies, and the recorder requests are kept in.
 * @returns The stub table `stubFetch` matches by method and path.
 */
function cardStubs(answers: Answers & Recorder): readonly ApiStub[] {
  return [
    { path: "/api/v1/meta", respond: metaResponse },
    { path: "/api/v1/auth/session", respond: () => jsonResponse(200, successBody(SESSION_VIEW)) },
    {
      path: GOAL_PATH,
      respond: (request) => {
        answers.requests.push(request);
        return answers.goal?.() ?? jsonResponse(200, successBody(goalOf("role")));
      },
    },
    {
      path: PLANS_PATH,
      method: "POST",
      respond: (request) => {
        answers.requests.push(request);
        return (
          answers.generate?.() ?? jsonResponse(200, successBody(GENERATION_RECEIPT))
        );
      },
    },
    {
      path: `${PLANS_PATH}/${String(DRAFT_VERSION)}/approve`,
      method: "POST",
      respond: (request) => {
        answers.requests.push(request);
        return answers.approve?.() ?? jsonResponse(200, successBody(APPROVAL_RECEIPT));
      },
    },
  ];
}

/**
 * Mounts the card on the notebook and plan addresses of the real route table.
 *
 * The card navigates, so the mount uses the application's own providers plus a memory router whose
 * two destinations are marked by a heading; a refusal and a commit are then distinguished by the
 * address the card moved to rather than by a mocked `navigate`.
 * @param answers Overrides for the routes a test varies.
 * @returns The router, the recorder and the rendered container.
 */
function mount(answers: Answers = {}): {
  readonly router: ReturnType<typeof createMemoryRouter>;
  readonly requests: StubbedRequest[];
} {
  const requests: StubbedRequest[] = [];
  vi.stubGlobal("fetch", stubFetch(cardStubs({ ...answers, requests })));
  const router = createMemoryRouter(
    [
      {
        path: "/app/journey",
        element: (
          <AppProviders>
            <SessionProvider>
              <StartLearning csrfToken={SESSION_VIEW.csrf_token} journey={JOURNEY} />
            </SessionProvider>
          </AppProviders>
        ),
      },
      { path: "/app/journey/plan", element: <h1>Plan</h1> },
      { path: "/app/journey/notebook", element: <h1>Notebook and tutor</h1> },
      { path: "/app/journey/goal", element: <h1>Goal and gap</h1> },
    ],
    { initialEntries: ["/app/journey"] },
  );
  render(<RouterProvider router={router} />);
  return { router, requests };
}

/**
 * Reads the one action the card offers.
 * @returns The button element.
 */
async function startButton(): Promise<HTMLButtonElement> {
  return (await screen.findByRole("button", { name: "Start learning" })) as HTMLButtonElement;
}

/**
 * Reads the status the card announces.
 * @returns The status element, which is the card's one live region.
 */
function status(): HTMLElement {
  return screen.getByRole("status");
}

/**
 * Waits for the address to reach one destination.
 * @param router The mounted router.
 * @param pathname The address the card must move to.
 */
async function expectAddress(
  router: ReturnType<typeof createMemoryRouter>,
  pathname: string,
): Promise<void> {
  await waitFor(() => {
    expect(router.state.location.pathname).toBe(pathname);
  }, { timeout: 4000 });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("StartLearning", () => {
  it("test_the_action_is_enabled_for_a_role_goal_and_states_that_the_click_is_the_approval", async () => {
    // Arrange
    mount();

    // Act
    const button = await startButton();

    // Assert: the one control is enabled and says in words what activating it decides.
    await waitFor(() => {
      expect(button.disabled).toBe(false);
    }, { timeout: 4000 });
    expect(screen.getByText(/This click is the approval/i)).toBeDefined();
    expect(screen.getAllByRole("button")).toHaveLength(1);
  });

  it.each(["project", "new_stack"] as const)(
    "test_the_action_is_disabled_with_its_reason_for_a_%s_goal",
    async (type) => {
      // Arrange: the journey's goal is a reviewed-template kind the starter planner cannot plan.
      const { requests } = mount({
        goal: () => jsonResponse(200, successBody(goalOf(type))),
      });

      // Act
      const button = await startButton();
      await waitFor(() => {
        expect(button.disabled).toBe(true);
      }, { timeout: 4000 });

      // Assert: the reason is stated and referenced by the control, and no plan was written.
      const reason = screen.getByText(/cannot be planned from a .* goal yet/i);
      const describedBy = button.getAttribute("aria-describedby") ?? "";
      expect(describedBy.split(" ")).toContain(reason.id);
      expect(requests.filter((request) => request.method === "POST")).toHaveLength(0);
      fireEvent.click(button);
      expect(requests.filter((request) => request.method === "POST")).toHaveLength(0);
    },
  );

  it("test_the_action_is_disabled_with_a_goal_link_when_no_goal_exists", async () => {
    // Arrange: the documented `NOT_FOUND` a journey without a goal answers with.
    const { requests } = mount({
      goal: () => jsonResponse(404, failureBody("NOT_FOUND", "No goal is visible for this journey.")),
    });

    // Act
    const button = await startButton();
    await waitFor(() => {
      expect(button.disabled).toBe(true);
    }, { timeout: 4000 });

    // Assert: the link is a real anchor at the goal page, and nothing was written.
    const link = screen.getByRole("link", { name: "Review your goal and its targets" });
    expect(link.getAttribute("href")).toBe("/app/journey/goal");
    expect(requests.some((request) => request.method === "POST")).toBe(false);
  });

  it("test_the_click_generates_then_approves_with_acknowledge_uncovered_false", async () => {
    // Arrange
    const { requests } = mount();
    const button = await startButton();
    await waitFor(() => {
      expect(button.disabled).toBe(false);
    }, { timeout: 4000 });

    // Act
    fireEvent.click(button);

    // Assert: one generation at the journey version the page read, then one approval of the draft
    // version the receipt named, each with its own fresh key and nothing acknowledged.
    await waitFor(() => {
      expect(requests.filter((request) => request.method === "POST")).toHaveLength(2);
    }, { timeout: 4000 });
    const writes = requests.filter((request) => request.method === "POST");
    const [generation, approval] = writes;
    expect(generation?.url).toBe(PLANS_PATH);
    expect(generation?.body).toEqual({ schema_version: 1, expected_journey_version: JOURNEY.version });
    expect(generation?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(generation?.headers.get("Idempotency-Key")).toMatch(UUID_PATTERN);
    expect(approval?.url).toBe(`${PLANS_PATH}/${String(DRAFT_VERSION)}/approve`);
    expect(approval?.body).toEqual({
      schema_version: 1,
      expected_version: DRAFT_VERSION,
      acknowledge_uncovered: false,
    });
    expect(approval?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(approval?.headers.get("Idempotency-Key")).toMatch(UUID_PATTERN);
    expect(approval?.headers.get("Idempotency-Key")).not.toBe(
      generation?.headers.get("Idempotency-Key"),
    );
  });

  it("test_a_policy_refusal_routes_to_the_plan_page_and_writes_nothing_further", async () => {
    // Arrange: the draft carries objectives the learner has not acknowledged, so the route refuses.
    const { router, requests } = mount({
      approve: () =>
        jsonResponse(
          422,
          failureBody(
            "POLICY_REJECTED",
            "The plan leaves an objective uncovered and it was not acknowledged.",
          ),
        ),
    });
    const button = await startButton();
    await waitFor(() => {
      expect(button.disabled).toBe(false);
    }, { timeout: 4000 });

    // Act
    fireEvent.click(button);

    // Assert: the refusal is announced with its code, the plan page opens, and no second approval
    // was sent — the card never acknowledges on the learner's behalf and never retries.
    await waitFor(() => {
      expect(status().textContent).toContain("POLICY_REJECTED");
    }, { timeout: 4000 });
    await expectAddress(router, "/app/journey/plan");
    expect(requests.filter((request) => request.method === "POST")).toHaveLength(2);
    expect(screen.getByRole("heading", { level: 1, name: "Plan" })).toBeDefined();
  });

  it("test_a_stale_outcome_routes_to_the_plan_page_without_a_second_attempt", async () => {
    // Arrange: the journey moved on after this page read it, so generation is refused as stale.
    const { router, requests } = mount({
      generate: () =>
        jsonResponse(
          409,
          failureBody(
            "STALE_VERSION",
            "The record changed since it was read; reload the current version and retry.",
            { retryable: true, details: { expected_version: JOURNEY.version, actual_version: 4 } },
          ),
        ),
    });
    const button = await startButton();
    await waitFor(() => {
      expect(button.disabled).toBe(false);
    }, { timeout: 4000 });

    // Act
    fireEvent.click(button);

    // Assert: the stale refusal is announced and the plan page opens with one write only.
    await waitFor(() => {
      expect(status().textContent).toContain("STALE_VERSION");
    }, { timeout: 4000 });
    await expectAddress(router, "/app/journey/plan");
    expect(requests.filter((request) => request.method === "POST")).toHaveLength(1);
    expect(requests.some((request) => request.url.endsWith("/approve"))).toBe(false);
  });

  it("test_a_generation_failure_shows_the_plan_page_error_and_creates_no_plan", async () => {
    // Arrange: the provider is unavailable, so no draft is filed.
    const { router, requests } = mount({
      generate: () =>
        jsonResponse(
          503,
          failureBody("PROVIDER_UNAVAILABLE", "The planning service is unavailable.", {
            retryable: true,
          }),
        ),
    });
    const button = await startButton();
    await waitFor(() => {
      expect(button.disabled).toBe(false);
    }, { timeout: 4000 });

    // Act
    fireEvent.click(button);

    // Assert: the server's own sentence and code are announced, the plan page opens onto its own
    // error, the approval was never sent, and the recorder proves no plan was created.
    await waitFor(() => {
      expect(status().textContent).toContain("The planning service is unavailable.");
    }, { timeout: 4000 });
    const announced = status().textContent ?? "";
    expect(announced).toContain("PROVIDER_UNAVAILABLE");
    expect(announced).toContain("Nothing was approved");
    await expectAddress(router, "/app/journey/plan");
    expect(requests.filter((request) => request.method === "POST")).toHaveLength(1);
  });

  it("test_the_approved_plan_routes_to_the_notebook", async () => {
    // Arrange
    const { router } = mount();
    const button = await startButton();
    await waitFor(() => {
      expect(button.disabled).toBe(false);
    }, { timeout: 4000 });

    // Act
    fireEvent.click(button);

    // Assert: the committed version is announced and the notebook opens to choose its own activity.
    await waitFor(() => {
      expect(status().textContent).toContain(`Plan version ${String(ACTIVE_VERSION)} is active`);
    }, { timeout: 4000 });
    const announced = status().textContent ?? "";
    expect(announced).toContain("recommended or first assessable activity");
    await expectAddress(router, "/app/journey/notebook");
    expect(screen.getByRole("heading", { level: 1, name: "Notebook and tutor" })).toBeDefined();
  });
});
