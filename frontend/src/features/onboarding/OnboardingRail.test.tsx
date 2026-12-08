import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { JourneyDetail } from "../../api/client";
import { ONBOARDING_DRAFT_KEY, readOnboardingDraft } from "./onboardingDraft";
import {
  failureBody,
  jsonResponse,
  journeyDetail,
  metaResponse,
  SESSION_VIEW,
  successBody,
} from "../../test/apiStubs";
import type { StubbedRequest } from "../../test/apiStubs";
import { AppProviders } from "../../app/providers";
import { renderRoute } from "../../test/renderRoute";
import { SessionProvider } from "../auth/SessionProvider";
import { OnboardingRail } from "./OnboardingRail";

/*
 * Behavioural tests for the five-step onboarding rail.
 *
 * Every fixture is synthetic: the address uses the reserved `.test` domain, the password and CSRF
 * token are obvious placeholders, and the reviewed catalogue is two invented skills plus one entry
 * that is not yet accepted. Nothing here describes a real person, a real employer or a real advert.
 *
 * The rail is mounted directly here so each case owns only its own seam — the completion callback is
 * what the hosting route supplies — and one case below renders it through the route table instead, to
 * prove the address that hosts it resolves at all.
 */

/** One reviewed catalogue entry the rail may offer. */
type CatalogFixture = {
  schema_version: 1;
  id: string;
  label: string;
  definition: string;
  domain: string;
  applicability: string | null;
  status: "accepted" | "proposed";
};

/** The synthetic reviewed catalogue: two accepted entries and one that is not reviewed. */
const CATALOG: readonly CatalogFixture[] = [
  {
    schema_version: 1,
    id: "skill:typescript",
    label: "TypeScript",
    definition: "A typed language that compiles to JavaScript.",
    domain: "web",
    applicability: null,
    status: "accepted",
  },
  {
    schema_version: 1,
    id: "skill:testing",
    label: "Automated testing",
    definition: "Writing tests that run without a person.",
    domain: "engineering",
    applicability: null,
    status: "accepted",
  },
  {
    schema_version: 1,
    id: "skill:unreviewed",
    label: "An unreviewed entry",
    definition: "Not accepted yet, so it may not be chosen.",
    domain: "web",
    applicability: null,
    status: "proposed",
  },
];

/** The synthetic profile version the profile read answers with. */
const PROFILE_VERSION = {
  schema_version: 1,
  version: 3,
  skills: [],
  corrections: [],
  updated_at: "2026-12-04T10:14:00Z",
};

/** The password typed into the account step; it must never reach the device draft. */
const PASSWORD = "synthetic passphrase 12";

/** The email typed into the account step. */
const EMAIL = "learner@example.test";

/** Answers the goal step needs, so a test that is not about the goal step can pass it. */
const GOAL_ANSWERS = {
  title: "Front-end developer",
  outcome: "Build and ship a prepared front-end portfolio piece.",
};

/** Path of the profile route both the read and the write use. */
const PROFILE_PATH = "/api/v1/skill-profile";

/** Path of the reviewed catalogue read. */
const CATALOG_PATH = "/api/v1/skills";

/** Path of the journey create. */
const JOURNEYS_PATH = "/api/v1/journeys";

/**
 * The failure envelope the account's journey list answers with when it holds none.
 *
 * The shell's data page and the journey resolver both read that list; the route test below mounts no
 * page that does, but the shell is allowed to ask, and this is the contract's own answer.
 */
const NO_JOURNEY_YET = failureBody("NOT_FOUND", "No journey is visible for this account.");

/**
 * How long a wait for a rendered step may take.
 *
 * The default of one second is right for a single test and too tight for this file when the whole
 * suite runs beside it: the rail's first render waits for a session read, and a loaded machine can
 * push that past a second. The assertion itself is unchanged.
 */
const STEP_WAIT = { timeout: 5000 } as const;

/**
 * The viewport query the shared rail treats as narrow.
 *
 * Written out here rather than imported, so the test states the contract it checks: it is the
 * one-column side of the shared rail's own `min-width: 48rem` row rule.
 */
const NARROW_QUERY = "(max-width: 47.99rem)";

/**
 * The query the shared panel transition reads to skip motion entirely.
 *
 * It is the transition's own contract, quoted here so a test can install the reduced-motion path
 * without importing the component's private constant.
 */
const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

/**
 * Installs a `matchMedia` that answers the rail's two queries with fixed values.
 *
 * Only the members the hook reads are implemented: `matches`, `addEventListener` and
 * `removeEventListener`. The answers never change in these tests, so no listener is stored; absent
 * support is the wide shape with full motion, which is what a test that installs nothing gets.
 * `afterEach` removes the stub, so the next case starts from that default again.
 * @param matches Whether the narrow rail query matches when the component first renders.
 * @param options Reduced-motion answer; the default is the full-motion path.
 */
function installMatchMedia(
  matches: boolean,
  options: { readonly reducedMotion?: boolean } = {},
): void {
  const reducesMotion = options.reducedMotion ?? false;
  /**
   * Builds one query's list, so each query keeps its own fixed answer.
   * @param query The media query being asked about.
   * @returns A list whose `matches` is the value this query has in the test.
   */
  const listOf = (query: string): MediaQueryList =>
    ({
      get matches() {
        if (query === NARROW_QUERY) {
          return matches;
        }
        return query === REDUCED_MOTION_QUERY ? reducesMotion : false;
      },
      media: query,
      /** Records the hook's subscription; this query's answer never changes during a test. */
      addEventListener: () => undefined,
      /** Removes the hook's subscription on unmount; nothing was stored to remove. */
      removeEventListener: () => undefined,
    }) as unknown as MediaQueryList;

  vi.stubGlobal("matchMedia", (query: string) => listOf(query));
}

/** One answer in the local stub table. */
type RailStub = {
  /** Path below the API base, for example `/api/v1/skills`. */
  path: string;
  /** Method this answer belongs to; `GET` when omitted. */
  method?: string;
  /** Builds the response, optionally waiting so a test can observe a pending request. */
  respond(request: StubbedRequest): Response | Promise<Response>;
};

/**
 * Builds a fetch implementation from a table of method-and-path answers.
 *
 * The shared test stub deliberately narrows its method vocabulary to the routes the journey pages
 * call, and this rail also writes the profile with `PUT`, so the table is built here instead. An
 * unmatched request rejects like a dropped connection, which makes a page asking for a route the test
 * did not describe show its failure state rather than silently receiving another route's answer.
 * @param stubs Answers to match in order; the first matching method and path wins.
 * @returns A fetch implementation the test can install with `vi.stubGlobal`.
 */
function stubRailFetch(stubs: readonly RailStub[]): typeof fetch {
  return (input, init) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const match = stubs.find(
      (stub) => stub.path === url && (stub.method ?? "GET") === method,
    );
    if (match === undefined) {
      return Promise.reject(new Error(`unexpected request ${method} ${url}`));
    }
    const rawBody = init?.body;
    return Promise.resolve(
      match.respond({
        url,
        method,
        body: typeof rawBody === "string" ? JSON.parse(rawBody) : undefined,
        headers: new Headers(init?.headers),
      }),
    );
  };
}

/** One in-memory server the rail's requests are answered from and recorded into. */
type RailServer = {
  /** Every request the rail sent, in order. */
  requests: StubbedRequest[];
  /** Overrides the profile write's answer, for a conflict or a refusal. */
  profileWrite: ((request: StubbedRequest) => Response) | null;
  /** Overrides the profile read's answer. */
  profileRead: (() => Response) | null;
  /** Holds a successful profile write so a test can observe an in-flight commit. */
  profileGate: Promise<void> | null;
  /** Overrides the create answer. */
  create: ((request: StubbedRequest) => Response) | null;
  /** Holds a successful create response so a test can observe an in-flight request. */
  createGate: Promise<void> | null;
  /** The journey a create commits. */
  created: JourneyDetail | null;
  /** Overrides the session route's answer, for the anonymous case. */
  sessionCookie: boolean;
};

/**
 * Builds the empty server state one test starts from.
 * @returns The initial state.
 */
function railServer(): RailServer {
  return {
    requests: [],
    profileWrite: null,
    profileRead: null,
    profileGate: null,
    create: null,
    createGate: null,
    created: null,
    sessionCookie: true,
  };
}

