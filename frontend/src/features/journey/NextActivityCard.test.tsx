import { render, screen } from "@testing-library/react";
import { RouterProvider, createMemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { NextActivityCard } from "./NextActivityCard";
import type { RecommendationFacts, RecommendationView } from "./journeyRecommendation";

/**
 * Acceptance tests for the next-activity card.
 *
 * The card renders a state the page already decided, so each case mounts one state and proves what
 * a reader sees: the activity's own title, its planned minutes, the report's reason and exactly one
 * filled action. Every value is synthetic, and the launch address is written out in full rather than
 * read back from the producer, so an assertion pins the address a link must carry.
 */

/** Synthetic activity identifier the report recommends. */
const ACTIVITY_ID = "activity:01a24276-7a00-7000-8000-000000000001";

/** Approved plan version the recommendation is pinned to. */
const PLAN_VERSION = 2;

/** Title the progress report published for the recommendation. */
const TITLE = "Review one stored passage before publishing";

/** Minutes the plan schedules, which the card always labels as planned. */
const MINUTES = 50;

/** Reason the runtime published for recommending this activity. */
const REASON = "It is the next schedulable activity for this objective, and it is not completed.";

/** The exact launch the producer writes for this activity and plan version. */
const LAUNCH = `/app/journey/notebook?activity=${encodeURIComponent(ACTIVITY_ID)}&plan=${String(PLAN_VERSION)}`;

/**
 * Builds the display facts every recommendation state shares.
 * @returns The facts the card renders from the report.
 */
function facts(): RecommendationFacts {
  return {
    activityId: ACTIVITY_ID,
    planVersion: PLAN_VERSION,
    title: TITLE,
    minutes: MINUTES,
    reason: REASON,
  };
}

/**
 * Mounts the card at the journey address with the destinations its links name.
 *
 * A real router is used rather than a mocked `Link`, so an assertion reads the address the anchor
 * actually carries.
 * @param recommendation The state the page decided.
 */
function mount(recommendation: RecommendationView): void {
  const router = createMemoryRouter(
    [
      {
        path: "/app/journey",
        element: <NextActivityCard recommendation={recommendation} />,
      },
      { path: "/app/journey/plan", element: <h1>Plan</h1> },
      { path: "/app/journey/path", element: <h1>Path and progress</h1> },
      { path: "/app/journey/notebook", element: <h1>Notebook and tutor</h1> },
    ],
    { initialEntries: ["/app/journey"] },
  );
  render(<RouterProvider router={router} />);
}

describe("NextActivityCard", () => {
  it("shows title, planned time, reason and the exact launch for an assessable recommendation", () => {
    // Arrange: the activities read proved the recommendation carries a frozen rubric.
    mount({ kind: "assessable", ...facts(), activityType: "exercise" });

    // Assert: the section is named by its heading, and the report's facts are stated verbatim.
    expect(screen.getByRole("region", { name: TITLE })).toBeDefined();
    expect(screen.getByText("Next activity")).toBeDefined();
    expect(screen.getByRole("heading", { level: 2, name: TITLE })).toBeDefined();
    expect(screen.getByText("50 min planned · Exercise")).toBeDefined();
    expect(screen.getByText(REASON)).toBeDefined();

    // Assert: one filled action, carrying the exact producer address for this activity and version.
    const actions = screen.getAllByRole("link");
    expect(actions).toHaveLength(1);
    expect(actions[0]?.textContent).toBe("Continue learning");
    expect(actions[0]?.getAttribute("href")).toBe(LAUNCH);
  });

  it("explains the missing lesson for a reading and offers the path and the notebook", () => {
    // Arrange: the plan schedules a reading, so no rubric was frozen for it.
    mount({ kind: "unassessable", ...facts(), activityType: "reading", minutes: 20 });

    // Assert: the settled status line, with the stored type and the planned minutes.
    expect(screen.getByText("20 min planned · Reading")).toBeDefined();
    expect(screen.getByText("Notebook has no assessed lesson for this reading.")).toBeDefined();

    // Assert: Path is the one filled action, and the same launch is still offered as a quiet link.
    expect(screen.getByRole("link", { name: "Open your path" }).getAttribute("href")).toBe(
      "/app/journey/path",
    );
    expect(screen.getByRole("link", { name: "Read it in Notebook" }).getAttribute("href")).toBe(
      LAUNCH,
    );
    expect(screen.queryByRole("link", { name: "Continue learning" })).toBeNull();
  });

  it("offers the plan and no launch when the recommendation could not be verified", () => {
    // Arrange: the activities read failed, so the page cannot prove what Notebook would open.
    mount({ kind: "unverified", ...facts() });

    // Assert: the status says what could not be checked, and the one action opens the plan.
    expect(
      screen.getByText("This activity could not be verified against your approved plan."),
    ).toBeDefined();
    const actions = screen.getAllByRole("link");
    expect(actions).toHaveLength(1);
    expect(actions[0]?.textContent).toBe("Open your plan");
    expect(actions[0]?.getAttribute("href")).toBe("/app/journey/plan");

    // Assert: no launch address is rendered at all for an activity that was not verified.
    expect(document.querySelector(`a[href="${LAUNCH}"]`)).toBeNull();
  });

  it("offers no action while the recommendation is still being checked", () => {
    // Arrange: the activities read is in flight, so nothing has been verified or refused yet.
    mount({ kind: "pending", ...facts() });

    // Assert: the title, the planned minutes and the reason are stated, and nothing can be opened.
    expect(screen.getByRole("heading", { level: 2, name: TITLE })).toBeDefined();
    expect(screen.getByText("50 min planned")).toBeDefined();
    expect(screen.getByText(REASON)).toBeDefined();
    expect(
      screen.getByText("Checking this activity against your approved plan."),
    ).toBeDefined();
    expect(screen.queryAllByRole("link")).toHaveLength(0);
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });

  it("states that the approved plan schedules nothing to continue when no activity is recommended", () => {
    // Arrange: the progress report returned a null recommendation, which is the route's own answer.
    mount({ kind: "none" });

    // Assert: the card states the absence and offers the one action that explains the plan.
    expect(
      screen.getByText("Your approved plan schedules no activity to continue."),
    ).toBeDefined();
    const actions = screen.getAllByRole("link");
    expect(actions).toHaveLength(1);
    expect(actions[0]?.textContent).toBe("Open your plan");
    expect(actions[0]?.getAttribute("href")).toBe("/app/journey/plan");
  });
});
