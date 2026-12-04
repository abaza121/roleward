import { render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SettingsDataPage } from "./SettingsDataPage";

/** The five disclosures the page must carry, in document order. */
const DISCLOSURE_HEADINGS = [
  "What this build stores",
  "Model providers and your content",
  "How long data is kept",
  "Export and deletion are not available yet",
  "Asking for removal today",
] as const;

/**
 * Phrases the disclosure must never use.
 *
 * The list is the claim vocabulary this page is most likely to drift into: legal status,
 * certification, a protection promise, a named regulation and two phrases that imply work nobody has
 * done. The page is a description of this commit, so none of them may appear in it.
 */
const FORBIDDEN_PHRASES = [
  "compliant",
  "certified",
  "guaranteed",
  "GDPR",
  "encrypted at rest",
  "secure by design",
] as const;

const fetchMock = vi.fn<typeof fetch>();

/**
 * Renders the page and returns the region its top-level heading names.
 * @returns The page's own section element.
 */
function renderPage(): HTMLElement {
  render(<SettingsDataPage />);
  return screen.getByRole("region", { name: "Data and privacy" });
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("SettingsDataPage", () => {
  it("renders one top-level heading and exactly the five disclosures", () => {
    // Arrange
    const page = renderPage();

    // Act
    const topLevel = within(page).getAllByRole("heading", { level: 1 });
    const sections = within(page).getAllByRole("heading", { level: 2 });

    // Assert
    expect(topLevel).toHaveLength(1);
    expect(within(page).getByRole("heading", { level: 1, name: "Data and privacy" })).toBeDefined();
    expect(sections.map((heading) => heading.textContent)).toEqual([...DISCLOSURE_HEADINGS]);
  });

  it("names the local database and every category this build really stores", () => {
    // Arrange
    const page = renderPage();

    // Act
    const text = page.textContent ?? "";

    // Assert
    expect(text).toContain("local SQLite file");
    expect(text).toContain("data/roleward.sqlite3");
    expect(text).toContain("email address");
    expect(text).toContain("a hash of your password");
    expect(text).toContain("a hash of the session cookie token");
    expect(text).toContain("journey table exists");
    expect(text).toContain("Request bodies, headers, query strings and tokens are not logged");
  });

  it("states that fixture mode makes no provider call and that live mode is only a future condition", () => {
    // Arrange
    const page = renderPage();

    // Act
    const text = page.textContent ?? "";

    // Assert
    expect(text).toContain("fixture mode makes no call to a model provider");
    expect(text).toContain("no live transport");
    expect(text).toContain("Live mode is a future condition, not a current capability");
    expect(text).toContain("job advert, CV and prompt text");
    expect(text).toContain("OpenAI-compatible provider");
    expect(text).toContain("No provider retention is assumed");
  });

  it("states the provisional 90, 30 and 14 day defaults and that no purge job exists", () => {
    // Arrange
    const page = renderPage();

    // Act
    const text = page.textContent ?? "";

    // Assert
    expect(text).toContain("90 days after the last activity");
    expect(text).toContain("30 days");
    expect(text).toContain("14 days");
    expect(text).toContain("provisional pending legal review");
    expect(text).toContain("No purge job exists yet");
    expect(text).toContain("not behaviour you can rely on");
  });

  it("says export and deletion do not exist, accepts no real data and offers no control", () => {
    // Arrange
    const page = renderPage();

    // Act
    const text = page.textContent ?? "";

    // Assert
    expect(text).toContain("Export is not available");
    expect(text).toContain("Deletion is not available");
    expect(text).toContain("does not accept real personal data");
    expect(text).toContain("No real personal data yet");
    expect(within(page).queryByRole("button")).toBeNull();
    expect(page.querySelector("button, form, input, textarea")).toBeNull();
  });

  it("explains the written removal request instead of an automated control", () => {
    // Arrange
    const page = renderPage();

    // Act
    const text = page.textContent ?? "";

    // Assert
    expect(text).toContain("There is no automated control");
    expect(text).toContain("written request");
    expect(text).toContain("operator who runs this build");
    expect(text).toContain("by hand from the SQLite file");
  });

  it("renders without asking the API for anything", () => {
    // Act
    renderPage();

    // Assert
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("never claims a legal status, certification or a level of protection this build lacks", () => {
    // Arrange
    const page = renderPage();

    // Act
    const rendered = (page.textContent ?? "").toLowerCase();

    // Assert
    for (const phrase of FORBIDDEN_PHRASES) {
      expect(rendered, `the page must not use "${phrase}"`).not.toContain(phrase.toLowerCase());
    }
  });
});
