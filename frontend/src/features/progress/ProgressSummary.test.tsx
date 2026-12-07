import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import type { ProgressReport, SkillEvidenceRow } from "../../api/pathProgress";
import { ProgressSummary } from "./ProgressSummary";

/**
 * Component tests for the recorded-progress summary.
 *
 * Every value is synthetic: the identifiers are invented, the counts and minutes describe an
 * invented journey, and no evidence identifier names a real record. The summary is mounted in a
 * `MemoryRouter` because its one control is a router link; nothing else about it needs a route.
 *
 * The named cases are the card's acceptance: the recorded counts and minutes shown as separate
 * facts, planned effort labelled as an estimate with no percentage, score or completion rate, a
 * recorded zero stated as a recorded value, stored skill states grouped with their documented
 * labels and evidence counts, the sentence that a completed activity is not a skill state, the
 * disclosure that the read publishes no display name for a skill, the owning view link, and the
 * documented empty skill state.
 */

/** Watermark the synthetic path-progress report was folded at. */
const WATERMARK = 63;

/** Plan and path versions the synthetic report belongs to. */
const PLAN_VERSION = 3;
const PATH_VERSION = 2;

/** One invented skill identifier per stored state the summary can group. */
const SKILL_DEMONSTRATED = "skill:0190f410-c000-7000-8000-abcdefabcdef";
const SKILL_PRACTISING = "skill:0190f410-c100-7000-8000-abcdefabcdef";
const SKILL_FAMILIAR = "skill:0190f410-c200-7000-8000-abcdefabcdef";
const SKILL_NEEDS_REVIEW = "skill:0190f410-c300-7000-8000-abcdefabcdef";
const SKILL_NOT_ASSESSED = "skill:0190f410-c400-7000-8000-abcdefabcdef";

/** Evidence identifiers the demonstrated and practising rows name. */
const EVIDENCE_FIRST = "evidence:0190f410-d000-7000-8000-abcdefabcdef";
const EVIDENCE_SECOND = "evidence:0190f410-e000-7000-8000-abcdefabcdef";
const EVIDENCE_PRACTISED = "evidence:0190f410-f000-7000-8000-abcdefabcdef";

/**
 * Builds one stored skill row from the default row.
 * @param overrides Members to replace.
 * @returns A fresh skill row.
 */
function skillRow(overrides: Partial<SkillEvidenceRow>): SkillEvidenceRow {
  return {
    skill_id: SKILL_DEMONSTRATED,
    state: "demonstrated",
    evidence_ids: [],
    objective_ids: [],
    watermark: WATERMARK,
    ...overrides,
  };
}

/**
 * The default report: three completed of eight planned activities, two attempts, one accepted
 * evaluation, ninety recorded minutes against a four-hundred-and-eighty minute estimate, and one
 * stored row in each of the five states.
 */
const REPORT: ProgressReport = {
  watermark: WATERMARK,
  plan_version: PLAN_VERSION,
  path_version: PATH_VERSION,
  counts: {
    planned_activities: 8,
    completed_activities: 3,
    attempts: 2,
    accepted_evaluations: 1,
  },
  learned_minutes: 90,
  planned_minutes: 480,
  skills: [
    skillRow({
      skill_id: SKILL_DEMONSTRATED,
      state: "demonstrated",
      evidence_ids: [EVIDENCE_FIRST, EVIDENCE_SECOND],
    }),
    skillRow({
      skill_id: SKILL_PRACTISING,
      state: "practising",
      evidence_ids: [EVIDENCE_PRACTISED],
    }),
    skillRow({ skill_id: SKILL_FAMILIAR, state: "familiar" }),
    skillRow({ skill_id: SKILL_NEEDS_REVIEW, state: "needs_review" }),
    skillRow({ skill_id: SKILL_NOT_ASSESSED, state: "not_assessed" }),
  ],
  demonstrated: 1,
  needs_review: 1,
  not_assessed: 1,
};

/**
 * Mounts the summary in the router its one link needs.
 * @param report Report to render; the default report when omitted.
 * @returns Nothing; the summary is rendered into the testing document.
 */
function renderSummary(report: ProgressReport = REPORT): void {
  render(
    <MemoryRouter>
      <ProgressSummary report={report} />
    </MemoryRouter>,
  );
}

/**
 * Reads one labelled section by its accessible name.
 * @param name The section's heading text.
 * @returns The labelled section.
 */
function section(name: string): HTMLElement {
  return screen.getByRole("region", { name });
}

/**
 * Reads one fact's value from a section's definition list.
 * @param region Section that carries the fact.
 * @param term Exact label the fact was rendered with.
 * @returns The value text beside the label.
 * @throws Error If the section carries no such term or the term has no value.
 */
function factValue(region: HTMLElement, term: string): string {
  const value = within(region).getByText(term).nextElementSibling;
  if (value === null) {
    throw new Error(`no value for ${term}`);
  }
  return value.textContent ?? "";
}

