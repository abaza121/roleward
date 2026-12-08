import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  getDevFixture,
  getJourney,
  getMeta,
  getSession,
  listDevFixtures,
  listJourneys,
} from "../../api/client";
import { LandingPage } from "./LandingPage";

/*
 * The API client is mocked as a whole. The landing page imports none of it, and a mock makes that
 * claim measurable: any future import would call one of these functions and fail the test instead of
 * quietly issuing a request the visitor's first visit must not make.
 */
vi.mock("../../api/client", () => ({
  getMeta: vi.fn(),
  getSession: vi.fn(),
  getJourney: vi.fn(),
  getDevFixture: vi.fn(),
  listDevFixtures: vi.fn(),
  listJourneys: vi.fn(),
}));

/**
 * Contract of the public landing page: one `h1`, sequential headings, the six sections US-29
 * requires, both calls to action, no fabricated claim and no request of any kind.
 *
 * The page is mounted in a `MemoryRouter` because its calls to action are router links; nothing else
 * wraps it, so a provider or a query client would have to be imported by the page itself for the
 * test to pass. The API client module is mocked as a whole and asserted to be untouched, which is
 * the component-level half of the "no `/api/` request on load" guarantee the browser run proves.
 */

/** Accessible name of an acceptable second-level heading, in the order US-29 lists the sections. */
const SECTION_NAMES = [
  "What Roleward does",
  "How it works",
  "What evidence means here",
  "Privacy position",
  "Limitations",
  "Get started",
] as const;

/**
 * Phrases that would be a fabricated claim, a legal status, an embed or a fixture leak.
 *
 * Each entry is lowercase and matched against the rendered text, so a claim cannot pass by changing
 * its capitalisation. "trusted by", a testimonial, a user count, a hiring probability and a
 * certification are the claims US-29's second criterion forbids; the rest are the disclosure page's
 * own forbidden terms, kept here so the two public pages cannot drift apart.
 */
const FORBIDDEN_PHRASES = [
  "trusted by",
  "testimonial",
  "customers",
  "our users",
  "thousands of",
  "million",
  "% of",
  "guaranteed",
  "certified",
  "compliant",
  "gdpr",
  "soc 2",
  "encrypted at rest",
  "secure by design",
  "likelihood of being hired",
  "chance of being hired",
  "probability of",
  "sk_live_",
  "sk_test_",
  "vite_",
  "roleward_env",
  "api_key",
  "bearer ",
  "backend-01",
] as const;

/**
 * Renders the page inside a router, which is the only context its links need.
 */
function renderPage(): void {
  render(
    <MemoryRouter>
      <LandingPage />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("LandingPage", () => {
  it("owns exactly one top-level heading", () => {
    // Act
    renderPage();

    // Assert
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1, name: "Roleward" })).toBeDefined();
  });

  it("orders its headings without skipping a level", () => {
    // Act
    renderPage();

    // Assert: the heading levels read from the document are 1, then 2 for each section, never 3.
    const levels = screen
      .getAllByRole("heading")
      .map((heading) => Number(heading.tagName.slice(1)));
    expect(levels).toEqual([1, 2, 2, 2, 2, 2, 2]);
  });

  it("presents all six required sections with their accessible names", () => {
    // Act
    renderPage();

    // Assert: every section is a labelled region named by its own heading, in document order.
    const regions = screen.getAllByRole("region");
    expect(regions.map((region) => region.getAttribute("aria-labelledby"))).toHaveLength(6);
    for (const name of SECTION_NAMES) {
      const heading = screen.getByRole("heading", { level: 2, name });
      const region = heading.closest("section");
      expect(region, `${name} is not inside a section`).not.toBeNull();
      expect(within(region as HTMLElement).getByRole("heading", { level: 2 })).toBe(heading);
    }
  });

  it("explains the plan and the evidence rule in its own words", () => {
    // Act
    renderPage();

    // Assert: the value proposition names a time budget, and the four steps are an ordered list.
    expect(screen.getByRole("region", { name: "What Roleward does" }).textContent).toContain(
      "weekly time budget",
    );
    const how = screen.getByRole("region", { name: "How it works" });
    const steps = within(how).getByRole("list");
    expect(steps.tagName).toBe("OL");
    expect(within(steps).getAllByRole("listitem")).toHaveLength(4);

    // The evidence rule is stated as the invariant, not as a slogan.
    const evidence = screen.getByRole("region", { name: "What evidence means here" }).textContent;
    expect(evidence).toContain("not the same as being able to do the work");
    expect(evidence).toContain("published rubric");
    expect(evidence).toContain("never evidence");
    expect(evidence).toContain("never removes a step");
  });

  it("offers both calls to action with the addresses the public tree serves", () => {
    // Act
    renderPage();

    // Assert
    expect(screen.getByRole("link", { name: "Sign in" }).getAttribute("href")).toBe("/signin");
    expect(screen.getByRole("link", { name: "Create an account" }).getAttribute("href")).toBe(
      "/register",
    );
  });

  it("makes no fabricated, legal or hiring claim", () => {
    // Act
    renderPage();

    // Assert: the whole rendered text and markup are swept, so a claim in an attribute fails too.
    const text = (document.body.textContent ?? "").toLowerCase();
    const markup = document.body.innerHTML.toLowerCase();
    for (const phrase of FORBIDDEN_PHRASES) {
      expect(text, `the page must not claim "${phrase}"`).not.toContain(phrase);
      expect(markup, `the page must not carry "${phrase}" in its markup`).not.toContain(phrase);
    }
  });

  it("states the current limitations instead of promising reach it does not have", () => {
    // Act
    renderPage();

    // Assert: each limitation is a real, current fact about this build.
    const limits = screen.getByRole("region", { name: "Limitations" }).textContent ?? "";
    expect(limits).toContain("No cloud deployment");
    expect(limits).toContain("No real personal data");
    expect(limits).toContain("No prediction of whether you will be hired");
    expect(limits).toContain("No certification is issued");
    expect(limits).toContain("reviewed source corpus");
    expect(limits).toContain("research modes are limited");
  });

  it("reads nothing: no client call, no fetch, no third-party embed and no fixture text", () => {
    // Arrange: the mocked client and the platform's own `fetch` are both watched, so either path a
    // future import could take is observable.
    const fetchSpy = vi.fn<typeof fetch>();
    vi.stubGlobal("fetch", fetchSpy);

    // Act
    renderPage();

    // Assert: no read was attempted, and the document carries no resource the page did not author.
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(getMeta).not.toHaveBeenCalled();
    expect(getSession).not.toHaveBeenCalled();
    expect(getJourney).not.toHaveBeenCalled();
    expect(getDevFixture).not.toHaveBeenCalled();
    expect(listDevFixtures).not.toHaveBeenCalled();
    expect(listJourneys).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
    expect(document.querySelector("iframe, img, picture, video, audio, object, embed")).toBeNull();
    expect(document.querySelectorAll("link, script[src]")).toHaveLength(0);
    expect(document.querySelector("[style]")).toBeNull();
  });

  it("says what is stored and that deletion controls exist, without claiming a legal status", () => {
    // Act
    renderPage();

    // Assert
    const privacy = screen.getByRole("region", { name: "Privacy position" }).textContent ?? "";
    expect(privacy).toContain("an account, a journey, the text you paste in");
    expect(privacy).toContain("offline on fixtures with synthetic data");
    expect(privacy).toContain("Deletion controls exist in the workspace");
  });
});
