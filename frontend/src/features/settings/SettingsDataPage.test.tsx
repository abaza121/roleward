import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";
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
 * the heading followed immediately by each paragraph and list item. The telemetry field list, the
 * content families the routes commit and the stored categories the inventory names were corrected
 * against the tree; every other character is the disclosure the page already carried.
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
  "<storage path>/telemetry/events-YYYY-MM-DD.jsonl. Each line carries the event name, the UTC " +
  "time, the request identifier and one closed, per-event allowlist of fields: a request event " +
  "carries the method, the matched route template, the response status and the duration; an account " +
  "or journey event carries the route template and the response status; an operation event adds the " +
  "registered operation name, and the retrieval event adds a bounded count. A request failure and a " +
  "budget refusal add the typed error code, and a field outside the event’s own row is refused. It " +
  "holds no email address, password, token, CSRF value, journey identifier, title, query string, " +
  "request body or response body." +
  "The engine tables for versioned records, the event journal, operation runs and replay keys exist " +
  "in the database. Creating or replacing a journey writes the journey record, the operation run " +
  "that committed it and the replay key that makes a retry repeat the same result; the event " +
  "journal holds only synthetic rows from a developer verification command. The mounted routes also " +
  "commit five families of content: the analysis inputs a journey was built from, its plan and " +
  "path, its notebook lessons and tutor sessions, its assessment attempts and evaluations, and the " +
  "source packs and snapshots the notebook cites. Evidence is minted only by an accepted evaluation, " +
  "and no route writes an evidence record on its own." +
  "Nothing else is stored. Besides those records, the database holds the private job and CV text " +
  "you submit, the source packs, snapshots and the passages cut from them, your attempts, " +
  "evaluations and reviews, and the evidence and skill projections derived from them. Only synthetic " +
  "content may be entered until the sign-off checklist’s D-3…D-7 items are answered, so a real " +
  "person’s data must not enter any of those families before then.";

/**
 * The frozen text of the model-provider disclosure, exactly as the page renders it.
 *
 * The live transport is described as it exists behind the operator mode rather than as absent, and
 * the paragraph that would have called live mode a future condition now states what a live request
 * sends. Fixture mode and the provider-retention position are unchanged.
 */
const PROVIDER_DISCLOSURE =
  "Model providers and your content" +
  "This build runs in fixture mode by default, and fixture mode makes no call to a model provider. " +
  "The answer on the contracts preview comes from a frozen synthetic file in this repository." +
  "A live OpenAI-compatible transport exists behind an explicit operator mode. Fixture mode is the " +
  "default, CI never sets live, and no configuration in this repository’s tests can call a " +
  "provider." +
  "When an operator turns live mode on, the job advert, CV and prompt text of a request are sent to " +
  "that OpenAI-compatible provider. The provider address and model are operator settings, and the " +
  "API key stays on the server." +
  "No provider retention is assumed. Nothing here relies on a provider deleting what it receives, " +
  "and the provider’s terms are an open item on the operator’s sign-off checklist.";

/**
 * The frozen text of the retention disclosure, exactly as the page renders it.
 *
 * The three retention values are a definition list, so their term and value arrive with no
 * separator; that concatenation is the rendered text and is asserted as it is. The implementation
 * sentences say the windows are implemented, unscheduled and operator-run; the provisional label is
 * the owner's contested decision and deliberately stays as it was.
 */
const RETENTION_DISCLOSURE =
  "How long data is kept" +
  "The retention defaults are 90 days, 30 days and 14 days. All three are provisional pending legal " +
  "review and are not approved policy." +
  "Journey content90 days after the last activityTelemetry30 daysBackups14 days" +
  "All three windows are implemented as one operator-run command rather than a scheduled job. An " +
  "operator can run purge-retention once to apply the three retention windows; nothing schedules " +
  "it, so nothing is deleted on a timer. Until that run, journey content stays in the SQLite file " +
  "and a backup stays in its directory." +
  "Telemetry is off by default. When local mode is on, the 30-day value is implemented as a " +
  "purge_expired helper that purge-retention calls, but no scheduler calls it, so event files stay " +
  "until an operator runs the command or removes them. The 30-day value is provisional pending " +
  "legal review.";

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