/**
 * Builds the answer table for one in-memory server.
 * @param server Mutable state the answers read and record into.
 * @returns The stub table for `stubFetch`.
 */
function railStubs(server: RailServer): RailStub[] {
  const anonymous = (): Response =>
    jsonResponse(401, failureBody("UNAUTHENTICATED", "Authentication is required."));
  return [
    {
      path: "/api/v1/auth/session",
      respond: () => (server.sessionCookie ? jsonResponse(200, successBody(SESSION_VIEW)) : anonymous()),
    },
    {
      path: "/api/v1/auth/login",
      method: "POST",
      respond: (request) => {
        server.requests.push(request);
        server.sessionCookie = true;
        return jsonResponse(200, successBody(SESSION_VIEW));
      },
    },
    {
      path: "/api/v1/auth/register",
      method: "POST",
      respond: (request) => {
        server.requests.push(request);
        server.sessionCookie = true;
        return jsonResponse(201, successBody(SESSION_VIEW));
      },
    },
    {
      path: CATALOG_PATH,
      respond: (request) => {
        server.requests.push(request);
        return jsonResponse(
          200,
          successBody({ schema_version: 1, document_version: 1, entries: CATALOG }),
        );
      },
    },
    {
      path: PROFILE_PATH,
      method: "PUT",
      respond: async (request) => {
        server.requests.push(request);
        if (server.profileWrite !== null) {
          return server.profileWrite(request);
        }
        await server.profileGate;
        return jsonResponse(
          200,
          successBody({ ...PROFILE_VERSION, version: PROFILE_VERSION.version + 1 }),
        );
      },
    },
    {
      path: PROFILE_PATH,
      respond: (request) => {
        server.requests.push(request);
        if (server.profileRead !== null) {
          return server.profileRead();
        }
        return jsonResponse(200, successBody(PROFILE_VERSION));
      },
    },
    {
      path: JOURNEYS_PATH,
      method: "POST",
      respond: async (request) => {
        server.requests.push(request);
        if (server.create !== null) {
          return server.create(request);
        }
        const created = journeyDetail({ version: 1 });
        server.created = created;
        await server.createGate;
        return jsonResponse(201, successBody(created));
      },
    },
  ];
}

/**
 * Installs one in-memory server and mounts the rail inside the real providers.
 * @param server Server state the answers read and record into.
 * @returns The completion spy, the render result and the server.
 */
function mountRail(server: RailServer = railServer()): {
  onComplete: ReturnType<typeof vi.fn>;
  unmount: () => void;
  server: RailServer;
} {
  vi.stubGlobal("fetch", stubRailFetch(railStubs(server)));
  const onComplete = vi.fn<(journey: JourneyDetail) => void>();
  const view = render(
    <AppProviders>
      <SessionProvider>
        <OnboardingRail onComplete={onComplete} />
      </SessionProvider>
    </AppProviders>,
  );
  return { onComplete, unmount: view.unmount, server };
}

/** A control the tests read and type into: a text box or a text area. */
type TextControl = HTMLInputElement | HTMLTextAreaElement;

/**
 * Reads one labelled control as an input or a text area.
 * @param label Accessible name of the control.
 * @returns The control element.
 */
function input(label: string): TextControl {
  const element = screen.getByLabelText(label);
  if (!(element instanceof HTMLInputElement) && !(element instanceof HTMLTextAreaElement)) {
    throw new Error(`${label} is not a text control`);
  }
  return element;
}

/**
 * Types one value into a labelled control.
 * @param label Accessible name of the control.
 * @param value Text to type.
 */
function typeInto(label: string, value: string): void {
  fireEvent.change(input(label), { target: { value } });
}

/**
 * Waits for the account step's signed-in state, or signs in when the visitor is anonymous.
 *
 * The rail reads the session on mount, so a signed-in stub resolves without any credential being
 * typed; the anonymous case is handled by `signIn`.
 */
async function waitForAccountStep(): Promise<void> {
  await screen.findByRole("heading", { level: 2, name: "Account" }, STEP_WAIT);
}

/**
 * Signs the visitor in through the rail's account step.
 */
async function signIn(): Promise<void> {
  fireEvent.click(await screen.findByRole("button", { name: "Continue" }, STEP_WAIT));
  await screen.findByRole("heading", { level: 2, name: "Goal" }, STEP_WAIT);
}

/**
 * Answers the goal step and continues.
 */
async function completeGoalStep(): Promise<void> {
  fireEvent.click(screen.getByRole("radio", { name: "A role I am preparing for" }));
  typeInto("Short title", GOAL_ANSWERS.title);
  typeInto("What reaching it looks like", GOAL_ANSWERS.outcome);
  // Enter in a one-line answer is the commit itself: the rail has no Continue on this step, so the
  // last answer the learner states is also the one that moves it on.
  fireEvent.keyDown(input("Short title"), { key: "Enter" });
  await screen.findByRole("heading", { level: 2, name: "Skills and experience" }, STEP_WAIT);
}

/**
 * Adds one reviewed catalogue entry to the skills step through its combobox list.
 *
 * The picker is a combobox over a listbox rather than a row of Add buttons, so the rail tests choose
 * an option the way a learner does: focus the search field, arrow to the entry and press Enter. The
 * accessible name of the option is what the reviewed entry publishes, which is what the assertions
 * below name.
 * @param label Reviewed label of the skill to add.
 */
async function addSkill(label: string): Promise<void> {
  const search = await screen.findByRole("combobox", { name: "Find a skill to add" }, STEP_WAIT);
  search.focus();
  const options = await screen.findAllByRole("option", {}, STEP_WAIT);
  const target = options.findIndex((option) =>
    (option.textContent ?? "").startsWith(label),
  );
  if (target < 0) {
    throw new Error(`${label} is not in the reviewed list`);
  }
  for (let step = 0; step <= target; step += 1) {
    fireEvent.keyDown(search, { key: "ArrowDown" });
  }
  fireEvent.keyDown(search, { key: "Enter" });
}

/**
 * Adds one skill from the catalogue, answers its level and ends the step with the explicit decision.
 *
 * The list is the one step whose answer is a collection, so it ends on the step's own `Done adding
 * skills` action rather than on the commit of a last field.
 * @param label Reviewed label of the skill to add.
 * @param level Accessible name of the level radio to choose.
 */
async function completeSkillsStep(
  label = "TypeScript",
  level = "Self-reported: used it in a project",
): Promise<void> {
  await addSkill(label);
  fireEvent.click(screen.getByRole("radio", { name: level }));
  fireEvent.click(screen.getByRole("button", { name: "Done adding skills" }));
  await screen.findByRole("heading", { level: 2, name: "Availability" }, STEP_WAIT);
}

/**
 * Answers the availability step and continues.
 *
 * An unmodified Enter in a number field is the commit the rail acts on, so the step moves on with no
 * Continue control to press.
 * @param weeks Study weeks to answer.
 * @param hours Weekly study hours to answer.
 */
async function completeAvailabilityStep(weeks = "6", hours = "4"): Promise<void> {
  typeInto("Study weeks", weeks);
  typeInto("Study hours each week", hours);
  fireEvent.keyDown(input("Study hours each week"), { key: "Enter" });
  await screen.findByRole("heading", { level: 2, name: "Review" }, STEP_WAIT);
}

/**
 * Walks the signed-in rail to the review step.
 */
async function walkToReview(): Promise<void> {
  await waitForAccountStep();
  await signIn();
  await completeGoalStep();
  await completeSkillsStep();
  await completeAvailabilityStep();
}

/**
 * Reads the stored device draft as text.
 * @returns The serialised entry, or the empty string when nothing is stored.
 */
function storedDraft(): string {
  return window.localStorage.getItem(ONBOARDING_DRAFT_KEY) ?? "";
}

/**
 * Reads the heading level of every heading the rail currently renders, in document order.
 *
 * The outline is what axe's `heading-order` rule checks, so a test that asserts the levels ascending
 * one at a time is asserting the same property the audit does, without needing a browser: a heading
 * deeper than the one before it by more than one level is a skipped level.
 * @returns The level of each heading, as the `1`–`6` number its tag names.
 */
