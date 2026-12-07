import { render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SessionView } from "../../api/client";
import { SESSION_VIEW } from "../../test/apiStubs";
import { SessionContext } from "../auth/sessionContext";
import type { SessionContextValue } from "../auth/sessionContext";
import { SettingsDataPage } from "./SettingsDataPage";

/** The five disclosures the page must carry, in document order. */
const DISCLOSURE_HEADINGS = [
  "What this build stores",
  "Model providers and your content",
  "How long data is kept",
  "Export and deletion controls",
  "Asking for removal today",
] as const;

/**
 * The frozen text of the stored-data disclosure, exactly as the page renders it.
 *
 * `textContent` joins the heading and every block of the section without separators, so the string is
 * the heading followed immediately by each paragraph and list item. The one sentence about export
 * and journey deletion was corrected when those capabilities changed; every other character is the
 * owner-signed disclosure and must not move.
 */
const STORED_DISCLOSURE =
  "What this build stores" +
  "The application keeps its data in a local SQLite file on the machine that runs the server. The " +
  "operator chooses the path with a server-side operator setting; the default in this repository is " +
  "data/roleward.sqlite3." +
  "Your sign-in account: the email address you registered, a hash of your password rather than the " +
  "password, an owner identifier and the time the account was created." +
  "Your session: a hash of the session cookie token rather than the token itself, a CSRF token, the " +
  "times the session was issued and expires, and the account it belongs to. Signing out deletes it." +
  "Your journey: a signed-in learner can create the account’s one active journey and resume it " +
  "later. This build stores its title, its mode, its start date with either a duration in weeks or a " +
  "target date, the weekly hours declared and the weekly capacity derived from them, and its " +
  "status. A journey’s approved plan version can be exported as a Markdown note; deleting one " +
  "journey, and deleting one source of it, are both available from the controls below." +
  "Request log lines on the server: a request identifier, the method, the path, the response status " +
  "and how long it took. Request bodies, headers, query strings and tokens are not logged." +
  "Telemetry is off by default, and with it off no event file is created. When an operator turns " +
  "local mode on, the server appends one JSON object per line to " +
  "<storage path>/telemetry/events-YYYY-MM-DD.jsonl. A line holds only the event name, the UTC " +
  "time, the request identifier, the method, the matched route template, the response status, the " +
  "duration and, on a failure, the typed error code. It holds no email address, password, token, " +
  "CSRF value, journey identifier, title, query string, request body or response body." +
  "The engine tables for versioned records, the event journal, operation runs and replay keys exist " +
  "in the database. Creating or replacing a journey writes the journey record, the operation run " +
  "that committed it and the replay key that makes a retry repeat the same result; the event " +
  "journal holds only synthetic rows from a developer verification command, and no route writes " +
  "analysis, plan, lesson, source or assessment content yet." +
  "Nothing else is stored. This build holds no CV, job advert, source pack, assessment or evidence " +
  "record, and no running server writes a table that would hold one.";

/**
 * The frozen text of the model-provider disclosure, exactly as the page renders it.
 *
 * This section is untouched by the account-controls change: no provider is contacted by this build
 * and no sentence here may drift into a retention or capability claim.
 */
const PROVIDER_DISCLOSURE =
  "Model providers and your content" +
  "This build runs in fixture mode by default, and fixture mode makes no call to a model provider. " +
  "The answer on the contracts preview comes from a frozen synthetic file in this repository." +
  "The server settings already accept a live mode, but this build contains no live transport, so no " +
  "configuration can send a request to a provider today." +
  "Live mode is a future condition, not a current capability. If a later build adds a live transport " +
  "and an operator configures it, the job advert, CV and prompt text of a request would be sent to " +
  "that OpenAI-compatible provider. The provider address and model are operator settings, and the " +
  "API key stays on the server." +
  "No provider retention is assumed. Nothing here relies on a provider deleting what it receives, " +
  "and the provider’s terms are an open item on the operator’s sign-off checklist.";

/**
 * The frozen text of the retention disclosure, exactly as the page renders it.
 *
 * The three retention values are a definition list, so their term and value arrive with no
 * separator; that concatenation is the rendered text and is asserted as it is.
 */
const RETENTION_DISCLOSURE =
  "How long data is kept" +
  "The retention defaults are 90 days, 30 days and 14 days. All three are provisional pending legal " +
  "review and are not approved policy." +
  "Journey content90 days after the last activityTelemetry30 daysBackups14 days" +
  "No purge job exists yet. Nothing is deleted on a timer today, so these numbers are obligations " +
  "that still have to be implemented, not behaviour you can rely on. Until that job exists, data " +
  "stays in the SQLite file or a backup until an operator removes it." +
  "Telemetry is off by default. When local mode is on, the 30-day value is implemented as a " +
  "purge_expired helper, but no scheduler calls it, so event files stay until an operator removes " +
  "them. The 30-day value is provisional pending legal review.";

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

/** Label of the link the availability copy offers into the account deletion region. */
const ACCOUNT_LINK_LABEL = "Go to the account deletion control";

