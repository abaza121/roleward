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

/**
 * Configuration terms the built-bundle scan forbids, word for word.
 *
 * `tests/security/test_secret_handling.py` greps `frontend/dist` for these four strings, so the page
 * may describe an operator setting but must never name it, hold a bearer credential or leak a build
 * variable. Asserting here as well means a regression fails this unit test before the backend scan
 * sees the bundle.
 */
const CONFIGURATION_TERMS = ["VITE_", "ROLEWARD_", "api_key", "Bearer "] as const;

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
    expect(text).toContain("server-side operator setting");
    expect(text).toContain("data/roleward.sqlite3");
    expect(text).toContain("email address");
    expect(text).toContain("a hash of your password");
    expect(text).toContain("a hash of the session cookie token");
    expect(text).toContain("Request bodies, headers, query strings and tokens are not logged");
  });

  it("describes the one active journey this build creates and resumes, and no more", () => {
    // Arrange
    const page = renderPage();

    // Act
    const text = page.textContent ?? "";

    // Assert: H2's capability, stated with the fields the journey record and projection hold.
    expect(text).toContain("create the account’s one active journey");
    expect(text).toContain("resume it later");
    expect(text).toContain("its title, its mode");
    expect(text).toContain("duration in weeks or a target date");
    expect(text).toContain("weekly hours declared");
    expect(text).toContain("weekly capacity");
    expect(text).toContain("its status");
    expect(text).toContain("Export and deletion of a journey do not exist");
    // The stale claims of a merged branch: nothing else may be presented as stored or analysed.
    expect(text).not.toContain("journey table exists");
    expect(text).not.toContain("journey creation arrives in the next milestone");
  });

  it("renders no configuration identifier the built-bundle scan forbids", () => {
    // Arrange
    const page = renderPage();

    // Act: the text a reader sees and the markup around it, so an attribute cannot carry a term.
    const surfaces = { text: page.textContent ?? "", markup: page.innerHTML };

    // Assert
    for (const [surface, rendered] of Object.entries(surfaces)) {
      for (const term of CONFIGURATION_TERMS) {
        expect(rendered, `the page ${surface} must not carry "${term}"`).not.toContain(term);
      }
    }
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

  it("discloses the opt-in local telemetry file and the allowlisted content of one line", () => {
    // Arrange
    const page = renderPage();

    // Act
    const text = page.textContent ?? "";

    // Assert: H5's sink writes exactly this file, with exactly these fields and nothing else.
    expect(text).toContain("Telemetry is off by default, and with it off no event file is created");
    expect(text).toContain("turns local mode on");
    expect(text).toContain("one JSON object per line");
    expect(text).toContain("<storage path>/telemetry/events-YYYY-MM-DD.jsonl");
    expect(text).toContain("the event name, the UTC time, the request identifier, the method");
    expect(text).toContain("the matched route template");
    expect(text).toContain("the response status, the duration");
    expect(text).toContain("on a failure, the typed error code");
    expect(text).toContain("holds no email address, password, token, CSRF value");
    expect(text).toContain("journey identifier, title, query string, request body or response body");
    // The claim the sink replaced: no copy may still promise the stream for a later milestone.
    expect(text).not.toContain("Telemetry is not recorded at all yet");
    expect(text).not.toContain("allowlisted event stream planned for a later milestone");
  });

  it("says the 30-day helper exists while no scheduler calls it", () => {
    // Arrange
    const page = renderPage();

    // Act
    const text = page.textContent ?? "";

    // Assert
    expect(text).toContain("the 30-day value is implemented as a purge_expired helper");
    expect(text).toContain("no scheduler calls it");
    expect(text).toContain("event files stay until an operator removes them");
    // Nothing may claim the purge runs, and no compliance claim replaces the honest position.
    expect(text).not.toContain("is deleted after 30 days");
    expect(text).not.toContain("purge runs automatically");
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
