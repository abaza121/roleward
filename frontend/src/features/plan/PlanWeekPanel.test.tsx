import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type {
  PlanDocument,
  PlanSectionContent,
  PlanVersionRead,
  PlanVersionSummary,
} from "../../api/plans";
import { PlanWeekPanel } from "./PlanWeekPanel";

/**
 * Component tests for the plan page's opening region.
 *
 * The panel renders a decision it is handed, so these tests build the two reads directly: one
 * synthetic summary and one synthetic document. Every value is invented — a repeated digit stands in
 * for the content hash — and the panel is mounted on its own, without the page, the session or a
 * network stub, because its only contract is the summary and document it is given.
 */

/** Lineage identifier the synthetic version belongs to. */
const PLAN_ID = "plan:0190f3a0-4000-7000-8000-abcdefabcdef";

/** The version the fixtures describe. */
const VERSION = 3;

/** A synthetic content hash: a repeated digit, not a hash of anything. */
const CONTENT_HASH = "a".repeat(64);

/** The narrative the roadmap section carries. */
const NARRATIVE =
  "Start with the replay-safe handler, then write the regression test before the deployment " +
  "walkthrough so the order of work stays within the capacity the plan declared.";

/**
 * Words the panel may not print.
 *
 * The product cannot judge a person, so the opening region makes no completion, mastery, readiness
 * or score claim, and names no hiring probability. Each pattern matches a whole word so an ordinary
 * word such as "reading" does not trip a fragment.
 */
const FORBIDDEN_CLAIMS: readonly RegExp[] = [
  /\bcompletion\b/iu,
  /\bmastery\b/iu,
  /\bmaster\b/iu,
  /\breadiness\b/iu,
  /\bscore\b/iu,
  /\bpercent\b/iu,
  /\bpercentage\b/iu,
  /\bprobability\b/iu,
  /\bhiring\b/iu,
];

/**
 * Builds the synthetic summary the panel restates.
 * @param overrides Members to replace in the default summary.
 * @returns The summary as the collection route publishes it.
 */
function summary(overrides: Partial<PlanVersionSummary> = {}): PlanVersionSummary {
  return {
    schema_version: 1,
    plan_id: PLAN_ID,
    version: VERSION,
    approval_state: "proposed",
    input_versions: [{ schema_version: 1, kind: "job", version: 2 }],
    week_count: 3,
    activity_count: 4,
    scheduled_minutes: 270,
    total_cap_minutes: 900,
    week_capacity_minutes: [300, 240, 180],
    uncovered_objectives: [],
    ...overrides,
  };
}

/**
 * Builds the weekly-roadmap section of a synthetic document.
 * @param narrative The narrative the section carries, or null when it carries none.
 * @returns The section entry as the version read publishes it.
 */
function roadmapSection(narrative: string | null): PlanSectionContent {
  return {
    schema_version: 1,
    section: "weekly_roadmap",
    markdown: "## 2. Weekly roadmap\n\n| Week | Capacity (minutes) |\n| --- | --- |\n| 1 | 300 |",
    narrative,
  };
}

/**
 * Builds a stored document carrying the sections it is given, in that order.
 * @param sections Section entries the document publishes.
 * @returns The document as the version read publishes it.
 */
function documentWith(sections: readonly PlanSectionContent[]): PlanDocument {
  return {
    schema_version: 1,
    plan_id: PLAN_ID,
    plan_version: VERSION,
    markdown: "# Preparation plan\n",
    sections: [...sections],
    appendices: [],
    content_hash: CONTENT_HASH,
  };
}

/**
 * Builds the version read the panel is handed.
 * @param document The document filed for the version, or null when none is filed.
 * @param plan The summary of the version.
 * @returns The read as the version route publishes it.
 */
function read(
  document: PlanDocument | null,
  plan: PlanVersionSummary = summary(),
): PlanVersionRead {
  return { schema_version: 1, plan, document };
}

/**
 * Renders the panel with the roadmap section carrying the synthetic narrative.
 * @returns The rendered container.
 */
function renderPanel(): HTMLElement {
  const { container } = render(
    <PlanWeekPanel read={read(documentWith([roadmapSection(NARRATIVE)]))} summary={summary()} />,
  );
  return container;
}

describe("PlanWeekPanel", () => {
  it("names the version, its state and the week the plan starts with", () => {
    renderPanel();

    expect(
      screen.getByRole("heading", { level: 2, name: "Where this plan starts" }),
    ).toBeTruthy();
    const panel = screen.getByRole("region", { name: "Where this plan starts" });
    expect(panel.textContent).toContain("Version 3 — draft awaiting your decision");
    expect(panel.textContent).toContain("Week 1 holds 300 minutes");
  });

  it("restates the declared weekly commitment without deriving a pace", () => {
    renderPanel();

    const panel = screen.getByRole("region", { name: "Where this plan starts" });
    expect(panel.textContent).toContain("spans 3 weeks");
    expect(panel.textContent).toContain("schedules 270 minutes in total");
    expect(panel.textContent).toContain("Week 1 holds 300 minutes");

    // No pace and no second week's figure: the panel restates the summary and computes nothing.
    const text = panel.textContent ?? "";
    expect(text).not.toMatch(/per week|a week|weekly average|average/iu);
    expect(text).not.toContain("90 minutes");
    expect(text).not.toContain("Week 2");
  });

  it("renders the roadmap section's narrative verbatim", () => {
    renderPanel();

    const panel = screen.getByRole("region", { name: "Where this plan starts" });
    expect(within(panel).getByText(NARRATIVE)).toBeTruthy();
    expect(within(panel).getByRole("heading", { level: 3, name: "The week's guidance" })).toBeTruthy();
  });

  it("states that the document publishes no roadmap section instead of inventing one", () => {
    const withoutRoadmap = render(
      <PlanWeekPanel
        read={read(
          documentWith([
            {
              schema_version: 1,
              section: "preparation_strategy",
              markdown: "## 1. Preparation strategy\n",
              narrative: null,
            },
          ]),
        )}
        summary={summary()}
      />,
    );

    const panel = screen.getByRole("region", { name: "Where this plan starts" });
    expect(panel.textContent).toContain("publishes no weekly-roadmap section");
    expect(screen.queryByRole("heading", { level: 3, name: "The week's guidance" })).toBeNull();
    expect(panel.textContent).not.toMatch(/next scheduled|next activity|you will next/iu);

    withoutRoadmap.unmount();
    render(<PlanWeekPanel read={read(null)} summary={summary()} />);

    const noDocument = screen.getByRole("region", { name: "Where this plan starts" });
    expect(noDocument.textContent).toContain("No plan document is filed under version 3");
    expect(noDocument.textContent).not.toMatch(/next scheduled|next activity|you will next/iu);
  });

  it("states that the roadmap section publishes no narrative rather than leaving it empty", () => {
    render(
      <PlanWeekPanel
        read={read(documentWith([roadmapSection(null)]))}
        summary={summary()}
      />,
    );

    const panel = screen.getByRole("region", { name: "Where this plan starts" });
    expect(panel.textContent).toContain("publishes no narrative");
    expect(panel.querySelector("p:empty")).toBeNull();
  });

  it("makes no completion, score or readiness claim", () => {
    renderPanel();

    const text =
      screen.getByRole("region", { name: "Where this plan starts" }).textContent ?? "";
    expect(text.length).toBeGreaterThan(0);
    for (const pattern of FORBIDDEN_CLAIMS) {
      expect(text).not.toMatch(pattern);
    }
  });
});