/** Accessible name of the region the mounted account control renders on the page. */
const ACCOUNT_REGION_NAME = "Delete your account";

/** Accessible name of the region the mounted journey control renders on the page. */
const JOURNEY_REGION_NAME = "Delete a journey or a source";

/** Label of the one control that opens the deletion confirmation step. */
const OPEN_LABEL = "Open the deletion confirmation";

/** Label of the destructive action the closed step must not offer or focus. */
const DELETE_LABEL = "Delete this account and all of its data";

/** Label of the typed confirmation the closed step must not render. */
const CONFIRM_LABEL = "Type the email address of this account to confirm";

const fetchMock = vi.fn<typeof fetch>();

/**
 * Refuses a session operation a page render never performs.
 * @param operation Name the failure message prints.
 * @throws Error Always; a page render does not change the session.
 */
function unusedSessionOperation(operation: string): never {
  throw new Error(`A page render does not ${operation}.`);
}

/**
 * Builds the session services a page render is given.
 *
 * The page tests supply the session view in memory instead of mounting `SessionProvider`, which
 * would read the session route. That keeps the page's own guarantee true in the test: the
 * disclosures and the mounted control render with no network answer, because the only reads the
 * control makes are the ones a reader requests by opening its confirmation. `requestSessionCheck`
 * is the one operation a render does call — the hook asks for the read whenever it is used — and it
 * is a no-op here, because this provider owns no read to start. Every other operation is a test
 * mistake rather than a behaviour to simulate.
 * @param session In-memory view the mounted control reads, or null for an anonymous visitor.
 * @returns The context value the page subtree reads.
 */
function pageSession(session: SessionView | null): SessionContextValue {
  return {
    status: session === null ? "anonymous" : "authenticated",
    session,
    failureCode: null,
    notice: null,
    signIn: () => unusedSessionOperation("sign in"),
    register: () => unusedSessionOperation("register"),
    signOut: () => unusedSessionOperation("sign out"),
    requestSessionCheck: () => undefined,
    retrySessionCheck: () => unusedSessionOperation("retry the session check"),
    expireSession: () => unusedSessionOperation("expire a session"),
  };
}

/**
 * Renders the page in the session context the shell provides and returns its disclosures region.
 * @param session View the mounted account control reads, or null for an anonymous visitor.
 * @returns The page's own region: the five disclosures.
 */
function renderPage(session: SessionView | null = null): HTMLElement {
  render(
    <SessionContext.Provider value={pageSession(session)}>
      <SettingsDataPage />
    </SessionContext.Provider>,
  );
  return screen.getByRole("region", { name: "Data and privacy" });
}

/**
 * Reads one disclosure section's rendered text.
 * @param name Accessible name of the section, which is its heading.
 * @returns The section's whole `textContent`.
 */
function disclosureText(name: string): string {
  return screen.getByRole("region", { name }).textContent ?? "";
}

/**
 * Reads the account deletion region the page mounts.
 * @returns The region element, which is also the element the availability copy's anchor names.
 */
function accountRegion(): HTMLElement {
  return screen.getByRole("region", { name: ACCOUNT_REGION_NAME });
}

/**
 * Reports whether one element precedes another in document order.
 * @param first Element expected before `second`.
 * @param second Element expected after `first`.
 * @returns True when `first` precedes `second` in the rendered document.
 */