/** Accessible name of the summary region that leads the page. */
const SUMMARY_REGION_NAME = "The four facts that matter most";

/** Accessible name of the region the mounted account control renders on the page. */
const ACCOUNT_REGION_NAME = "Delete your account";

/** Accessible name of the region the mounted journey control renders on the page. */
const JOURNEY_REGION_NAME = "Delete a journey or a source";

/** Label of the one control that opens the account deletion confirmation step. */
const OPEN_LABEL = "Open the deletion confirmation";

/** Label of the destructive action the closed step must not offer or focus. */
const DELETE_LABEL = "Delete this account and all of its data";

/** Label of the typed confirmation the closed step must not render. */
const CONFIRM_LABEL = "Type the email address of this account to confirm";

/** Caption of the receipt table a completed deletion renders. */
const RECEIPT_CAPTION = "Rows the server removed, by stored family";

/** Summary fact terms, in the order the page states them. */
const SUMMARY_FACTS = ["What is stored", "What is backed up", "What is not deleted", "What is measured"];

/** Summary control links and the address each one must reach. */
const SUMMARY_CONTROLS = [
  { name: "Account deletion control", href: "#account-deletion" },
  { name: "Journey and source deletion control", href: "#journey-deletion" },
  { name: "Notebook source selection", href: "/app/journey/notebook" },
  { name: "Journey export", href: "/app/journey/export" },
] as const;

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
 * Renders the page in the session context and the router the shell provides.
 *
 * The page links to the notebook and export routes, so the render needs a router even though the
 * test navigates nowhere: a link renders its `href` from the router's basename without reading.
 * @param session View the mounted account control reads, or null for an anonymous visitor.
 * @returns The page's own region: the summary and the five disclosures.
 */