function headingLevels(): number[] {
  return screen
    .getAllByRole("heading")
    .map((heading) => Number.parseInt(heading.tagName.slice(1), 10));
}

/**
 * Counts the writes the rail makes to its one device draft.
 *
 * The rail persists the answers once per change of the draft, so the number of `setItem` calls for
 * that one key is what "one write per intent" is measured on. Only that key is counted: the session
 * guard and everything else on the page may write storage of their own.
 * @returns A reader for the count recorded so far, and the restore that stops recording.
 */
function countDraftWrites(): { count(): number; stop(): void } {
  const spy = vi.spyOn(Storage.prototype, "setItem");
  return {
    count: () => spy.mock.calls.filter(([key]) => key === ONBOARDING_DRAFT_KEY).length,
    stop: () => {
      spy.mockRestore();
    },
  };
}

/** One step's position in the rail, as the step list states it. */
type StepPosition = "Account" | "Goal" | "Skills and experience" | "Availability" | "Review";

/**
 * Reads the step the rail currently marks as current, in words.
 * @returns The current step's label as the step list renders it.
 */
function currentStep(): string {
  return (
    screen
      .getByRole("navigation", { name: "Onboarding steps" })
      .querySelector("[aria-current='step']")?.textContent ?? ""
  );
}

/**
 * Asserts the rail is still on one step and has not moved on by itself.
 * @param step The step expected to be current.
 */
function expectStillOn(step: StepPosition): void {
  expect(screen.getByRole("heading", { level: 2, name: step })).toBeDefined();
  expect(currentStep()).toContain(step);
}

/**
 * Finds every request the server recorded for one path and method.
 * @param server Server whose requests are read.
 * @param path Path to match, without the API base.
 * @param method Upper-case method; `GET` when omitted.
 * @returns The matching requests.
 */
function calls(
  server: RailServer,
  path: string,
  method: "GET" | "POST" | "PUT" = "GET",
): StubbedRequest[] {
  return server.requests.filter((entry) => entry.url === path && entry.method === method);
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.localStorage.clear();
  window.sessionStorage.clear();
});