function precedes(first: HTMLElement, second: HTMLElement): boolean {
  return (first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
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

  it("mounts the account deletion region that the availability copy links to", () => {
    // Arrange
    renderPage();

    // Act
    const region = accountRegion();
    const link = screen.getByRole("link", { name: ACCOUNT_LINK_LABEL });
    const target = document.getElementById("account-deletion");
    const heading = within(region).getByRole("heading", {
      level: 2,
      name: ACCOUNT_REGION_NAME,
    });

    // Assert: the anchor the copy publishes resolves to the region's own wrapper, which owns
    // exactly one heading, so the control the copy names is reachable from the interface.
    expect(link.getAttribute("href")).toBe("#account-deletion");
    expect(target).toBe(region);
    expect(within(region).getAllByRole("heading")).toHaveLength(1);
    expect(heading).toBeDefined();
  });

  it("mounts the account region after the availability copy below one top-level heading", () => {
    // Arrange
    const page = renderPage();
    const controls = screen.getByRole("region", { name: "Export and deletion controls" });

    // Act
    const region = accountRegion();
    const topLevel = screen.getAllByRole("heading", { level: 1 });

    // Assert: the availability copy precedes the region it links to, the page keeps exactly one h1,
    // and the mounted region's heading sits one level below it rather than being a second title.
    expect(precedes(page, region)).toBe(true);
    expect(precedes(controls, region)).toBe(true);
    expect(topLevel.map((heading) => heading.textContent)).toEqual(["Data and privacy"]);
    expect(within(region).queryByRole("heading", { level: 1 })).toBeNull();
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
    expect(text).toContain("A journey’s approved plan version can be exported as a Markdown note");
    // The stale claim of a merged branch: the corrected sentence no longer says both do not exist.
    expect(text).not.toContain("Export and deletion of a journey do not exist");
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

  it("states the export and deletion controls that exist and corrects the missing-control claims", () => {
    // Arrange
    const page = renderPage();

    // Act
    const text = page.textContent ?? "";
    const access = within(page).getByRole("link", { name: "Go to the account deletion control" });
    const journeyAccess = within(page).getByRole("link", {
      name: "Go to the journey deletion control",
    });

    // Assert: every control is named, and each availability link points at the region that holds
    // the control rather than offering it on the static page.
    expect(text).toContain("Export exists for a journey");
    expect(text).toContain("Deletion exists for the account");
    expect(text).toContain("Deleting one journey is available");
    expect(text).toContain("Deleting one source of a journey is also available");
    expect(access.getAttribute("href")).toBe("#account-deletion");
    expect(journeyAccess.getAttribute("href")).toBe("#journey-deletion");
    expect(text).toContain("No real personal data yet");
    expect(text).toContain("Do not enter a real CV");
    // The corrected claims: no sentence still says the controls do not exist.
    expect(text).not.toContain("Export is not available");
    expect(text).not.toContain("Deletion is not available");
    expect(text).not.toContain("Export and deletion are not available yet");
    expect(text).not.toContain("Deleting one journey from the interface is not available");
    // This page still holds no form control of its own: both deletion forms are separate regions.
    expect(within(page).queryByRole("button")).toBeNull();
    expect(page.querySelector("button, form, input, textarea")).toBeNull();
  });

  it("names the account deletion control and the operator-only route that remains for backups", () => {
    // Arrange
    const page = renderPage();

    // Act
    const text = page.textContent ?? "";

    // Assert: the automated control is named first, and the operator's manual work is only backups.
    expect(text).toContain("For your own account, use the account deletion control");
    expect(text).toContain("written request");
    expect(text).toContain("operator who runs this build");
    expect(text).toContain("by hand from the SQLite file");
    expect(text).toContain("only route for a backup");
    expect(text).toContain("deleting the account does not remove it");
    expect(text).not.toContain("There is no automated control");
  });

  it("keeps the privacy disclosure paragraphs character for character", () => {
    // Act
    renderPage();

    // Assert: the frozen disclosures are compared exactly, so a wording change fails here first.
    expect(disclosureText("What this build stores")).toBe(STORED_DISCLOSURE);
    expect(disclosureText("Model providers and your content")).toBe(PROVIDER_DISCLOSURE);
    expect(disclosureText("How long data is kept")).toBe(RETENTION_DISCLOSURE);
  });

  it("leaves every API read to the mounted regions rather than to the disclosure copy", () => {
    // Act: the page's own five disclosures are static, so the only reads come from the mounted
    // control regions, each of which performs its own session and journey reads.
    renderPage();

    // Assert: every call the render made is a journey read a mounted region owns, and none of them
    // is anything the static copy would need.
    expect(fetchMock).toHaveBeenCalled();
    for (const call of fetchMock.mock.calls) {
      expect(String(call[0])).toContain("/api/v1/journeys");
    }
  });

  it("renders the disclosures and the account region with no network answer", () => {
    // Arrange: the view is supplied in memory, so the fetch stub holds no answer and a read would
    // receive no document at all.
    const page = renderPage();

    // Act
    const headings = within(page)
      .getAllByRole("heading", { level: 2 })
      .map((heading) => heading.textContent);

    // Assert: every disclosure and the mounted control render, from the static copy alone.
    expect(headings).toEqual([...DISCLOSURE_HEADINGS]);
    expect(disclosureText("What this build stores")).toBe(STORED_DISCLOSURE);
    expect(accountRegion()).toBeDefined();
    expect(screen.getByRole("region", { name: JOURNEY_REGION_NAME })).toBeDefined();
    // Every disclosure renders from the static copy: not one API call is needed for the copy, and
    // the reads the render did make are the mounted regions' own journey reads.
    expect(fetchMock).toHaveBeenCalled();
    for (const call of fetchMock.mock.calls) {
      expect(String(call[0])).toContain("/api/v1/journeys");
    }
  });

  it("opens without focusing or offering the destructive account action", () => {
    // Arrange: a signed-in view renders the closed step, which offers only the separate opener.
    renderPage(SESSION_VIEW);
    const region = accountRegion();

    // Act
    const opener = within(region).getByRole("button", { name: OPEN_LABEL });
    const focused = document.activeElement;

    // Assert: the destructive action and its typed confirmation do not exist before the reader
    // opens the step, nothing focused the opener, and no account read was sent.
    expect(within(region).queryByRole("button", { name: DELETE_LABEL })).toBeNull();
    expect(within(region).queryByLabelText(CONFIRM_LABEL)).toBeNull();
    expect(focused).not.toBe(opener);
    expect(focused instanceof HTMLButtonElement).toBe(false);
    // The account section itself sent no deletion request, which is the claim under test: the read
    // the journey danger zone performs on mount is a different region's own read.
    expect(fetchMock.mock.calls.every((call) => !String(call[0]).includes("/api/v1/account"))).toBe(
      true,
    );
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