function renderPage(session: SessionView | null = null): HTMLElement {
  render(
    <MemoryRouter>
      <SessionContext.Provider value={pageSession(session)}>
        <SettingsDataPage />
      </SessionContext.Provider>
    </MemoryRouter>,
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

    // Assert: the summary leads with a labelled region rather than a sixth disclosure heading, so
    // the page still presents exactly the five disclosures it always carried.
    expect(topLevel).toHaveLength(1);
    expect(within(page).getByRole("heading", { level: 1, name: "Data and privacy" })).toBeDefined();
    expect(sections.map((heading) => heading.textContent)).toEqual([...DISCLOSURE_HEADINGS]);
    expect(screen.getByRole("region", { name: SUMMARY_REGION_NAME })).toBeDefined();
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

  it("states that a live transport exists only behind the operator mode", () => {
    // Arrange
    const page = renderPage();

    // Act
    const text = page.textContent ?? "";

    // Assert: `adapters/llm/live.py` implements the gateway behind the operator setting, so the
    // page no longer denies it. Fixture mode stays the default and the test network guard blocks
    // every outbound socket (`backend/tests/conftest.py`), which is what the last clause states.
    expect(text).toContain("fixture mode makes no call to a model provider");
    expect(text).toContain("A live OpenAI-compatible transport exists behind an explicit operator mode");
    expect(text).toContain(
      "Fixture mode is the default, CI never sets live, and no configuration in this repository’s tests can call a provider",
    );
    expect(text).not.toContain("no live transport");
    expect(text).not.toContain("Live mode is a future condition");
    expect(text).toContain("job advert, CV and prompt text");
    expect(text).toContain("API key stays on the server");
    expect(text).toContain("No provider retention is assumed");
  });

  it("names the content families the routes write", () => {
    // Arrange
    const page = renderPage();

    // Act
    const text = page.textContent ?? "";

    // Assert: the five families each mounted router commits, named rather than counted. The
    // evidence rule is the one restriction the routes keep: only an accepted evaluation mints it.
    expect(text).toContain("the analysis inputs a journey was built from");
    expect(text).toContain("its plan and path");
    expect(text).toContain("its notebook lessons and tutor sessions");
    expect(text).toContain("its assessment attempts and evaluations");
    expect(text).toContain("the source packs and snapshots the notebook cites");
    expect(text).toContain("Evidence is minted only by an accepted evaluation");
    expect(text).not.toContain("no route writes analysis, plan, lesson, source or assessment content");
  });

  it("names the stored categories the inventory lists", () => {
    // Arrange
    const page = renderPage();

    // Act
    const text = page.textContent ?? "";

    // Assert: the four inventory families, in place of the sentence that denied them. The
    // synthetic-only restriction stays, with the open sign-off items that make it apply.
    expect(text).toContain("private job and CV text you submit");
    expect(text).toContain("source packs, snapshots and the passages cut from them");
    expect(text).toContain("attempts, evaluations and reviews");
    expect(text).toContain("evidence and skill projections derived from them");
    expect(text).toContain("Only synthetic content may be entered");
    expect(text).toContain("D-3…D-7");
    expect(text).not.toContain(
      "holds no CV, job advert, source pack, assessment or evidence record",
    );
  });

  it("describes the telemetry allowlist as the code publishes it", () => {
    // Arrange
    const page = renderPage();

    // Act
    const text = page.textContent ?? "";

    // Assert: these are the rows of `ALLOWED_FIELDS` in `api/telemetry.py` read as the sink writes
    // them — request, domain, operation and retrieval — and "only" no longer names one flat list.
    expect(text).toContain("Telemetry is off by default, and with it off no event file is created");
    expect(text).toContain("one JSON object per line");
    expect(text).toContain("<storage path>/telemetry/events-YYYY-MM-DD.jsonl");
    expect(text).toContain("one closed, per-event allowlist of fields");
    expect(text).toContain(
      "a request event carries the method, the matched route template, the response status and the duration",
    );
    expect(text).toContain("an account or journey event carries the route template and the response status");
    expect(text).toContain("an operation event adds the registered operation name");
    expect(text).toContain("the retrieval event adds a bounded count");
    expect(text).toContain("A request failure and a budget refusal add the typed error code");
    expect(text).toContain("holds no email address, password, token, CSRF value");
    expect(text).toContain("journey identifier, title, query string, request body or response body");
    // The claims the sink replaced: no copy may still promise the stream for a later milestone or
    // flatten the allowlist into one list of fields every event carries.
    expect(text).not.toContain("A line holds only the event name");
    expect(text).not.toContain("Telemetry is not recorded at all yet");
    expect(text).not.toContain("allowlisted event stream planned for a later milestone");
  });

  it("says the retention windows are implemented, unscheduled and operator-run", () => {
    // Arrange
    const page = renderPage();

    // Act
    const text = page.textContent ?? "";

    // Assert: the command exists (`dev/cli.py` `purge-retention`, `dev/retention.py`), nothing
    // schedules it, and the three values it applies are the 90, 30 and 14 day windows.
    expect(text).toContain("90 days after the last activity");
    expect(text).toContain("30 days");
    expect(text).toContain("14 days");
    expect(text).toContain("provisional pending legal review");
    expect(text).toContain("All three windows are implemented as one operator-run command");
    expect(text).toContain(
      "An operator can run purge-retention once to apply the three retention windows",
    );
    expect(text).toContain("nothing schedules it, so nothing is deleted on a timer");
    expect(text).toContain("the 30-day value is implemented as a purge_expired helper");
    expect(text).toContain("no scheduler calls it");
    expect(text).not.toContain("No purge job exists yet");
    expect(text).not.toContain("still have to be implemented");
    expect(text).not.toContain("not behaviour you can rely on");
  });

  it("scopes the backup claim to copies inside the window", () => {
    // Arrange
    const page = renderPage();

    // Act
    const text = page.textContent ?? "";

    // Assert: the operator's manual route is scoped to a copy inside the 14-day window, the
    // command that removes an older copy is named, and account deletion still does not reach it.
    expect(text).toContain("For your own account, use the account deletion control");
    expect(text).toContain("written request");
    expect(text).toContain("operator who runs this build");
    expect(text).toContain("by hand from the SQLite file");
    expect(text).toContain("inside the 14-day window");
    expect(text).toContain("documented backup command");
    expect(text).toContain("purge-retention");
    expect(text).toContain("deleting the account does not remove it");
    expect(text).not.toContain("that is the only route for a backup");
    expect(text).not.toContain("There is no automated control");
  });

  it("puts the high-impact facts and the control links above the build description", () => {
    // Arrange
    renderPage();
    const region = screen.getByRole("region", { name: SUMMARY_REGION_NAME });
    const stored = screen.getByRole("region", { name: "What this build stores" });
    const providers = screen.getByRole("region", { name: "Model providers and your content" });

    // Act
    const text = region.textContent ?? "";

    // Assert: the facts and links lead, the build description and the provenance copy follow, and
    // every control the summary names is reachable from it. The summary label is a paragraph, so
    // the page still presents its five disclosures as the only placed headings.
    expect(within(region).queryByRole("heading")).toBeNull();
    expect(precedes(region, stored)).toBe(true);
    expect(precedes(region, providers)).toBe(true);
    for (const fact of SUMMARY_FACTS) {
      expect(text).toContain(fact);
    }
    for (const control of SUMMARY_CONTROLS) {
      const link = within(region).getByRole("link", { name: control.name });
      expect(link.getAttribute("href")).toBe(control.href);
    }
  });

  it("keeps every control, typed confirmation and receipt exactly as it behaved", async () => {
    // Arrange: a signed-in view renders both mounted regions in their closed state.
    const page = renderPage(SESSION_VIEW);
    const region = accountRegion();
    const journey = screen.getByRole("region", { name: JOURNEY_REGION_NAME });

    // Act
    const opener = within(region).getByRole("button", { name: OPEN_LABEL });
    const focused = document.activeElement;
    const closedState = {
      destructive: within(region).queryByRole("button", { name: DELETE_LABEL }),
      typed: within(region).queryByLabelText(CONFIRM_LABEL),
      receipt: within(page).queryByText(RECEIPT_CAPTION),
    };

    // Assert: nothing destructive or receipt-shaped exists before the reader opens the step, the
    // page adds no control of its own, and the journey danger zone is still mounted beside it.
    expect(closedState.destructive).toBeNull();
    expect(closedState.typed).toBeNull();
    expect(closedState.receipt).toBeNull();
    expect(focused).not.toBe(opener);
    expect(page.querySelector("button, form, input, textarea")).toBeNull();
    expect(within(page).queryByText("The account was deleted")).toBeNull();
    expect(within(journey).getByRole("heading", { level: 2, name: JOURNEY_REGION_NAME })).toBeDefined();

    // Act: the opener reveals the same typed confirmation and disabled destructive action.
    fireEvent.click(opener);
    const typed = await within(region).findByLabelText(CONFIRM_LABEL);
    const destructive = within(region).getByRole("button", { name: DELETE_LABEL });

    // Assert: the confirmation is the control it was, the destructive action stays disabled until
    // the exact address is typed, and Cancel returns to the closed step.
    expect(typed).toBeDefined();
    expect(destructive).toHaveProperty("disabled", true);
    expect(within(region).queryByText(RECEIPT_CAPTION)).toBeNull();
    fireEvent.click(within(region).getByRole("button", { name: "Cancel" }));
    expect(within(region).getByRole("button", { name: OPEN_LABEL })).toBeDefined();
    expect(within(region).queryByLabelText(CONFIRM_LABEL)).toBeNull();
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
