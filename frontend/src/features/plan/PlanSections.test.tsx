import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type {
  PlanDocument,
  PlanSectionContent,
  PlanVersionRead,
  PlanVersionSummary,
} from "../../api/plans";
import { PlanSections } from "./PlanSections";

/**
 * Component tests for the plan page's curriculum region.
 *
 * The region renders one read, so these tests build that read directly rather than stubbing the
 * page's transport. The documents are synthetic: invented identifiers, invented prose and a
 * repeated digit in place of the content hash. The Markdown is deliberately hostile, because the
 * region's promise is that committed text stays text no matter what it contains.
 */

/** Lineage identifier the synthetic version belongs to. */
const PLAN_ID = "plan:0190f3a0-4000-7000-8000-abcdefabcdef";

/** The version the fixtures describe. */
const VERSION = 3;

/** A synthetic content hash: a repeated digit, not a hash of anything. */
const CONTENT_HASH = "a".repeat(64);

/** The planner narrative the roadmap fixture carries. */
const ROADMAP_NARRATIVE =
  "This section orders the deployment work so the regression test is written before the walkthrough.";

/** The planner narrative the preparation fixture carries. */
const PREPARATION_NARRATIVE =
  "This section states the preparation the plan expects before the first scheduled activity.";

/**
 * Builds one section entry as the version read publishes it.
 * @param section Which of the eight named sections the entry is.
 * @param markdown The section's committed text.
 * @param narrative The planner narrative the entry carries, or null when it carries none.
 * @returns The section entry.
 */
function section(
  sectionName: PlanSectionContent["section"],
  markdown: string,
  narrative: string | null,
): PlanSectionContent {
  return { schema_version: 1, section: sectionName, markdown, narrative };
}

/**
 * Builds the version summary the read carries.
 * @returns The summary as the collection route publishes it.
 */
function summary(): PlanVersionSummary {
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
  };
}

/**
 * Builds the version read the region is handed.
 * @param sections Section entries the document publishes, in the order it publishes them.
 * @returns The read as the version route publishes it.
 */
function read(sections: readonly PlanSectionContent[]): PlanVersionRead {
  const document: PlanDocument = {
    schema_version: 1,
    plan_id: PLAN_ID,
    plan_version: VERSION,
    markdown: "# Preparation plan\n",
    sections: [...sections],
    appendices: [],
    content_hash: CONTENT_HASH,
  };
  return { schema_version: 1, plan: summary(), document };
}

/**
 * Renders the region with a document that publishes the roadmap and the preparation strategy.
 * @returns The rendered container.
 */
function renderTwoSections(): HTMLElement {
  const { container } = render(
    <PlanSections
      read={read([
        section("weekly_roadmap", "## 2. Weekly roadmap\n\n| Week | Capacity |\n| --- | --- |", ROADMAP_NARRATIVE),
        section("preparation_strategy", "## 1. Preparation strategy\n", PREPARATION_NARRATIVE),
      ])}
    />,
  );
  return container;
}

describe("PlanSections", () => {
  it("renders one labelled row per published section in document order", () => {
    const { container } = render(
      <PlanSections
        read={read([
          section("weekly_roadmap", "## 2. Weekly roadmap\n\nFIRST-PUBLISHED-ENTRY", ROADMAP_NARRATIVE),
          section("weekly_roadmap", "## 2. Weekly roadmap\n\nDUPLICATE-ENTRY", null),
          section("preparation_strategy", "## 1. Preparation strategy\n", PREPARATION_NARRATIVE),
        ])}
      />,
    );

    const rows = Array.from(container.querySelectorAll("li"));
    // Only the published rows sit first, in the document's own order; the omitted ones follow.
    const publishedLabels = rows
      .filter((row) => row.querySelector("details") !== null)
      .map((row) => row.querySelector("h3")?.textContent);
    expect(publishedLabels).toEqual(["Weekly roadmap", "Preparation strategy"]);

    // The section listed twice still renders exactly one row, and keeps the first entry.
    expect(screen.getAllByRole("heading", { level: 3, name: "Weekly roadmap" })).toHaveLength(1);
    const firstRow = rows[0];
    if (firstRow === undefined) {
      throw new Error("the region rendered no row for the published section");
    }
    expect(within(firstRow).getByText(/FIRST-PUBLISHED-ENTRY/u)).toBeTruthy();
    expect(screen.queryByText(/DUPLICATE-ENTRY/u)).toBeNull();

    // The list accounts for all eight named sections.
    expect(screen.getAllByRole("heading", { level: 3 })).toHaveLength(8);
  });

  it("puts each section's text inside a keyboard-operable disclosure", () => {
    const container = renderTwoSections();
    const disclosures = Array.from(container.querySelectorAll("details"));
    expect(disclosures).toHaveLength(2);

    for (const disclosure of disclosures) {
      const disclosureSummary = disclosure.querySelector("summary");
      expect(disclosureSummary).not.toBeNull();
      if (disclosureSummary === null) {
        throw new Error("the section rendered no summary element");
      }
      expect(disclosureSummary.textContent).toBe("Read this section");
      expect(disclosure.open).toBe(false);

      // The summary is the control: it takes focus and its activation opens the section's text.
      disclosureSummary.focus();
      expect(document.activeElement).toBe(disclosureSummary);
      fireEvent.click(disclosureSummary);
      expect(disclosure.open).toBe(true);
      expect(disclosure.querySelector("pre")).not.toBeNull();
      expect(disclosure.contains(disclosure.querySelector("pre"))).toBe(true);
    }
  });

  it("renders Markdown as text and never as markup", () => {
    const { container } = render(
      <PlanSections
        read={read([
          section(
            "weekly_roadmap",
            [
              "## 2. Weekly roadmap",
              "",
              "| Week | Capacity (minutes) |",
              "| --- | --- |",
              "| 1 | 300 |",
              "",
              "<script>window.__sectionInjected = true;</script>",
            ].join("\n"),
            ROADMAP_NARRATIVE,
          ),
        ])}
      />,
    );

    const pre = container.querySelector("pre");
    expect(pre).not.toBeNull();
    expect(pre?.textContent).toContain("<script>window.__sectionInjected = true;</script>");
    expect(pre?.textContent).toContain("| Week | Capacity (minutes) |");

    // Nothing became an element: no script, no table from the Markdown, no injected global.
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("table")).toBeNull();
    expect(container.querySelector("iframe, img, object, embed, form")).toBeNull();
    expect("__sectionInjected" in window).toBe(false);
  });

  it("states a section the read omits rather than rendering it empty", () => {
    const partial = render(
      <PlanSections
        read={read([section("preparation_strategy", "## 1. Preparation strategy\n", null)])}
      />,
    );

    const omitted = screen
      .getByRole("heading", { level: 3, name: "Main portfolio project" })
      .closest("li");
    expect(omitted).not.toBeNull();
    expect(omitted?.textContent).toContain("publishes no entry for this section");
    expect(omitted?.querySelector("pre")).toBeNull();

    partial.unmount();
    render(<PlanSections read={{ schema_version: 1, plan: summary(), document: null }} />);

    const panel = screen.getByRole("region", { name: "The eight sections of this plan" });
    expect(panel.textContent).toContain("No plan document is filed under version 3");
    expect(screen.getAllByRole("heading", { level: 3 })).toHaveLength(8);
    expect(panel.querySelector("pre")).toBeNull();
  });
});