describe("ProgressSummary", () => {
  it("renders the recorded activities, attempts, evaluations and minutes the report carries", () => {
    // Arrange
    renderSummary();

    // Act
    const did = section("What you did");

    // Assert every recorded fact is the report's own member, shown as its own value.
    expect(factValue(did, "Activities completed")).toBe("3");
    expect(factValue(did, "Activities planned")).toBe("8");
    expect(factValue(did, "Attempts recorded")).toBe("2");
    expect(factValue(did, "Accepted evaluations")).toBe("1");
    expect(factValue(did, "Recorded learning time")).toBe("90 minutes");
    expect(factValue(did, "Planned effort (estimate)")).toBe("480 minutes");
  });

  it("labels planned effort as an estimate and renders no percentage, score or completion rate", () => {
    // Arrange
    renderSummary();

    // Act
    const did = section("What you did");
    const text = did.textContent ?? "";

    // Assert the estimate is named as one and no derived figure appears beside it.
    expect(text).toContain("Planned effort (estimate)");
    expect(text).toContain("estimate for the path, not time spent");
    expect(text).toContain("not a completion measure");
    expect(text).not.toMatch(/\d+%/u);
    expect(text).not.toMatch(/\bscore\b/iu);
    expect(text).not.toMatch(/\d+\s+of\s+\d+/u);
    expect(did.querySelector("progress, meter")).toBeNull();
    expect(screen.queryByRole("progressbar")).toBeNull();
  });

  it("renders recorded zeros as recorded values, not as an unavailable read", () => {
    // Arrange
    renderSummary({
      ...REPORT,
      counts: {
        planned_activities: 0,
        completed_activities: 0,
        attempts: 0,
        accepted_evaluations: 0,
      },
      learned_minutes: 0,
      planned_minutes: 0,
      skills: [],
      demonstrated: 0,
      needs_review: 0,
      not_assessed: 0,
    });

    // Act
    const did = section("What you did");

    // Assert the zeros are rendered, with one status sentence saying the report records none yet.
    expect(factValue(did, "Activities completed")).toBe("0");
    expect(factValue(did, "Attempts recorded")).toBe("0");
    expect(factValue(did, "Recorded learning time")).toBe("0 minutes");
    expect(within(did).getByRole("status").textContent).toContain(
      "records no completed activity or attempt yet",
    );
    expect(screen.queryByRole("alert")).toBeNull();
    expect(did.textContent ?? "").not.toMatch(/not published|could not be read|unavailable/u);
  });

  it("groups stored skill states with their documented labels and evidence counts", () => {
    // Arrange
    renderSummary();

    // Act
    const evidence = section("What your evidence supports");
    const headings = within(evidence)
      .getAllByRole("heading", { level: 4 })
      .map((heading) => (heading.textContent ?? "").trim());

    // Assert the groups follow the contract's state order and count their own rows.
    expect(headings).toEqual([
      "Demonstrated: 1 skill",
      "Practising: 1 skill",
      "Familiar: 1 skill",
      "Needs review: 1 skill",
      "Not assessed: 1 skill",
    ]);
    expect(within(evidence).getByText("2 evidence records named")).toBeDefined();
    expect(within(evidence).getByText("1 evidence record named")).toBeDefined();
    expect(within(evidence).getByText(EVIDENCE_FIRST)).toBeDefined();
    expect(within(evidence).getByText(EVIDENCE_SECOND)).toBeDefined();
    expect(within(evidence).getByText(SKILL_PRACTISING)).toBeDefined();
    // The three published totals stay separate members rather than one blended figure.
    expect(factValue(evidence, "Demonstrated")).toBe("1");
    expect(factValue(evidence, "Needs review")).toBe("1");
    expect(factValue(evidence, "Not assessed")).toBe("1");
  });

  it("states that a completed activity is not a skill state", () => {
    // Arrange
    renderSummary();

    // Act
    const evidence = section("What your evidence supports");

    // Assert the separation is stated in the region's own words.
    expect(evidence.textContent ?? "").toContain("A completed activity is not a skill state.");
  });

  it("states that the read publishes no display name for a skill identifier", () => {
    // Arrange
    renderSummary();

    // Act
    const evidence = section("What your evidence supports");
    const identifier = within(evidence).getByText(SKILL_DEMONSTRATED);

    // Assert the identifier is shown verbatim and the region says no display name is published.
    expect(evidence.textContent ?? "").toContain("publishes no display name for a skill");
    expect(identifier.tagName).toBe("CODE");
    expect(within(evidence).queryByRole("heading", { level: 5 })).toBeNull();
  });

  it("links to the path for step-level detail", () => {
    // Arrange
    renderSummary();

    // Act
    const evidence = section("What your evidence supports");
    const link = within(evidence).getByRole("link", { name: "Open the path" });

    // Assert one owning-view link points at the path route, because this page shows no step state.
    expect(link.getAttribute("href")).toBe("/app/journey/path");
    expect(evidence.textContent ?? "").toContain("shows no step state");
    expect(screen.getAllByRole("link")).toHaveLength(1);
  });

  it("renders the documented empty skill state when no row is stored", () => {
    // Arrange
    renderSummary({
      ...REPORT,
      skills: [],
      demonstrated: 0,
      needs_review: 0,
      not_assessed: 0,
    });

    // Act
    const evidence = section("What your evidence supports");

    // Assert the absence is a stated sentence, not five empty groups.
    expect(evidence.textContent ?? "").toContain(
      "No stored skill state is reported for this journey yet.",
    );
    expect(within(evidence).queryByRole("heading", { level: 4 })).toBeNull();
    expect(within(evidence).queryByText(/0 skills/u)).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