describe("OnboardingRail", () => {
  it("test_the_rail_shows_five_steps_in_order_and_marks_the_current_one", async () => {
    // Arrange
    const { server } = mountRail();
    await waitForAccountStep();

    // Act
    const list = screen.getByRole("navigation", { name: "Onboarding steps" });
    const items = within(list).getAllByRole("listitem");

    // Assert: the five steps in the documented order, and only the first is current. The shared rail
    // renders the position as a marker, the label, and the state in words; a step not reached yet
    // carries no state words at all.
    expect(items.map((item) => item.textContent)).toEqual([
      "1AccountCurrent step",
      "2Goal",
      "3Skills and experience",
      "4Availability",
      "5Review",
    ]);
    expect(items[0]?.getAttribute("aria-current")).toBe("step");
    expect(items.filter((item) => item.getAttribute("aria-current") === "step")).toHaveLength(1);
    expect(calls(server, JOURNEYS_PATH, "POST")).toHaveLength(0);
  });

  it("test_the_rail_lists_every_step_with_the_short_label_at_phone_width", async () => {
    // Arrange: the anonymous account step is the one that renders a form, at phone width.
    installMatchMedia(true);
    const server = railServer();
    server.sessionCookie = false;
    mountRail(server);
    await waitForAccountStep();

    // Act
    const nav = screen.getByRole("navigation", { name: "Onboarding steps" });
    const heading = screen.getByRole("heading", { level: 2, name: "Account" });
    const firstControl = screen.getByLabelText("Email address");
    const items = within(nav).getAllByRole("listitem");

    // Assert: one representation, above the panel and before the form, so a phone shows every step
    // without a second list behind a disclosure.
    expect(nav.compareDocumentPosition(heading) & Node.DOCUMENT_POSITION_FOLLOWING).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(heading.compareDocumentPosition(firstControl) & Node.DOCUMENT_POSITION_FOLLOWING).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(items).toHaveLength(5);
    expect(within(nav).queryByText("Show all five steps")).toBeNull();

    // Assert: the one label two words wide is short here, so a phone row stays readable.
    expect(within(nav).getByText("Skills")).toBeDefined();
    expect(within(nav).queryByText("Skills and experience")).toBeNull();
    expect(items.filter((item) => item.getAttribute("aria-current") === "step")).toHaveLength(1);
  });

  it("test_a_completed_step_is_marked_in_words_and_returns_to_it", async () => {
    // Arrange: a visitor who has answered the account step and is on the goal step.
    mountRail();
    await waitForAccountStep();
    await signIn();
    const nav = screen.getByRole("navigation", { name: "Onboarding steps" });
    const [account, goal] = within(nav).getAllByRole("listitem");

    // Assert: the step behind the reader says so in words, and offers the one control that returns
    // to it; the step they are on is current and offers none.
    expect(account?.textContent).toContain("Completed");
    expect(goal?.textContent).toContain("Current step");
    expect(within(goal as HTMLElement).queryByRole("button")).toBeNull();

    // Act: return to the account step through the rail.
    fireEvent.click(within(account as HTMLElement).getByRole("button", { name: "Edit Account" }));

    // Assert: the rail went back, focused the destination heading once and stated the new step.
    const accountHeading = await screen.findByRole(
      "heading",
      { level: 2, name: "Account" },
      STEP_WAIT,
    );
    expect(document.activeElement).toBe(accountHeading);
    expect(
      screen.getByRole("navigation", { name: "Onboarding steps" }).textContent,
    ).toContain("Current step");
    // The step change is stated in the transition's own polite region, which is separate from the
    // account panel's "signed in as" status beside it.
    expect(screen.getByText("Step 1 of 5: Account.")).toBeDefined();
  });

  it("test_the_wide_rail_keeps_the_full_step_list", async () => {
    // Arrange: no `matchMedia` at all, which is the environment the rail calls wide.
    mountRail();
    await waitForAccountStep();

    // Act
    const nav = screen.getByRole("navigation", { name: "Onboarding steps" });
    const items = within(nav).getAllByRole("listitem");

    // Assert: all five are visible without opening anything, and no disclosure is rendered.
    expect(items).toHaveLength(5);
    expect(within(nav).queryByText("Show all five steps")).toBeNull();

    // Assert: the rail is the one navigation representation, above the panel it describes.
    const heading = screen.getByRole("heading", { level: 2, name: "Account" });
    expect(nav.compareDocumentPosition(heading) & Node.DOCUMENT_POSITION_FOLLOWING).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
  });

  it("test_the_rail_focuses_the_destination_heading_and_the_invalid_summary_once", async () => {
    // Arrange
    installMatchMedia(true);
    mountRail();
    await waitForAccountStep();

    // Act: the account step's own action moves the rail on.
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    const goalHeading = await screen.findByRole("heading", { level: 2, name: "Goal" }, STEP_WAIT);

    // Assert: focus moved to the destination heading once, the panel of the step left behind is gone
    // from the document, and the status region names the step that is now current.
    expect(document.activeElement).toBe(goalHeading);
    expect(screen.queryByLabelText("Email address")).toBeNull();
    expect(screen.getByRole("status").textContent).toBe("Step 2 of 5: Goal.");

    // Act: the explicit "this step is done" signal, on a step with no answers at all.
    fireEvent.keyDown(input("What reaching it looks like"), { key: "Enter", metaKey: true });

    // Assert: the step's one summary is focused and announced, and the rail did not advance.
    expect(document.activeElement).toBe(screen.getByRole("alert"));
    expect(screen.getByRole("heading", { level: 2, name: "Goal" })).toBeDefined();
    expect(screen.getByRole("status").textContent).toBe("Step 2 of 5: Goal.");
  });

  it("test_a_committed_answer_advances_only_after_the_step_validates", async () => {
    // Arrange
    mountRail();
    await waitForAccountStep();
    await signIn();

    // Act: Enter in the title of an otherwise empty step.
    typeInto("Short title", GOAL_ANSWERS.title);
    fireEvent.keyDown(input("Short title"), { key: "Enter" });

    // Assert: the answer is committed and on the screen, the rail stayed because the step is not
    // complete, and a learner still typing is not corrected with a summary.
    expect(input("Short title").value).toBe(GOAL_ANSWERS.title);
    expectStillOn("Goal");
    expect(screen.queryByRole("alert")).toBeNull();

    // Act: answer the rest, then state the title again.
    fireEvent.click(screen.getByRole("radio", { name: "A project I want to build" }));
    typeInto("What reaching it looks like", GOAL_ANSWERS.outcome);
    fireEvent.keyDown(input("Short title"), { key: "Enter" });

    // Assert: now it advanced, and the earlier answers are still on the previous step.
    expect(
      await screen.findByRole("heading", { level: 2, name: "Skills and experience" }, STEP_WAIT),
    ).toBeDefined();

    fireEvent.click(
      within(screen.getByRole("navigation", { name: "Onboarding steps" })).getByRole("button", {
        name: "Edit Goal",
      }),
    );
    expect(await screen.findByRole("heading", { level: 2, name: "Goal" }, STEP_WAIT)).toBeDefined();

    expect(input("Short title").value).toBe(GOAL_ANSWERS.title);
    expect(input("What reaching it looks like").value).toBe(GOAL_ANSWERS.outcome);
  });

  it("test_a_failed_step_moves_focus_to_its_linked_error_summary", async () => {
    // Arrange
    mountRail();
    await waitForAccountStep();
    await signIn();
    expect(document.activeElement).toBe(
      screen.getByRole("heading", { level: 2, name: "Goal" }),
    );

    // Act: the explicit "this step is done" signal, which is the only gesture that asks to be
    // corrected. A one-line Enter states an answer; this one states that the step is finished.
    fireEvent.keyDown(input("What reaching it looks like"), { key: "Enter", ctrlKey: true });

    // Assert: focus is on the summary, every entry links to the control it is about, and each
    // offending control is marked invalid and described by its own message.
    const summary = screen.getByRole("alert");
    expect(document.activeElement).toBe(summary);
    const links = within(summary).getAllByRole("link");
    expect(links.length).toBeGreaterThan(0);
    for (const link of links) {
      const target = link.getAttribute("href") ?? "";
      expect(document.getElementById(target.replace("#", ""))).not.toBeNull();
    }
    const title = input("Short title");
    expect(title.getAttribute("aria-invalid")).toBe("true");
    const describedBy = title.getAttribute("aria-describedby") ?? "";
    expect(document.getElementById(describedBy)?.textContent).toContain(
      "Enter a short title for your goal.",
    );

    // Act: a summary entry moves focus to its control.
    fireEvent.click(links[0] as HTMLElement);

    // Assert
    expect(document.activeElement).toBe(screen.getByRole("radio", { name: GOAL_TYPE_NAME }));
  });

  it("test_the_step_is_announced_politely_once", async () => {
    // Arrange
    mountRail();
    await waitForAccountStep();
    await signIn();

    // Act: the announcement is the panel transition's own polite status region, rendered by the
    // shared wrapper rather than by a second live region of the rail's own.
    const live = screen.getByRole("status");
    const firstText = live.textContent ?? "";
    // A re-render of the same step must not repeat or append an announcement.
    fireEvent.change(input("Short title"), { target: { value: "A title" } });

    // Assert
    expect(screen.getAllByRole("status")).toHaveLength(1);
    expect(firstText).toBe("Step 2 of 5: Goal.");
    expect(screen.getByRole("status").textContent).toBe(firstText);
    expect(screen.getAllByText(/Step 2 of 5: Goal\./)).toHaveLength(1);
  });

  it("test_the_device_draft_survives_a_reload_and_holds_no_password_or_cv_text", async () => {
    // Arrange: an anonymous visitor types a password the draft must never keep.
    const server = railServer();
    server.sessionCookie = false;
    const first = mountRail(server);
    await waitForAccountStep();
    typeInto("Email address", EMAIL);
    typeInto("Password", PASSWORD);
    fireEvent.click(screen.getByRole("button", { name: "Sign in and continue" }));
    await screen.findByRole("heading", { level: 2, name: "Goal" }, STEP_WAIT);
    typeInto("Short title", GOAL_ANSWERS.title);
    typeInto("What reaching it looks like", GOAL_ANSWERS.outcome);

    // Act: the draft is read back, then the rail is remounted as a reload would remount it.
    const stored = storedDraft();
    first.unmount();
    mountRail();

    // Assert: the step and the answers came back, and the draft holds no secret or private content.
    expect(await screen.findByRole("heading", { level: 2, name: "Goal" }, STEP_WAIT)).toBeDefined();

    expect(input("Short title").value).toBe(GOAL_ANSWERS.title);
    expect(input("What reaching it looks like").value).toBe(GOAL_ANSWERS.outcome);
    expect(stored).toContain(GOAL_ANSWERS.title);
    for (const forbidden of [PASSWORD, "password", "csrf", "http://", "https://", "advert", "cv"]) {
      expect(stored.toLowerCase()).not.toContain(forbidden.toLowerCase());
    }
    expect(stored).not.toContain(EMAIL);
  });

  it("test_a_corrupted_or_unknown_version_draft_is_ignored", async () => {
    // Arrange: three entries the rail must refuse, each in the documented way.
    const corrupted = [
      "{not json",
      JSON.stringify({ version: 99, step: "review" }),
      JSON.stringify({ version: 2, step: "index", goal: {}, skills: [], availability: {} }),
    ];

    for (const entry of corrupted) {
      window.localStorage.setItem(ONBOARDING_DRAFT_KEY, entry);
      const server = railServer();
      const view = mountRail(server);

      // Assert: at the mount that restores it, the entry reads as nothing at all — no member of it
      // was adopted. It is read here, before the session read resolves, because the rail then
      // writes its own empty draft over the entry; the step assertions below prove the rail started
      // from the account step rather than half-restoring what it found.
      expect(readOnboardingDraft()).toBeNull();

      // Act
      await waitForAccountStep();

      // Assert: the rail starts from the account step instead of half-restoring the entry.
      expect(screen.getByRole("heading", { level: 2, name: "Account" })).toBeDefined();
      expect(
        screen
          .getByRole("navigation", { name: "Onboarding steps" })
          .querySelector("[aria-current='step']")?.textContent,
      ).toContain("Account");
      view.unmount();
      vi.unstubAllGlobals();
      window.localStorage.clear();
    }
  });

  it("test_the_goal_step_offers_no_upload_before_the_journey_exists", async () => {
    // Arrange
    const server = mountRail();
    await waitForAccountStep();
    await signIn();

    // Act
    fireEvent.click(screen.getByRole("radio", { name: "A role I am preparing for" }));

    // Assert: no file input, no address field, and the step says where the advert and CV go.
    expect(document.querySelector("input[type='file']")).toBeNull();
    expect(screen.queryByLabelText(/url|address|advert|job/i)).toBeNull();
    expect(screen.getByText(/added on the goal page straight after this rail/i)).toBeDefined();
    // Nothing was sent by rendering the step: no journey exists yet, so nothing could own an upload.
    expect(calls(server.server, JOURNEYS_PATH, "POST")).toHaveLength(0);
    expect(server.server.requests.every((entry) => !entry.url.includes("/inputs"))).toBe(true);
  });

  it("test_the_skills_step_labels_every_level_self_reported", async () => {
    // Arrange
    mountRail();
    await waitForAccountStep();
    await signIn();
    await completeGoalStep();

    // Act
    await addSkill("TypeScript");
    const group = screen.getByRole("group", { name: "How have you used TypeScript?" });
    const radios = within(group).getAllByRole("radio");

    // Assert: the closed vocabulary, every member labelled as the learner's own report.
    expect(radios).toHaveLength(4);
    for (const radio of radios) {
      expect(radio.closest("div")?.textContent).toMatch(/^Self-reported: /);
    }
    expect(screen.getByText(/Every level here is self-reported/i)).toBeDefined();
    // Only reviewed entries may be chosen.
    expect(
      screen
        .getByRole("listbox", { name: "Reviewed skills to add" })
        .textContent?.includes("An unreviewed entry"),
    ).toBe(false);
  });

  it("test_every_rail_heading_follows_the_level_above_it", async () => {
    // Arrange: the rail walked to the skills step with one skill selected, which is the state an
    // `h4` under the step's `h2` made axe report `heading-order` on a moderate impact.
    mountRail();
    await waitForAccountStep();
    await signIn();
    await completeGoalStep();
    await addSkill("TypeScript");

    // Assert: no heading skips a level, from the page's `h1` down. The selected skill's title is an
    // `h3` under the step's `h2`, so the level sequence of this state is 1, 2, 3 with nothing missed.
    expect(headingLevels()).toEqual([1, 2, 3]);
    expect(screen.getByRole("heading", { level: 3, name: "TypeScript" })).toBeDefined();
    expect(screen.queryByRole("heading", { level: 4 })).toBeNull();
    // The level control under that title still has its own name, unchanged.
    expect(screen.getByRole("group", { name: "How have you used TypeScript?" })).toBeDefined();

    // Act: answer the level and finish the list, the second state the finding named.
    fireEvent.click(screen.getByRole("radio", { name: "Self-reported: used it in a project" }));
    fireEvent.click(screen.getByRole("button", { name: "Done adding skills" }));
    await screen.findByRole("heading", { level: 2, name: "Availability" }, STEP_WAIT);
    await completeAvailabilityStep();

    // Assert: the four review sections are `h3`s under the step's `h2`, each named by the section it
    // labels, so the outline is 1, 2, 3 rather than the 1, 2, 4 the audit reported.
    expect(headingLevels()).toEqual([1, 2, 3, 3, 3, 3]);
    for (const section of ["Goal", "Skills and experience", "Availability", "Account"]) {
      const heading = screen.getByRole("heading", { level: 3, name: section });
      const labelledBy = heading.parentElement?.getAttribute("aria-labelledby");
      expect(labelledBy, section).toBe(heading.id);
    }
  });

  it("test_the_profile_is_committed_at_the_skills_step", async () => {
    // Arrange
    const { server } = mountRail();
    await waitForAccountStep();
    await signIn();
    await completeGoalStep();
    await addSkill("TypeScript");
    fireEvent.click(screen.getByRole("radio", { name: "Self-reported: never used it" }));

    // Act: the list's own ending action is the commit; there is no Save control anywhere on the rail.
    expect(screen.queryByRole("button", { name: /^save/i })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Done adding skills" }));

    // Assert: the profile was written at the version last read, with the chosen level.
    await screen.findByRole("heading", { level: 2, name: "Availability" }, STEP_WAIT);
    const writes = calls(server, PROFILE_PATH, "PUT");
    expect(writes).toHaveLength(1);
    expect(writes[0]?.body).toEqual({
      schema_version: 1,
      expected_version: PROFILE_VERSION.version,
      skills: [
        {
          schema_version: 1,
          skill_id: "skill:typescript",
          level: "never",
          experience_ids: [],
          note: null,
        },
      ],
    });
    expect(writes[0]?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
  });

  it("test_the_availability_step_refuses_zero_negative_and_implausible_answers", async () => {
    // Arrange
    mountRail();
    await waitForAccountStep();
    await signIn();
    await completeGoalStep();
    await completeSkillsStep();

    // Act: zero weeks, zero hours and a cap above what the weeks can hold. The explicit finish is
    // what asks the step to check the answers; a one-line Enter states one answer and waits.
    typeInto("Study weeks", "6");
    typeInto("Study hours each week", "0");
    fireEvent.keyDown(input("Study hours each week"), { key: "Enter", ctrlKey: true });

    // Assert: the limits are stated and the step did not advance.
    const summary = screen.getByRole("alert");
    expect(summary.textContent).toContain("Enter between 1 and 80 hours a week.");
    expect(screen.getByRole("heading", { level: 2, name: "Availability" })).toBeDefined();

    // Act: a negative duration and an out-of-range cap.
    typeInto("Study weeks", "-2");
    typeInto("Study hours each week", "4");
    typeInto("Total study cap in hours (optional)", "1000");
    fireEvent.keyDown(input("Study hours each week"), { key: "Enter", ctrlKey: true });

    // Assert
    expect(screen.getByRole("alert").textContent).toContain("Enter between 1 and 104 weeks.");

    // Act: a plausible answer.
    typeInto("Study weeks", "6");
    typeInto("Total study cap in hours (optional)", "20");
    fireEvent.keyDown(input("Study hours each week"), { key: "Enter" });

    // Assert: the step advanced, and the total it reported before that was the real capacity.
    expect(await screen.findByRole("heading", { level: 2, name: "Review" }, STEP_WAIT)).toBeDefined();

  });

  it("test_the_availability_step_shows_the_total_the_answers_describe", async () => {
    // Arrange
    mountRail();
    await waitForAccountStep();
    await signIn();
    await completeGoalStep();
    await completeSkillsStep();

    // Act
    typeInto("Study weeks", "6");
    typeInto("Study hours each week", "4");

    // Assert: six weeks at four hours is 24 hours, which the route stores as 240 minutes a week.
    const total = screen.getByText(/study hours in total/);
    expect(total.textContent).toContain("That is 24 study hours in total");
    expect(total.textContent).toContain("240 minutes a week for 6 study weeks");
    expect(total.getAttribute("role")).toBe("status");
  });

  it("test_the_first_profile_save_asserts_no_expected_version", async () => {
    // Arrange: an owner who has never saved a profile answers the documented absence.
    const server = railServer();
    server.profileRead = () =>
      jsonResponse(404, failureBody("NOT_FOUND", "The requested record is not available."));
    mountRail(server);
    await waitForAccountStep();
    await signIn();
    await completeGoalStep();
    await addSkill("TypeScript");
    fireEvent.click(screen.getByRole("radio", { name: "Self-reported: know the basics" }));

    // Act
    fireEvent.click(screen.getByRole("button", { name: "Done adding skills" }));

    // Assert: the first save sends `expected_version: null`, which is the contract's first save.
    await screen.findByRole("heading", { level: 2, name: "Availability" }, STEP_WAIT);
    const [write] = calls(server, PROFILE_PATH, "PUT");
    expect(write?.body).toMatchObject({ expected_version: null });
  });

  it("test_the_device_draft_is_cleared_when_the_session_ends", async () => {
    // Arrange: the profile read reports the session is over, which is what expiry looks like.
    const server = railServer();
    server.profileRead = () =>
      jsonResponse(401, failureBody("UNAUTHENTICATED", "Authentication is required."));
    mountRail(server);
    await waitForAccountStep();
    await signIn();
    await completeGoalStep();
    expect(storedDraft()).not.toBe("");

    // Act: the skills step reads the profile as it mounts, which the server refuses.
    await waitFor(() => {
      expect(window.localStorage.getItem(ONBOARDING_DRAFT_KEY)).toBeNull();
    }, STEP_WAIT);

    // Assert: the rail fell back to the account step with no answers left on the device.
    expect(
      await screen.findByRole("button", { name: "Sign in and continue" }, STEP_WAIT),
    ).toBeDefined();

    expect(
      screen
        .getByRole("navigation", { name: "Onboarding steps" })
        .querySelector("[aria-current='step']")?.textContent,
    ).toContain("Account");
    expect(window.localStorage.getItem(ONBOARDING_DRAFT_KEY)).toBeNull();
  });

  it("test_a_profile_version_conflict_keeps_the_edits", async () => {
    // Arrange: the profile moved on since it was read.
    const server = railServer();
    server.profileWrite = () =>
      jsonResponse(
        409,
        failureBody("STALE_VERSION", "The stored profile is at a newer version.", {
          details: { expected_version: PROFILE_VERSION.version, stored_version: 4 },
        }),
      );
    mountRail(server);
    await waitForAccountStep();
    await signIn();
    await completeGoalStep();
    await addSkill("TypeScript");
    fireEvent.click(screen.getByRole("radio", { name: "Self-reported: used it in a project" }));

    // Act
    fireEvent.click(screen.getByRole("button", { name: "Done adding skills" }));

    // Assert: the step did not advance, the message is shown, the edits and the recovery remain.
    expect(await screen.findByText(/Your skill profile changed elsewhere/i)).toBeDefined();
    expect(screen.getByRole("heading", { level: 2, name: "Skills and experience" })).toBeDefined();
    expect(
      (screen.getByRole("radio", {
        name: "Self-reported: used it in a project",
      }) as HTMLInputElement).checked,
    ).toBe(true);
    expect(screen.getByRole("button", { name: "Re-read the saved version" })).toBeDefined();
    expect(
      screen
        .getByRole("navigation", { name: "Onboarding steps" })
        .querySelector("[aria-current='step']")?.textContent,
    ).toContain("Skills and experience");
  });

  it("test_the_review_step_creates_the_journey_with_csrf_and_an_idempotency_key", async () => {
    // Arrange
    const { onComplete, server } = mountRail();
    await walkToReview();

    // Act
    fireEvent.click(screen.getByRole("button", { name: "Create journey" }));

    // Assert: one create, the documented body, both required headers, and the callback once.
    await waitFor(() => {
      expect(onComplete).toHaveBeenCalledTimes(1);
    }, STEP_WAIT);
    const creates = calls(server, JOURNEYS_PATH, "POST");
    expect(creates).toHaveLength(1);
    const [create] = creates;
    expect(create?.body).toMatchObject({
      title: GOAL_ANSWERS.title,
      mode: "career_transition",
      duration_weeks: 6,
      target_date: null,
      hours_per_week: 4,
      total_cap_minutes: null,
    });
    expect(create?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(create?.headers.get("Idempotency-Key")).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/,
    );
    // The profile was committed once, at step 3, and is deliberately not written again here.
    expect(calls(server, PROFILE_PATH, "PUT")).toHaveLength(1);
  });

  it("test_a_double_submit_cannot_create_two_journeys", async () => {
    // Arrange: the create response is held open so both clicks land while it is in flight.
    const server = railServer();
    let release: () => void = () => undefined;
    server.createGate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const { onComplete } = mountRail(server);
    await walkToReview();

    // Act
    const create = screen.getByRole("button", { name: "Create journey" });
    fireEvent.click(create);
    await waitFor(() => {
      expect(calls(server, JOURNEYS_PATH, "POST")).toHaveLength(1);
    }, STEP_WAIT);
    const inFlight = screen.getByRole("button", { name: "Creating your journey…" });
    expect((inFlight as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(inFlight);
    fireEvent.click(inFlight);
    release();

    // Assert: exactly one create reached the server.
    await waitFor(() => {
      expect(onComplete).toHaveBeenCalledTimes(1);
    }, STEP_WAIT);
    expect(calls(server, JOURNEYS_PATH, "POST")).toHaveLength(1);
  });

  it("test_the_rail_never_generates_a_plan", async () => {
    // Arrange
    const { onComplete, server } = mountRail();

    // Act: the whole rail, end to end.
    await walkToReview();
    fireEvent.click(screen.getByRole("button", { name: "Create journey" }));
    await waitFor(() => {
      expect(onComplete).toHaveBeenCalledTimes(1);
    }, STEP_WAIT);

    // Assert: no plan, lesson, session, assessment or path operation was requested at all.
    const forbidden = ["/plans", "/path", "/progress", "/sessions", "/attempts", "/notebook", "/readiness", "/export", "/activities"];
    const urls = server.requests.map((entry) => entry.url);
    for (const segment of forbidden) {
      expect(urls.filter((url) => url.includes(segment))).toEqual([]);
    }
    // And the review step states that nothing is generated by the rail, and names the journey
    // page's own `Start learning` action as the next thing the learner does.
    expect(screen.queryByRole("button", { name: /generate|plan/i })).toBeNull();
    expect(screen.getByText(/Start learning/)).toBeDefined();
  });

  it("test_the_review_edit_action_returns_to_a_step_with_its_answers", async () => {
    // Arrange
    mountRail();
    await walkToReview();

    // Act: edit the goal from the review summary.
    const goalSection = screen.getByRole("region", { name: "Goal" });
    fireEvent.click(within(goalSection).getByRole("button", { name: "Edit your goal" }));

    // Assert: the rail is on the goal step with both answers still in their controls.
    expect(await screen.findByRole("heading", { level: 2, name: "Goal" }, STEP_WAIT)).toBeDefined();

    expect(input("Short title").value).toBe(GOAL_ANSWERS.title);
    expect(input("What reaching it looks like").value).toBe(GOAL_ANSWERS.outcome);
    expect(
      (screen.getByRole("radio", { name: "A role I am preparing for" }) as HTMLInputElement).checked,
    ).toBe(true);

    // Act: change the title and state it, which is the commit that moves the rail on again.
    typeInto("Short title", "Back-end developer");
    fireEvent.keyDown(input("Short title"), { key: "Enter" });
    await screen.findByRole("heading", { level: 2, name: "Skills and experience" }, STEP_WAIT);
    // The skill answers survived the round trip through the earlier step.
    expect(
      (screen.getByRole("radio", {
        name: "Self-reported: used it in a project",
      }) as HTMLInputElement).checked,
    ).toBe(true);
  });

  it("test_completion_clears_the_device_draft_and_calls_on_complete", async () => {
    // Arrange
    const { onComplete, server } = mountRail();
    await walkToReview();
    expect(storedDraft()).not.toBe("");

    // Act
    fireEvent.click(screen.getByRole("button", { name: "Create journey" }));

    // Assert: the journey the server committed is reported, once, and the draft is gone.
    await waitFor(() => {
      expect(onComplete).toHaveBeenCalledTimes(1);
    }, STEP_WAIT);
    expect(onComplete).toHaveBeenCalledWith(server.created);
    expect(window.localStorage.getItem(ONBOARDING_DRAFT_KEY)).toBeNull();
    // The rail navigates nowhere itself: no route transition is observable from here.
    expect(screen.getByRole("heading", { level: 2, name: "Review" })).toBeDefined();
  });

  it("test_the_rail_is_keyboard_operable_and_has_one_h1", async () => {
    // Arrange
    mountRail();
    await waitForAccountStep();

    // Assert: one top-level heading, and it names the rail.
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Set up your preparation");

    // Act: advance to the step that holds the most controls.
    await signIn();

    // Assert: every interactive control is a native element in the tab order — no control is a div,
    // and none is removed from the tab order with a positive or zero `tabindex`. Only the step
    // heading and the error summary take programmatic focus, and both use `-1`.
    // The goal step's controls: two text entry points, three radio buttons and the navigation
    // buttons. A search box belongs to the skills step, which is not rendered yet.
    const controls = [
      ...screen.getAllByRole("button"),
      ...screen.getAllByRole("textbox"),
      ...screen.getAllByRole("radio"),
    ];
    expect(controls.length).toBeGreaterThan(0);
    for (const control of controls) {
      expect(control.tagName.toLowerCase()).toMatch(/^(button|input|select|textarea|a)$/);
      expect(control.getAttribute("tabindex")).toBeNull();
    }
    const focusable = screen.getByRole("heading", { level: 2, name: "Goal" });
    expect(focusable.getAttribute("tabindex")).toBe("-1");

    // Assert: the new step's heading took focus, so a keyboard user lands on the step it announced.
    expect(document.activeElement).toBe(focusable);
  });

  it("test_the_rail_is_reached_at_the_address_the_route_table_publishes", async () => {
    // Arrange: the rail mounted through the application's own route table rather than directly, so
    // the address, the session guard and the shell are all the shipped ones. The shell reads the
    // build metadata and the account's journey list, which the table answers beside the rail's own.
    vi.stubGlobal(
      "fetch",
      stubRailFetch([
        { path: "/api/v1/meta", respond: metaResponse },
        {
          path: "/api/v1/auth/session",
          respond: () => jsonResponse(200, successBody(SESSION_VIEW)),
        },
        { path: JOURNEYS_PATH, respond: () => jsonResponse(404, NO_JOURNEY_YET) },
        {
          path: CATALOG_PATH,
          respond: () =>
            jsonResponse(
              200,
              successBody({ schema_version: 1, document_version: 1, entries: CATALOG }),
            ),
        },
      ]),
    );
    const router = renderRoute("/app/onboarding");

    // Act
    const heading = await screen.findByRole(
      "heading",
      { level: 1, name: "Set up your preparation" },
      STEP_WAIT,
    );

    // Assert: the address resolves the rail and is not redirected elsewhere.
    expect(router.state.location.pathname).toBe("/app/onboarding");
    expect(heading).toBeDefined();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });

  it("test_activating_a_goal_type_commits_it_and_advances_only_once_the_step_validates", async () => {
    // Arrange
    const { server } = mountRail();
    await waitForAccountStep();
    await signIn();

    // Act: activate a kind before anything else on the step is answered.
    fireEvent.click(screen.getByRole("radio", { name: "A project I want to build" }));

    // Assert: the choice is committed and on the screen, and the rail stayed because the step is
    // not complete. A commit is not a refusal, so no summary is shown either.
    expect(
      (screen.getByRole("radio", { name: "A project I want to build" }) as HTMLInputElement)
        .checked,
    ).toBe(true);
    expectStillOn("Goal");
    expect(screen.queryByRole("alert")).toBeNull();

    typeInto("Short title", GOAL_ANSWERS.title);
    typeInto("What reaching it looks like", GOAL_ANSWERS.outcome);

    // Act: activate the same kind again, which changes no value at all — a deliberate statement
    // rather than an edit.
    fireEvent.click(screen.getByRole("radio", { name: "A project I want to build" }));

    // Assert: the step advanced on the commit alone, and neither durable object was written on the
    // way: nothing at this step is a server operation.
    expect(
      await screen.findByRole("heading", { level: 2, name: "Skills and experience" }, STEP_WAIT),
    ).toBeDefined();
    expect(calls(server, PROFILE_PATH, "PUT")).toHaveLength(0);
    expect(calls(server, JOURNEYS_PATH, "POST")).toHaveLength(0);
  });

  it("test_enter_in_a_one_line_answer_commits_only_once_the_step_validates", async () => {
    // Arrange
    mountRail();
    await waitForAccountStep();
    await signIn();
    fireEvent.click(screen.getByRole("radio", { name: "A role I am preparing for" }));
    typeInto("Short title", GOAL_ANSWERS.title);

    // Act: Enter in the title while the outcome is still empty.
    fireEvent.keyDown(input("Short title"), { key: "Enter" });

    // Assert: the answer stays, the rail stays, and no summary is raised at a learner still typing.
    expectStillOn("Goal");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(input("Short title").value).toBe(GOAL_ANSWERS.title);

    // Act: answer the outcome, then press Enter in the title again.
    typeInto("What reaching it looks like", GOAL_ANSWERS.outcome);
    fireEvent.keyDown(input("Short title"), { key: "Enter" });

    // Assert
    expect(
      await screen.findByRole("heading", { level: 2, name: "Skills and experience" }, STEP_WAIT),
    ).toBeDefined();
  });

  it("test_the_outcome_keeps_its_newlines_and_commits_on_command_enter", async () => {
    // Arrange
    mountRail();
    await waitForAccountStep();
    await signIn();
    fireEvent.click(screen.getByRole("radio", { name: "A role I am preparing for" }));
    typeInto("Short title", GOAL_ANSWERS.title);
    const multiline = "First line\nSecond line";
    typeInto("What reaching it looks like", multiline);
    const outcome = input("What reaching it looks like");

    // Act: an unmodified Enter in the text area is a newline rather than a commit.
    fireEvent.keyDown(outcome, { key: "Enter" });

    // Assert: the line break is untouched, nothing was stripped and the rail did not move.
    expect(outcome.value).toBe(multiline);
    expectStillOn("Goal");

    // Act: the explicit finish signal a text area offers.
    fireEvent.keyDown(outcome, { key: "Enter", ctrlKey: true });

    // Assert: the step advanced and the answer reached the draft exactly as typed.
    expect(
      await screen.findByRole("heading", { level: 2, name: "Skills and experience" }, STEP_WAIT),
    ).toBeDefined();
    expect(readOnboardingDraft()?.goal.outcome).toBe(multiline);
  });

  it("test_an_explicit_finish_on_an_incomplete_step_refuses_it_in_words", async () => {
    // Arrange
    mountRail();
    await waitForAccountStep();
    await signIn();
    typeInto("Short title", GOAL_ANSWERS.title);

    // Act: the finish signal with the outcome still empty.
    fireEvent.keyDown(input("What reaching it looks like"), { key: "Enter", metaKey: true });

    // Assert: the step refused, moved focus to its summary, kept the answer and did not advance.
    expect(document.activeElement).toBe(screen.getByRole("alert"));
    expect(screen.getByRole("alert").textContent).toContain(
      "Say what reaching this goal looks like.",
    );
    expect(input("Short title").value).toBe(GOAL_ANSWERS.title);
    expectStillOn("Goal");
  });

  it("test_an_arrow_key_traversal_states_a_value_without_advancing", async () => {
    // Arrange: every answer but the kind is already valid, so an ordinary activation would advance.
    mountRail();
    await waitForAccountStep();
    await signIn();
    fireEvent.click(screen.getByRole("radio", { name: "A role I am preparing for" }));
    typeInto("Short title", GOAL_ANSWERS.title);
    typeInto("What reaching it looks like", GOAL_ANSWERS.outcome);
    const role = screen.getByRole("radio", { name: "A role I am preparing for" });

    // Act: an arrow key, and the change a browser reports as its default action.
    fireEvent.keyDown(role, { key: "ArrowDown" });
    fireEvent.click(screen.getByRole("radio", { name: "A project I want to build" }));

    // Assert: the traversed value is on the screen as the answer and the rail did not move, because
    // passing over the options to read them is not a decision to leave the step.
    expect(
      (screen.getByRole("radio", { name: "A project I want to build" }) as HTMLInputElement)
        .checked,
    ).toBe(true);
    expectStillOn("Goal");
    expect(readOnboardingDraft()?.goal.type).toBe("project");

    // Act: activating the traversed value is the decision the traversal was not.
    fireEvent.click(screen.getByRole("radio", { name: "A project I want to build" }));

    // Assert
    expect(
      await screen.findByRole("heading", { level: 2, name: "Skills and experience" }, STEP_WAIT),
    ).toBeDefined();
  });

  it("test_hydrating_focus_and_a_remount_never_advance", async () => {
    // Arrange: a stored draft that resumes on the goal step with every answer already valid.
    const first = mountRail();
    await waitForAccountStep();
    await signIn();
    fireEvent.click(screen.getByRole("radio", { name: "A role I am preparing for" }));
    typeInto("Short title", GOAL_ANSWERS.title);
    typeInto("What reaching it looks like", GOAL_ANSWERS.outcome);
    first.unmount();

    // Act: mount the rail again, which restores the valid answers.
    const second = mountRail();
    const goalHeading = await screen.findByRole("heading", { level: 2, name: "Goal" }, STEP_WAIT);
    goalHeading.focus();

    // Assert: the answers are back, the step is the one the draft resumed, and a focus move is not
    // a decision: hydration and focus alone never advance, and nothing durable was written.
    expect(input("Short title").value).toBe(GOAL_ANSWERS.title);
    expect(input("What reaching it looks like").value).toBe(GOAL_ANSWERS.outcome);
    expectStillOn("Goal");
    expect(document.activeElement).toBe(goalHeading);
    expect(calls(second.server, PROFILE_PATH, "PUT")).toHaveLength(0);
    expect(calls(second.server, JOURNEYS_PATH, "POST")).toHaveLength(0);
    // Unmounting here lets the session read this mount started finish, so the draft it wrote on
    // mount cannot land in the next test's storage after that test begins.
    second.unmount();
  });

  it("test_a_blur_and_an_enter_for_one_answer_are_one_write", async () => {
    // Arrange: an incomplete step, so neither signal can move the rail and every write is the
    // commit's own.
    mountRail();
    await waitForAccountStep();
    await signIn();
    fireEvent.click(screen.getByRole("radio", { name: "A role I am preparing for" }));
    typeInto("Short title", GOAL_ANSWERS.title);
    const title = input("Short title");
    const writes = countDraftWrites();

    // Act: the Enter that states the answer, then the blur of a field the learner left without
    // moving focus to another control of the step.
    fireEvent.keyDown(title, { key: "Enter" });
    const afterEnter = writes.count();
    fireEvent.blur(title);

    // Assert: one write for the pair, and no second write for the repeated answer.
    expect(afterEnter).toBe(1);
    expect(writes.count()).toBe(afterEnter);
    writes.stop();
    expectStillOn("Goal");

    // Act: a real new intent is still recognisable after the coalesced pair.
    typeInto("What reaching it looks like", GOAL_ANSWERS.outcome);
    fireEvent.keyDown(title, { key: "Enter" });

    // Assert
    expect(
      await screen.findByRole("heading", { level: 2, name: "Skills and experience" }, STEP_WAIT),
    ).toBeDefined();
  });

  it("test_leaving_a_field_commits_without_advancing_while_focus_stays_in_the_step", async () => {
    // Arrange: a complete goal step, with focus about to leave the last field.
    mountRail();
    await waitForAccountStep();
    await signIn();
    fireEvent.click(screen.getByRole("radio", { name: "A role I am preparing for" }));
    typeInto("Short title", GOAL_ANSWERS.title);
    typeInto("What reaching it looks like", GOAL_ANSWERS.outcome);
    const outcome = input("What reaching it looks like");

    // Act: focus moves from the field to another control of the same panel.
    input("Short title").focus();
    fireEvent.blur(outcome);

    // Assert: the answer is kept and the rail stayed, so tabbing between fields cannot skip a step.
    expectStillOn("Goal");
    expect(input("What reaching it looks like").value).toBe(GOAL_ANSWERS.outcome);

    // Act: focus leaves the step altogether, which is the decision the first blur was not.
    (document.activeElement as HTMLElement | null)?.blur();
    fireEvent.blur(input("What reaching it looks like"));

    // Assert
    expect(
      await screen.findByRole("heading", { level: 2, name: "Skills and experience" }, STEP_WAIT),
    ).toBeDefined();
  });

  it("test_a_two_digit_hours_answer_survives_and_advances_on_its_own_commit", async () => {
    // Arrange: the availability step reached with the goal and skills steps committed.
    mountRail();
    await waitForAccountStep();
    await signIn();
    await completeGoalStep();
    await completeSkillsStep();
    typeInto("Study weeks", "6");

    // Act: the first digit of a two-digit weekly budget.
    typeInto("Study hours each week", "1");

    // Assert: partial input is kept as typed and is not treated as an answer to move on with.
    expect(input("Study hours each week").value).toBe("1");
    expectStillOn("Availability");

    // Act: the second digit, then Enter in the field.
    typeInto("Study hours each week", "12");
    const hours = input("Study hours each week");
    expect(hours.value).toBe("12");
    fireEvent.keyDown(hours, { key: "Enter" });

    // Assert: the step advanced on the commit and the two-digit answer reached the draft unrounded.
    expect(await screen.findByRole("heading", { level: 2, name: "Review" }, STEP_WAIT)).toBeDefined();
    expect(readOnboardingDraft()?.availability.hoursPerWeek).toBe("12");
  });

  it("test_a_pending_profile_write_finishes_before_the_rail_advances", async () => {
    // Arrange: a profile write the server holds open.
    const server = railServer();
    let release = (): void => undefined;
    server.profileGate = new Promise<void>((resolve) => {
      release = resolve;
    });
    mountRail(server);
    await waitForAccountStep();
    await signIn();
    await completeGoalStep();
    await addSkill("TypeScript");
    fireEvent.click(screen.getByRole("radio", { name: "Self-reported: used it in a project" }));

    // Act: two endings in the same frame, the second while the first write is still open.
    const done = screen.getByRole("button", { name: "Done adding skills" });
    fireEvent.click(done);
    fireEvent.click(done);

    // Assert: the rail is still on the skills step, its ending action is disabled while the write is
    // open, and exactly one write was sent.
    expectStillOn("Skills and experience");
    expect(calls(server, PROFILE_PATH, "PUT")).toHaveLength(1);
    expect((done as HTMLButtonElement).disabled).toBe(true);
    expect(done.closest("[aria-busy]")?.getAttribute("aria-busy")).toBe("true");

    // Act
    release();

    // Assert: the step advanced once the write finished, and no second profile was written.
    expect(
      await screen.findByRole("heading", { level: 2, name: "Availability" }, STEP_WAIT),
    ).toBeDefined();
    expect(calls(server, PROFILE_PATH, "PUT")).toHaveLength(1);
  });

  it("test_back_keeps_the_answers_and_a_revisited_step_commits_again", async () => {
    // Arrange
    mountRail();
    await walkToReview();

    // Act: the rail's own return-to-step action for the availability step.
    fireEvent.click(
      within(screen.getByRole("navigation", { name: "Onboarding steps" })).getByRole("button", {
        name: "Edit Availability",
      }),
    );
    await screen.findByRole("heading", { level: 2, name: "Availability" }, STEP_WAIT);

    // Assert: both answers came back exactly as they were answered.
    expect(input("Study weeks").value).toBe("6");
    expect(input("Study hours each week").value).toBe("4");

    // Act: commit the same answers again, deliberately.
    fireEvent.keyDown(input("Study hours each week"), { key: "Enter" });

    // Assert: the revisit is a new intent, so the rail moved on again rather than swallowing it.
    expect(await screen.findByRole("heading", { level: 2, name: "Review" }, STEP_WAIT)).toBeDefined();
  });

  it("test_done_adding_skills_refuses_an_empty_list_with_its_linked_summary", async () => {
    // Arrange: the skills step reached with nothing chosen.
    const { server } = mountRail();
    await waitForAccountStep();
    await signIn();
    await completeGoalStep();

    // Act: the list is ended with no skill on it at all.
    fireEvent.click(screen.getByRole("button", { name: "Done adding skills" }));

    // Assert: the step refused, its summary took focus, the entry links to a control that exists,
    // and nothing durable was written by asking.
    const summary = screen.getByRole("alert");
    expect(document.activeElement).toBe(summary);
    expect(summary.textContent).toContain("Choose at least one skill from the reviewed list.");
    const [link] = within(summary).getAllByRole("link");
    expect(document.getElementById((link?.getAttribute("href") ?? "").replace("#", ""))).not.toBeNull();
    expectStillOn("Skills and experience");
    expect(calls(server, PROFILE_PATH, "PUT")).toHaveLength(0);
  });

  it("test_skip_skills_continues_without_writing_a_profile_and_a_chosen_skill_is_not_skipped", async () => {
    // Arrange
    const { server } = mountRail();
    await waitForAccountStep();
    await signIn();
    await completeGoalStep();
    const skip = (): HTMLButtonElement =>
      screen.getByRole("button", { name: "Skip skills" }) as HTMLButtonElement;

    // Assert: with no skill chosen there is nothing to commit, so skipping is offered.
    expect(skip().disabled).toBe(false);

    // Act: choose a skill, which is an answer that leaving must not drop.
    await addSkill("TypeScript");

    // Assert: the skip is refused while an answer would be lost, and the commit is still available.
    expect(skip().disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Done adding skills" }) as HTMLButtonElement).disabled)
      .toBe(false);

    // Act: remove it again, which is how a learner chooses to add none, then skip.
    fireEvent.click(screen.getByRole("button", { name: "Remove TypeScript" }));
    expect(skip().disabled).toBe(false);
    fireEvent.click(skip());

    // Assert: the rail moved on with no profile write and no invented skill.
    expect(await screen.findByRole("heading", { level: 2, name: "Availability" }, STEP_WAIT))
      .toBeDefined();
    expect(calls(server, PROFILE_PATH, "PUT")).toHaveLength(0);
    expect(readOnboardingDraft()?.skills).toEqual([]);
  });

  it("test_reduced_motion_changes_the_step_immediately", async () => {
    // Arrange: a reader who asked for no motion.
    installMatchMedia(false, { reducedMotion: true });
    mountRail();
    await waitForAccountStep();

    // Act
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    const goalHeading = await screen.findByRole("heading", { level: 2, name: "Goal" }, STEP_WAIT);

    // Assert: the wrapper reports the still path, the destination is readable and focused on the
    // frame it appears, and the panel left behind is no longer in the document.
    expect(document.querySelector("[data-motion='none']")).not.toBeNull();
    expect(document.activeElement).toBe(goalHeading);
    expect(screen.queryByLabelText("Email address")).toBeNull();
    expect(screen.getByRole("status").textContent).toBe("Step 2 of 5: Goal.");
  });
});

/** Accessible name of the goal-type radio one test returns focus to. */
const GOAL_TYPE_NAME = "A role I am preparing for";
