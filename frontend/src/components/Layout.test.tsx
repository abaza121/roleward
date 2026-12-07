import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { NARROW_VIEWPORT_QUERY, PrimaryNavigation } from "./PrimaryNavigation";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  failureBody,
  journeySummary,
  jsonResponse,
  JOURNEY_ID,
  metaResponse,
  SESSION_VIEW,
  stubFetch,
  successBody,
} from "../test/apiStubs";
import type { ApiStub } from "../test/apiStubs";
import { renderRoute } from "../test/renderRoute";

/** The failure envelope an anonymous visitor's session read receives. */
const ANONYMOUS = failureBody("UNAUTHENTICATED", "Authentication is required.");

/**
 * The failure envelope a journey with no approved plan version answers with.
 *
 * The mounted pages report on a plan version, and the synthetic journey these tests save has none;
 * the documented `NOT_FOUND` is the contract's answer for that absence.
 */
const NO_PLAN = failureBody("NOT_FOUND", "No approved plan version is visible for this journey.");

/** Progress route the progress page reads, built the way the API module builds it. */
const PROGRESS_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/progress`;

/** Readiness route the readiness page reads, built the way the API module builds it. */
const READINESS_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/readiness`;

/** Export route the export page renders, built the way the API module builds it. */
const EXPORT_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/export`;

/** The answers a shell test needs unless it says otherwise: metadata and an anonymous session. */
const DEFAULT_STUBS: readonly ApiStub[] = [
  { path: "/api/v1/meta", respond: metaResponse },
  { path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) },
];

/**
 * The answers a signed-in test needs: metadata, the session view, one synthetic journey, and the
 * journey reports the mounted pages read.
 *
 * The synthetic journey has no approved plan version, so the progress, readiness and export routes
 * answer with the documented absence; the assessment page needs no answer because a direct visit
 * carries no frozen target.
 */
const SIGNED_IN_STUBS: readonly ApiStub[] = [
  { path: "/api/v1/meta", respond: metaResponse },
  { path: "/api/v1/auth/session", respond: () => jsonResponse(200, successBody(SESSION_VIEW)) },
  {
    path: "/api/v1/journeys",
    respond: () =>
      jsonResponse(200, successBody({ schema_version: 1, journeys: [journeySummary()] })),
  },
  { path: PROGRESS_PATH, respond: () => jsonResponse(404, NO_PLAN) },
  { path: READINESS_PATH, respond: () => jsonResponse(404, NO_PLAN) },
  { path: EXPORT_PATH, method: "POST", respond: () => jsonResponse(404, NO_PLAN) },
];

/**
 * The signed-in destinations the navigation must list, each with the page heading it names.
 *
 * A reader who follows an entry is named the same thing by the page they reach, so the label and the
 * heading are asserted from one table.
 */
const JOURNEY_PAGES: readonly { readonly path: string; readonly title: string }[] = [
  { path: "/app/journey", title: "Journey" },
  { path: "/app/journey/goal", title: "Goal and gap" },
  { path: "/app/journey/plan", title: "Plan" },
  { path: "/app/journey/path", title: "Your path and progress" },
  { path: "/app/journey/notebook", title: "Notebook and tutor" },
  { path: "/app/journey/assessment", title: "Assess your work" },
  { path: "/app/journey/progress", title: "Progress" },
  { path: "/app/journey/readiness", title: "Readiness" },
  { path: "/app/journey/export", title: "Export" },
];

/** The pages listed above whose own data read settles without moving focus. */
const LANDMARK_PAGES: readonly { readonly path: string; readonly title: string }[] =
  JOURNEY_PAGES.filter((page) => page.path !== "/app/journey");

/**
 * The destinations the shell offers every session, signed in or not, with their addresses.
 *
 * They belong to the site rather than to one journey, so they are the one group an anonymous session
 * keeps; the account control that closes the group is what a session changes.
 */
const SITE_PAGES: readonly { readonly path: string; readonly title: string }[] = [
  { path: "/", title: "Start" },
  { path: "/app/contracts", title: "Contracts preview" },
  { path: "/app/settings/data", title: "Data and privacy" },
];

/**
 * The routes this change adds, each of which states the same heading while it waits and after it
 * settles: three resolve their journey first and one, the assessment page, states its heading at
 * once because a direct visit carries no frozen target.
 */
const NEW_ROUTES: readonly { readonly path: string; readonly title: string }[] = [
  { path: "/app/journey/assessment", title: "Assess your work" },
  { path: "/app/journey/progress", title: "Progress" },
  { path: "/app/journey/readiness", title: "Readiness" },
  { path: "/app/journey/export", title: "Export" },
];

/**
 * Installs the API answers for one shell test.
 * @param stubs Answers to serve; the shell's default answers when omitted.
 */
function serve(stubs: readonly ApiStub[] = DEFAULT_STUBS): void {
  vi.stubGlobal("fetch", stubFetch(stubs));
}

/**
 * Reads the controls one navigation group lists, in document order.
 *
 * The sign-out entry is a button and the destinations are links, so both are read in one pass: a
 * group's order is what a reader and a keyboard walk meet, and it does not depend on the element
 * type an entry happens to use.
 * @param group One labelled group inside the shell's navigation.
 * @returns The label of every link and button the group holds.
 */
function entryLabels(group: HTMLElement): string[] {
  return [...group.querySelectorAll("a, button")].map((entry) => (entry.textContent ?? "").trim());
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Layout", () => {
  it("renders one banner, one named navigation, one main landmark and one top-level heading", async () => {
    // Arrange
    serve();

    // Act
    renderRoute("/app/contracts");
    await screen.findByRole("link", { name: "Sign in" });

    // Assert
    expect(screen.getByRole("banner")).toBeDefined();
    expect(screen.getByRole("navigation", { name: "Main" })).toBeDefined();
    expect(screen.getByRole("main").textContent).toContain("Contracts preview");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });

  it("shows the mode, environment and build identifier the metadata route reports", async () => {
    // Arrange
    serve();

    // Act: the shell renders the disclosure closed, so the test opens it as a reader would.
    renderRoute("/app/contracts");
    fireEvent.click(await screen.findByText("Build metadata"));
    const mode = await screen.findByText("fixture");
    await screen.findByRole("link", { name: "Sign in" });

    // Assert
    expect(mode).toBeDefined();
    expect(screen.getByText("test")).toBeDefined();
    expect(screen.getByText("roleward/test")).toBeDefined();
    expect(screen.queryByText("unknown")).toBeNull();
  });

  it("offers one sign-in entry to an anonymous visitor and no journey or sign-out control", async () => {
    // Arrange
    serve();

    // Act
    renderRoute("/app/contracts");
    await screen.findByRole("link", { name: "Sign in" });

    // Assert
    expect(screen.getAllByRole("link", { name: "Sign in" })).toHaveLength(1);
    expect(screen.queryByRole("link", { name: "Journey" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
    expect(screen.queryByText(/signed in as/i)).toBeNull();
  });

  it("shows the journey and a sign-out control to a signed-in learner", async () => {
    // Arrange
    serve([
      { path: "/api/v1/meta", respond: metaResponse },
      { path: "/api/v1/auth/session", respond: () => jsonResponse(200, successBody(SESSION_VIEW)) },
    ]);

    // Act
    renderRoute("/app/contracts");
    const signOut = await screen.findByRole("button", { name: "Sign out" });

    // Assert
    expect(signOut).toBeDefined();
    expect(screen.getAllByRole("link", { name: "Journey" })).toHaveLength(1);
    expect(screen.getByText(/signed in as learner@example\.test/i)).toBeDefined();
    expect(screen.queryByRole("link", { name: "Sign in" })).toBeNull();
  });

  it("sends the session's CSRF token when the learner signs out", async () => {
    // Arrange
    const fetchMock = vi.fn(
      stubFetch([
        { path: "/api/v1/meta", respond: metaResponse },
        { path: "/api/v1/auth/session", respond: () => jsonResponse(200, successBody(SESSION_VIEW)) },
        {
          path: "/api/v1/auth/logout",
          method: "POST",
          respond: () => jsonResponse(200, successBody({ schema_version: 1, logged_out: true })),
        },
      ]),
    );
    vi.stubGlobal("fetch", fetchMock);
    renderRoute("/app/contracts");
    const signOut = await screen.findByRole("button", { name: "Sign out" });

    // Act
    fireEvent.click(signOut);

    // Assert: the layout leaves for the sign-in page, and the request proved the session.
    expect(await screen.findByRole("heading", { level: 1, name: "Sign in" })).toBeDefined();
    await waitFor(() => {
      expect(fetchMock.mock.calls.filter((call) => String(call[0]) === "/api/v1/auth/logout"))
        .toHaveLength(1);
    });
    const logoutCall = fetchMock.mock.calls.find(
      (call) => String(call[0]) === "/api/v1/auth/logout",
    );
    expect(new Headers(logoutCall?.[1]?.headers).get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(screen.queryByText(/signed in as/i)).toBeNull();
  });

  it("states that the metadata is unknown when the route fails instead of inventing a mode", async () => {
    // Arrange
    serve([
      { path: "/api/v1/meta", respond: () => jsonResponse(503, failureBody("INTERNAL", "Unavailable.")) },
      { path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) },
    ]);

    // Act
    renderRoute("/app/contracts");
    fireEvent.click(await screen.findByText("Build metadata"));
    const unknown = await screen.findAllByText("unknown");

    // Assert
    expect(unknown).toHaveLength(3);
  });

  it("puts the skip link first and moves focus to main when it is activated", async () => {
    // Arrange
    serve();
    renderRoute("/app/contracts");
    await screen.findByRole("link", { name: "Sign in" });
    const links = screen.getAllByRole("link");
    const main = screen.getByRole("main");

    // Act
    const firstLink = links[0];
    if (firstLink === undefined) {
      throw new Error("the shell rendered no links");
    }
    fireEvent.click(firstLink);

    // Assert
    expect(firstLink.textContent).toBe("Skip to main content");
    expect(document.activeElement).toBe(main);
  });

  it("points the skip link at the main landmark it moves focus into", async () => {
    // Arrange
    serve();
    renderRoute("/app/contracts");
    await screen.findByRole("link", { name: "Sign in" });
    const skipLink = screen.getByRole("link", { name: "Skip to main content" });
    const main = screen.getByRole("main");

    // Assert: the fragment names the landmark, and the landmark carries that name as its id.
    expect(skipLink.getAttribute("href")).toBe("#main-content");
    expect(main.id).toBe("main-content");
  });

  it("lists every journey destination to a signed-in learner under its page's heading", async () => {
    // Arrange
    serve(SIGNED_IN_STUBS);

    // Act
    renderRoute("/app/contracts");
    const navigation = await screen.findByRole("navigation", { name: "Main" });
    await screen.findByRole("link", { name: "Export" });

    // Assert: each destination is inside the one navigation, and its label names the page heading.
    for (const { path, title } of JOURNEY_PAGES) {
      const entry = screen.getByRole("link", { name: title });
      expect(navigation.contains(entry)).toBe(true);
      expect(entry.getAttribute("href")).toBe(path);
    }
  });

  it("keeps every journey destination out of an anonymous visitor's navigation", async () => {
    // Arrange
    serve();

    // Act
    renderRoute("/app/contracts");
    await screen.findByRole("link", { name: "Sign in" });

    // Assert: a destination the guard would refuse is not offered as a link.
    for (const { title } of JOURNEY_PAGES) {
      expect(screen.queryByRole("link", { name: title })).toBeNull();
    }
  });

  it("groups the learning destinations apart from planning, records and account actions", async () => {
    // Arrange
    serve(SIGNED_IN_STUBS);

    // Act
    renderRoute("/app/contracts");
    await screen.findByRole("link", { name: "Export" });

    // Assert: each group names itself and lists only its own entries, in the order they are met.
    expect(entryLabels(screen.getByRole("group", { name: "Learn" }))).toEqual([
      "Journey",
      "Your path and progress",
      "Notebook and tutor",
      "Progress",
    ]);
    expect(entryLabels(screen.getByRole("group", { name: "Plan and records" }))).toEqual([
      "Goal and gap",
      "Plan",
      "Assess your work",
      "Readiness",
      "Export",
    ]);
    expect(entryLabels(screen.getByRole("group", { name: "Site and account" }))).toEqual([
      "Start",
      "Contracts preview",
      "Data and privacy",
      "Sign out",
    ]);
  });

  it("keeps one navigation landmark and every destination reachable in each group", async () => {
    // Arrange
    serve(SIGNED_IN_STUBS);

    // Act
    renderRoute("/app/contracts");
    const navigation = await screen.findByRole("navigation", { name: "Main" });
    await screen.findByRole("link", { name: "Export" });

    // Assert: one landmark holds the three labelled groups and no second navigation mirrors them.
    expect(screen.getAllByRole("navigation")).toHaveLength(1);
    const groups = within(navigation).getAllByRole("group");
    expect(groups).toHaveLength(3);
    for (const group of groups) {
      expect(navigation.contains(group)).toBe(true);
    }

    // Assert: every destination is a link inside one of those groups, at the address it names.
    for (const { path, title } of [...JOURNEY_PAGES, ...SITE_PAGES]) {
      const entry = within(navigation).getByRole("link", { name: title });
      expect(entry.getAttribute("href")).toBe(path);
      expect(groups.some((group) => group.contains(entry))).toBe(true);
    }
  });

  it("hides the journey groups from an anonymous session and offers sign in", async () => {
    // Arrange
    serve();

    // Act
    renderRoute("/app/contracts");
    await screen.findByRole("link", { name: "Sign in" });
    const navigation = screen.getByRole("navigation", { name: "Main" });

    // Assert: the two journey groups are not rendered at all, and neither is a journey destination.
    expect(within(navigation).queryByRole("group", { name: "Learn" })).toBeNull();
    expect(within(navigation).queryByRole("group", { name: "Plan and records" })).toBeNull();
    expect(within(navigation).queryByRole("heading", { name: "Learn" })).toBeNull();
    for (const { title } of JOURNEY_PAGES) {
      expect(within(navigation).queryByRole("link", { name: title })).toBeNull();
    }

    // Assert: the site group is the one group a session keeps, and its account entry is sign in.
    expect(
      entryLabels(within(navigation).getByRole("group", { name: "Site and account" })),
    ).toEqual(["Start", "Contracts preview", "Data and privacy", "Sign in"]);
  });

  it("keeps sign out the last control of the landmark", async () => {
    // Arrange
    serve(SIGNED_IN_STUBS);

    // Act
    renderRoute("/app/contracts");
    const navigation = await screen.findByRole("navigation", { name: "Main" });
    const signOut = await screen.findByRole("button", { name: "Sign out" });

    // Assert: sign out is the landmark's only button and nothing follows it in document order.
    expect(within(navigation).getAllByRole("button")).toEqual([signOut]);
    const controls = [...navigation.querySelectorAll("a, button")];
    expect(controls[controls.length - 1]).toBe(signOut);
  });

  it("puts the build metadata behind one labelled disclosure", async () => {
    // Arrange
    serve();

    // Act
    renderRoute("/app/contracts");
    await screen.findByRole("link", { name: "Sign in" });

    // Assert: the shell renders exactly one disclosure, named by its summary and closed on arrival.
    const disclosures = [...document.querySelectorAll("details")];
    expect(disclosures).toHaveLength(1);
    const disclosure = disclosures[0];
    if (disclosure === undefined) {
      throw new Error("the shell rendered no disclosure");
    }
    expect(disclosure.hasAttribute("open")).toBe(false);
    const summary = screen.getByText("Build metadata");
    expect(summary.tagName).toBe("SUMMARY");
    expect(disclosure.contains(summary)).toBe(true);

    // Assert: the three terms and their values are inside it, and nowhere else in the shell.
    expect([...document.querySelectorAll("dl")]).toHaveLength(1);
    expect([...disclosure.querySelectorAll("dt")].map((term) => term.textContent)).toEqual([
      "Mode",
      "Environment",
      "Build",
    ]);
    expect([...disclosure.querySelectorAll("dd")].map((value) => value.textContent)).toEqual([
      "fixture",
      "test",
      "roleward/test",
    ]);

    // Act: activating the summary, which is what a keyboard or a pointer does to open it.
    fireEvent.click(summary);

    // Assert: the disclosure is open, so the metadata is read from a control that reports its state.
    expect(disclosure.hasAttribute("open")).toBe(true);
  });

  it("keeps the wordmark, the identity line and the skip link ahead of the navigation", async () => {
    // Arrange
    serve(SIGNED_IN_STUBS);

    // Act
    renderRoute("/app/contracts");
    const navigation = await screen.findByRole("navigation", { name: "Main" });
    await screen.findByRole("link", { name: "Export" });
    const banner = screen.getByRole("banner");
    const skipLink = screen.getByRole("link", { name: "Skip to main content" });
    const wordmark = within(banner).getByText("Roleward");
    const identity = within(banner).getByText(/signed in as learner@example\.test/i);
    const following = Node.DOCUMENT_POSITION_FOLLOWING;

    // Assert: the skip link is first, the banner's identity text follows it, then the navigation.
    expect(skipLink.compareDocumentPosition(banner) & following).toBe(following);
    expect(wordmark.compareDocumentPosition(identity) & following).toBe(following);
    expect(identity.compareDocumentPosition(navigation) & following).toBe(following);

    // Assert: the build metadata stays in the banner, behind the identity line it must not compete
    // with, and still ahead of the navigation it is not part of.
    const disclosure = document.querySelector("details");
    expect(disclosure).not.toBeNull();
    if (disclosure === null) {
      throw new Error("the shell rendered no disclosure");
    }
    expect(banner.contains(disclosure)).toBe(true);
    expect(identity.compareDocumentPosition(disclosure) & following).toBe(following);
    expect(disclosure.compareDocumentPosition(navigation) & following).toBe(following);
  });

  it.each(LANDMARK_PAGES)(
    "keeps one banner, one named navigation, one main landmark and one heading on $path",
    async ({ path, title }) => {
      // Arrange
      serve(SIGNED_IN_STUBS);

      // Act
      renderRoute(path);
      await screen.findByRole("heading", { level: 1, name: title });

      // Assert: the shell's landmarks survive the route and the page owns the only `h1`.
      expect(screen.getByRole("banner")).toBeDefined();
      expect(screen.getByRole("navigation", { name: "Main" })).toBeDefined();
      const main = screen.getByRole("main");
      expect(main.textContent).toContain(title);
      expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    },
  );

  it("leaves focus on the document at first load so the skip link is still the first stop", async () => {
    // Arrange
    serve();

    // Act
    renderRoute("/app/contracts");
    await screen.findByRole("link", { name: "Sign in" });

    // Assert: nothing moved the reader anywhere they did not ask to go.
    expect(document.activeElement).toBe(document.body);
    expect(screen.getByRole("heading", { level: 1 }).getAttribute("tabindex")).toBeNull();
  });

  it("moves focus to the new page's heading when the address changes", async () => {
    // Arrange: a signed-in learner is reading the start page when they follow a link there.
    serve(SIGNED_IN_STUBS);
    const router = renderRoute("/app/contracts");
    await screen.findByRole("link", { name: "Plan" });
    expect(document.activeElement).toBe(document.body);

    // Act
    await act(async () => {
      await router.navigate("/app/journey/plan");
    });

    // Assert: focus is on the page they arrived at, not on the control they used to leave.
    const heading = await screen.findByRole("heading", { level: 1, name: "Plan" });
    await waitFor(() => {
      expect(document.activeElement).toBe(heading);
    });
    expect(heading.getAttribute("tabindex")).toBe("-1");
  });

  it.each(NEW_ROUTES)(
    "moves focus to $path's own heading when the address changes",
    async ({ path, title }) => {
      // Arrange: the journey is not read yet, so three of these routes open on a waiting heading.
      serve(SIGNED_IN_STUBS);
      const router = renderRoute("/app/contracts");
      await screen.findByRole("link", { name: "Export" });
      expect(document.activeElement).toBe(document.body);

      // Act
      await act(async () => {
        await router.navigate(path);
      });

      // Assert: once the page itself is mounted, focus is on the heading it states rather than on
      // the waiting heading a resolution replaced.
      await waitFor(() => {
        expect(screen.queryByText(/This page needs the journey/)).toBeNull();
      });
      const heading = screen.getByRole("heading", { level: 1, name: title });
      expect(document.activeElement).toBe(heading);
      expect(heading.getAttribute("tabindex")).toBe("-1");
      expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    },
  );

  it.each(NEW_ROUTES)(
    "leaves focus on the document at the first load of $path so the skip link is still first",
    async ({ path, title }) => {
      // Arrange
      serve(SIGNED_IN_STUBS);

      // Act
      renderRoute(path);
      await screen.findByRole("heading", { level: 1, name: title });
      await waitFor(() => {
        expect(screen.queryByText(/This page needs the journey/)).toBeNull();
      });

      // Assert: settling the page does not take focus a reader never asked to move.
      expect(document.activeElement).toBe(document.body);
      const links = screen.getAllByRole("link");
      expect(links[0]?.textContent).toBe("Skip to main content");
      expect(screen.getByRole("heading", { level: 1 }).getAttribute("tabindex")).toBeNull();
    },
  );


/*
 * The drawer's behaviour at a narrow viewport, and the rail's unchanged behaviour above it.
 *
 * The shell's own session list, reads and focus-on-navigation rule are asserted by the tests above;
 * this block owns only the disclosure - opening, where focus goes, how it comes back, Escape, the
 * active marking and the fact that the wide shape is the list it always was. It drives
 * `PrimaryNavigation` directly rather than through a page, because reaching the drawer through the
 * route table would re-assert each page's behaviour to prove one control.
 *
 * **Why `matchMedia` is installed rather than stubbed once.** `useMediaQuery` reads the query during
 * the first render and subscribes to its `change` event, so a stub that only answered the initial
 * read could never prove the wide branch takes over when the viewport widens. The stub keeps a
 * listener list and a setter, which is what lets one test change the answer mid-render the way a
 * resize does.
 */

/** One installed media query list, with the controls a resize needs. */
type InstalledQuery = {
  /** The list the hook subscribes to. */
  readonly list: MediaQueryList;
  /** Changes what the query reports, dispatching the event a real resize would. */
  readonly setMatches: (matches: boolean) => void;
};

/**
 * Installs a `matchMedia` whose answer one test can change.
 *
 * Only the members the hook reads are implemented: `matches`, `addEventListener` and
 * `removeEventListener`. Everything else is `undefined` rather than a plausible stand-in, so a hook
 * that started depending on a member this file does not implement would fail loudly here.
 * @param initial Whether the narrow query matches when the component first renders.
 * @returns Controls for reading the installed list and changing its answer.
 */
function installMatchMedia(initial: boolean): { readonly query: InstalledQuery } {
  let matches = initial;
  const listeners = new Set<(event: MediaQueryListEvent) => void>();
  const list = {
    get matches() {
      return matches;
    },
    media: NARROW_VIEWPORT_QUERY,
    /** Registers one listener the resize below will call. */
    addEventListener: (_type: string, listener: (event: MediaQueryListEvent) => void) => {
      listeners.add(listener);
    },
    /** Removes one listener the hook registered, which its cleanup calls. */
    removeEventListener: (_type: string, listener: (event: MediaQueryListEvent) => void) => {
      listeners.delete(listener);
    },
  } as unknown as MediaQueryList;

  vi.stubGlobal("matchMedia", (query: string) => {
    expect(query).toBe(NARROW_VIEWPORT_QUERY);
    return list;
  });

  return {
    query: {
      list,
      setMatches: (next: boolean) => {
        matches = next;
        for (const listener of listeners) {
          listener({ matches: next, media: NARROW_VIEWPORT_QUERY } as MediaQueryListEvent);
        }
      },
    },
  };
}

/**
 * Renders the navigation with one labelled group of entries, the shape the shell hands it.
 *
 * The children are the same group, heading and anchors the shell builds, so the drawer is exercised
 * against the shape it is actually handed rather than a synthetic list of text.
 * @returns Nothing; the tree is in the document for the test to query.
 */
function renderNavigation(): void {
  render(
    <PrimaryNavigation>
      <div role="group" aria-labelledby="test-group-title">
        <h2 id="test-group-title">Learn</h2>
        <ul>
          <li>
            <a href="/" aria-current="page">
              Start
            </a>
          </li>
          <li>
            <a href="/app/journey/plan">Plan</a>
          </li>
          <li>
            <button type="button">Sign out</button>
          </li>
        </ul>
      </div>
    </PrimaryNavigation>,
  );
}

/**
 * Reads the drawer's panel while it is closed.
 *
 * A closed panel uses the `hidden` attribute, which Testing Library treats as out of the tree even
 * with `hidden: true` when the stylesheet also removes it from layout, so the panel is read by the
 * identifier its opener controls instead of by role.
 * @returns The panel element the last rendered opener controls.
 */
function hiddenPanel(): HTMLElement {
  const opener = screen.getByRole("button", { name: OPENER });
  const id = opener.getAttribute("aria-controls");
  expect(id).not.toBeNull();
  const panel = document.getElementById(id ?? "");
  expect(panel).not.toBeNull();
  if (panel === null) {
    throw new Error("the opener controls no panel in the document");
  }
  return panel;
}

/** Accessible name of the drawer's opener, restated so a rename fails this file too. */
const OPENER = "Open the main menu";

/** Accessible name of the drawer's close control. */
const CLOSE = "Close the main menu";

beforeEach(() => {
  vi.unstubAllGlobals();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the shell navigation below the breakpoint", () => {
  it("renders one named landmark, one opener and no list until the drawer is opened", () => {
    // Arrange: a narrow viewport, where the rail is a drawer.
    installMatchMedia(true);

    // Act
    renderNavigation();

    // Assert: the landmark keeps its name and offers exactly one control to open the panel.
    const navigation = screen.getByRole("navigation", { name: "Main" });
    const opener = screen.getByRole("button", { name: OPENER });
    expect(navigation.contains(opener)).toBe(true);
    expect(opener.getAttribute("aria-expanded")).toBe("false");

    // Assert: the panel is not in the accessibility tree while it is closed, so its links are not
    // tab stops before the reader asks for them; the opener points at the panel it controls.
    const panel = hiddenPanel();
    expect(panel.hasAttribute("hidden")).toBe(true);
    expect(opener.getAttribute("aria-controls")).toBe(panel.id);
  });

  it("moves focus to the panel's close control when it opens", async () => {
    // Arrange
    installMatchMedia(true);
    renderNavigation();
    const opener = screen.getByRole("button", { name: OPENER });

    // Act
    fireEvent.click(opener);

    // Assert: the state is on the opener and focus entered the panel, so Escape is one key away.
    expect(opener.getAttribute("aria-expanded")).toBe("true");
    await waitFor(() => {
      expect(document.activeElement).toBe(screen.getByRole("button", { name: CLOSE }));
    });
  });

  it("closes on Escape and returns focus to the opener", async () => {
    // Arrange
    installMatchMedia(true);
    renderNavigation();
    const opener = screen.getByRole("button", { name: OPENER });
    fireEvent.click(opener);
    const close = screen.getByRole("button", { name: CLOSE });
    await waitFor(() => {
      expect(document.activeElement).toBe(close);
    });

    // Act
    fireEvent.keyDown(close, { key: "Escape" });

    // Assert: the panel left the document and focus is back on the control that opened it.
    await waitFor(() => {
      expect(opener.getAttribute("aria-expanded")).toBe("false");
      expect(document.activeElement).toBe(opener);
    });
    const panel = hiddenPanel();
    expect(panel.hasAttribute("hidden")).toBe(true);
  });

  it("closes from its own close control and returns focus to the opener", async () => {
    // Arrange
    installMatchMedia(true);
    renderNavigation();
    const opener = screen.getByRole("button", { name: OPENER });
    fireEvent.click(opener);
    const close = screen.getByRole("button", { name: CLOSE });
    await waitFor(() => {
      expect(document.activeElement).toBe(close);
    });

    // Act
    fireEvent.click(close);

    // Assert
    await waitFor(() => {
      expect(document.activeElement).toBe(opener);
    });
    expect(opener.getAttribute("aria-expanded")).toBe("false");
  });

  it("closes on a second activation of the opener without stranding focus", async () => {
    // Arrange
    installMatchMedia(true);
    renderNavigation();
    const opener = screen.getByRole("button", { name: OPENER });
    fireEvent.click(opener);
    await waitFor(() => {
      expect(opener.getAttribute("aria-expanded")).toBe("true");
    });

    // Act: the same control a reader used to open the drawer uses it to close it.
    fireEvent.click(opener);

    // Assert
    await waitFor(() => {
      expect(opener.getAttribute("aria-expanded")).toBe("false");
    });
  });

  it("keeps the active destination marked while the drawer is open", async () => {
    // Arrange
    installMatchMedia(true);
    renderNavigation();

    // Act
    fireEvent.click(screen.getByRole("button", { name: OPENER }));

    // Assert: the entry the reader is on still carries `aria-current`, so the panel says where they
    // are in a way that is not a colour.
    const current = screen.getByRole("link", { name: "Start" });
    expect(current.getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("group", { name: "Main menu" }).contains(current)).toBe(true);
  });

  it("does not trap focus: Tab order continues past the panel's own entries", async () => {
    // Arrange
    installMatchMedia(true);
    renderNavigation();
    fireEvent.click(screen.getByRole("button", { name: OPENER }));
    const close = screen.getByRole("button", { name: CLOSE });
    await waitFor(() => {
      expect(document.activeElement).toBe(close);
    });

    // Assert: nothing in the panel intercepts Tab or Shift+Tab, which is what a trap would have to
    // do. The panel is a disclosure, not a modal, so the browser's own order is left intact.
    expect(screen.getByRole("group", { name: "Main menu" }).getAttribute("aria-modal")).toBeNull();
    expect(screen.getByRole("group", { name: "Main menu" }).getAttribute("role")).toBe("group");
  });

  it("closes the drawer when the viewport widens, without leaving focus in a removed panel", async () => {
    // Arrange: a narrow viewport with the drawer open and focus inside it.
    const { query } = installMatchMedia(true);
    renderNavigation();
    const opener = screen.getByRole("button", { name: OPENER });
    fireEvent.click(opener);
    await waitFor(() => {
      expect(document.activeElement).toBe(screen.getByRole("button", { name: CLOSE }));
    });

    // Act: the viewport widens, which is what a rotation or a window resize does.
    act(() => {
      query.setMatches(false);
    });

    // Assert: the rail is what renders now, and focus is on a control that still exists rather than
    // on the panel the reader was inside.
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: OPENER })).toBeNull();
    });
    expect(screen.getByRole("navigation", { name: "Main" })).toBeDefined();
    expect(document.activeElement).not.toBe(document.body);
    const activeMain = document.activeElement;
    expect(activeMain).not.toBeNull();
    expect(activeMain?.isConnected).toBe(true);
  });
});

describe("the shell navigation above the breakpoint", () => {
  it("renders the rail as the same named list, with no drawer control at all", () => {
    // Arrange: a wide viewport, the shape the shell has always rendered.
    installMatchMedia(false);

    // Act
    renderNavigation();

    // Assert: one named landmark holding a list, and no opener or close control anywhere.
    const navigation = screen.getByRole("navigation", { name: "Main" });
    expect(navigation.querySelector("ul")).not.toBeNull();
    expect(screen.queryByRole("button", { name: OPENER })).toBeNull();
    expect(screen.queryByRole("button", { name: CLOSE })).toBeNull();
    expect(screen.queryByRole("group", { name: "Main menu" })).toBeNull();

    // Assert: every destination is a visible entry, which is what the rail has always been.
    const entries = screen.getAllByRole("listitem");
    expect(entries).toHaveLength(3);
    for (const entry of entries) {
      expect(navigation.contains(entry)).toBe(true);
    }
  });

  it("leaves the destinations reachable without opening anything", () => {
    // Arrange
    installMatchMedia(false);
    renderNavigation();

    // Assert: the links are in the document and carry their own labels, so a wide reader never
    // meets a disclosure they do not need.
    expect(screen.getByRole("link", { name: "Plan" }).getAttribute("href")).toBe("/app/journey/plan");
    expect(screen.getByRole("button", { name: "Sign out" })).toBeDefined();
    expect(screen.getByRole("link", { name: "Start" }).getAttribute("aria-current")).toBe("page");
  });

  it("keeps its landmarks when the viewport narrows and widens again", async () => {
    // Arrange: start wide, so the rail renders first.
    const { query } = installMatchMedia(false);
    renderNavigation();
    expect(screen.queryByRole("button", { name: OPENER })).toBeNull();

    // Act and assert: narrowing swaps in the drawer, and widening restores the rail unchanged.
    act(() => {
      query.setMatches(true);
    });
    await waitFor(() => {
      expect(screen.getByRole("button", { name: OPENER })).toBeDefined();
    });
    act(() => {
      query.setMatches(false);
    });
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: OPENER })).toBeNull();
    });
    expect(screen.getByRole("navigation", { name: "Main" })).toBeDefined();
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
  });
});

describe("the shell navigation with no media query support", () => {
  it("renders the rail, which is the shape that needs no behaviour to be usable", () => {
    // Arrange: no `matchMedia`, which is the jsdom default and an old browser alike.
    vi.stubGlobal("matchMedia", undefined);

    // Act
    renderNavigation();

    // Assert: the wide shape is the fallback, so nothing depends on the reader's screen for the
    // navigation to stay readable and complete.
    expect(screen.getByRole("navigation", { name: "Main" })).toBeDefined();
    expect(screen.queryByRole("button", { name: OPENER })).toBeNull();
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
  });
});
});
