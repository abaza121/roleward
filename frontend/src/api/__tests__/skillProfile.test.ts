/**
 * Contract tests for `api/skillProfile.ts`: the owner-scoped profile read, the profile save and the
 * reviewed catalogue read.
 *
 * Each test proves one behaviour of the seam rather than one function call: the published route and
 * method, the header set a read and a write carry, the body the save is documented to send, the
 * payload the seam returns after proving it member by member, the typed refusal a caller switches
 * on, and the honest `INTERNAL` a payload shorter than the contract reports. Every answer is built
 * from the house envelope builders and every identifier is synthetic, so no test reaches the
 * network or reads a credential.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { failureBody, jsonResponse, successBody } from "../../test/apiStubs";
import rawGenerated from "../generated.d.ts?raw";
import { ApiError } from "../client";
import {
  getSkillProfile,
  listSkills,
  saveSkillProfile,
  SKILL_PROFILE_ROUTES,
} from "../skillProfile";
import { installFetch, rejectionOf } from "./fixtures/fetchSeam";
import type { FetchSeam } from "./fixtures/fetchSeam";
import {
  CSRF_TOKEN,
  profileSkill,
  REVIEWED_SKILL_ID,
  skillCatalog,
  skillCatalogEntry,
  skillProfileVersion,
} from "./fixtures/goalLayer";

/** The seam installed for the current test. */
let seam: FetchSeam;

beforeEach(() => {
  seam = installFetch();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

/**
 * Narrows a rejection reason to the typed failure the seam reports.
 * @param reason Rejection reason captured from a failed request.
 * @returns The same value, typed as `ApiError`.
 */
function asApiError(reason: unknown): ApiError {
  if (!(reason instanceof ApiError)) {
    throw new Error(`expected an ApiError, received ${String(reason)}`);
  }
  return reason;
}

/**
 * Reports the header names one recorded request carried, lower-cased and sorted.
 * @param headers Headers of one recorded request.
 * @returns The header names, so a test can assert an absent header as well as a present one.
 */
function headerNames(headers: Headers): string[] {
  return [...headers.keys()].map((name) => name.toLowerCase()).sort();
}

describe("the profile read", () => {
  it("reads the owner-scoped profile from its one published route with no write header", async () => {
    // Arrange
    const profile = skillProfileVersion();
    seam = installFetch(jsonResponse(200, successBody(profile)));

    // Act
    const result = await getSkillProfile();

    // Assert
    expect(result).toEqual(profile);
    expect(seam.requests).toHaveLength(1);
    expect(seam.requestAt(0).url).toBe("/api/v1/skill-profile");
    expect(seam.requestAt(0).method).toBe("GET");
    expect(seam.requestAt(0).headers.get("Accept")).toBe("application/json");
  });

  it("sends no request header a read does not need", async () => {
    // Arrange
    seam = installFetch(jsonResponse(200, successBody(skillProfileVersion())));

    // Act
    await getSkillProfile();

    // Assert: a read carries the accept header the client defaults to and nothing else, so no
    // credential and no replay key can be presented by a call that stores nothing.
    expect(seam.requestAt(0).body).toBeUndefined();
    expect(seam.requestAt(0).headers.get("X-CSRF-Token")).toBeNull();
    expect(seam.requestAt(0).headers.get("Idempotency-Key")).toBeNull();
    expect(headerNames(seam.requestAt(0).headers)).toEqual(["accept"]);
  });

  it("reports a profile that published no version as the client's fixed unreadable failure", async () => {
    // Arrange: `version` is required by the frozen document, so its absence must not become NaN.
    const profile = skillProfileVersion();
    seam = installFetch(
      jsonResponse(
        200,
        successBody({
          schema_version: profile.schema_version,
          skills: profile.skills,
          corrections: profile.corrections,
          updated_at: profile.updated_at,
        }),
      ),
    );

    // Act
    const error = asApiError(await rejectionOf(getSkillProfile()));

    // Assert
    expect(error.code).toBe("INTERNAL");
    expect(error.status).toBe(200);
    expect(error.message).toBe("The server returned a response this client cannot read.");
    expect(error.details).toEqual({});
  });

  it("refuses a level outside the closed self-reported vocabulary instead of relabelling it", async () => {
    // Arrange: `expert` is not one of the four published members, and the seam publishes no other
    // label for a level, so the value is refused rather than widened here.
    seam = installFetch(
      jsonResponse(
        200,
        successBody({ ...skillProfileVersion(), skills: [{ ...profileSkill(), level: "expert" }] }),
      ),
    );

    // Act
    const error = asApiError(await rejectionOf(getSkillProfile()));

    // Assert
    expect(error.code).toBe("INTERNAL");
    expect(error.message).toBe("The server returned a response this client cannot read.");
  });

  it("keeps the server code and both versions of a stale profile answer", async () => {
    // Arrange
    seam = installFetch(
      jsonResponse(
        409,
        failureBody(
          "STALE_VERSION",
          "The record changed since it was read; reload the current version and retry.",
          { retryable: true, details: { expected_version: 2, actual_version: 3 } },
        ),
      ),
    );

    // Act
    const error = asApiError(await rejectionOf(getSkillProfile()));

    // Assert
    expect(error.status).toBe(409);
    expect(error.code).toBe("STALE_VERSION");
    expect(error.details).toEqual({ expected_version: 2, actual_version: 3 });
    expect(error.retryable).toBe(true);
  });

  it("reports a profile the owner has not saved yet as a typed not-found failure", async () => {
    // Arrange
    seam = installFetch(
      jsonResponse(404, failureBody("NOT_FOUND", "The requested record is not available.")),
    );

    // Act
    const error = asApiError(await rejectionOf(getSkillProfile()));

    // Assert
    expect(error.status).toBe(404);
    expect(error.code).toBe("NOT_FOUND");
  });
});

describe("the profile save", () => {
  it("puts the complete skill set with the expected version and the session token", async () => {
    // Arrange
    const saved = skillProfileVersion({ version: 3 });
    seam = installFetch(jsonResponse(200, successBody(saved)));

    // Act
    const result = await saveSkillProfile({
      skills: saved.skills,
      expectedVersion: 2,
      csrfToken: CSRF_TOKEN,
    });

    // Assert
    expect(result).toEqual(saved);
    expect(seam.requests).toHaveLength(1);
    expect(seam.requestAt(0).url).toBe("/api/v1/skill-profile");
    expect(seam.requestAt(0).method).toBe("PUT");
    expect(seam.requestAt(0).headers.get("Content-Type")).toBe("application/json");
    expect(seam.requestAt(0).headers.get("X-CSRF-Token")).toBe(CSRF_TOKEN);
    expect(seam.requestAt(0).body).toEqual({
      schema_version: 1,
      expected_version: 2,
      skills: saved.skills,
    });
  });

  it("sends a null expected version for the owner's first save", async () => {
    // Arrange: no stored version exists yet, so the body states the absence rather than a guess.
    seam = installFetch(jsonResponse(201, successBody(skillProfileVersion({ version: 1 }))));

    // Act
    await saveSkillProfile({ skills: [profileSkill()], expectedVersion: null, csrfToken: CSRF_TOKEN });

    // Assert
    expect(seam.requestAt(0).body).toMatchObject({ expected_version: null });
  });

  it("sends no replay key, because the route asserts the version it replaces", async () => {
    // Arrange
    seam = installFetch(jsonResponse(200, successBody(skillProfileVersion())));

    // Act
    await saveSkillProfile({
      skills: [profileSkill()],
      expectedVersion: 2,
      csrfToken: CSRF_TOKEN,
    });

    // Assert
    expect(seam.requestAt(0).headers.get("Idempotency-Key")).toBeNull();
  });

  it("surfaces a rejected skill as the server's own invalid-document code", async () => {
    // Arrange
    seam = installFetch(
      jsonResponse(
        422,
        failureBody("INVALID_DOCUMENT", "The request does not satisfy the API contract.", {
          details: { field: "skills.0.note" },
        }),
      ),
    );

    // Act
    const error = asApiError(
      await rejectionOf(
        saveSkillProfile({
          skills: [profileSkill({ note: "" })],
          expectedVersion: 2,
          csrfToken: CSRF_TOKEN,
        }),
      ),
    );

    // Assert
    expect(error.status).toBe(422);
    expect(error.code).toBe("INVALID_DOCUMENT");
    expect(error.details).toEqual({ field: "skills.0.note" });
  });

  it("reports a save whose answer is not the profile document as unreadable", async () => {
    // Arrange: the write committed, so a caller must not read this as a stored version.
    seam = installFetch(jsonResponse(200, successBody({ saved: true })));

    // Act
    const error = asApiError(
      await rejectionOf(
        saveSkillProfile({
          skills: [profileSkill()],
          expectedVersion: 2,
          csrfToken: CSRF_TOKEN,
        }),
      ),
    );

    // Assert
    expect(error.code).toBe("INTERNAL");
    expect(error.message).toBe("The server returned a response this client cannot read.");
  });
});

describe("the reviewed catalogue read", () => {
  it("reads the catalogue from its one published route", async () => {
    // Arrange
    const catalog = skillCatalog();
    seam = installFetch(jsonResponse(200, successBody(catalog)));

    // Act
    const result = await listSkills();

    // Assert
    expect(result).toEqual(catalog);
    expect(seam.requests).toHaveLength(1);
    expect(seam.requestAt(0).url).toBe("/api/v1/skills");
    expect(seam.requestAt(0).method).toBe("GET");
    expect(seam.requestAt(0).headers.get("X-CSRF-Token")).toBeNull();
  });

  it("keeps the review state of every entry rather than filtering the catalogue", async () => {
    // Arrange: only `accepted` content may be chosen as a target, so the state has to survive.
    const catalog = skillCatalog({
      entries: [
        skillCatalogEntry(),
        skillCatalogEntry({ id: REVIEWED_SKILL_ID, status: "pending_review" }),
      ],
    });
    seam = installFetch(jsonResponse(200, successBody(catalog)));

    // Act
    const result = await listSkills();

    // Assert
    expect(result.entries.map((entry) => entry.status)).toEqual(["accepted", "pending_review"]);
  });

  it("reports an entry whose identifier is missing as unreadable", async () => {
    // Arrange
    const short = skillCatalog({
      entries: [{ ...skillCatalogEntry(), id: "" }],
    });
    seam = installFetch(jsonResponse(200, successBody(short)));

    // Act
    const error = asApiError(await rejectionOf(listSkills()));

    // Assert
    expect(error.code).toBe("INTERNAL");
    expect(error.status).toBe(200);
  });
});

/**
 * Reads every path template the committed generated document publishes.
 *
 * The document is read as text rather than through its types, because the claim under test is about
 * the document as it was generated: a route removed from `openapi.json` and regenerated leaves the
 * `paths` block without it, and this reader then reports it absent. The member lines are the
 * generator's own shape — four spaces, a quoted template and an opening brace — so nothing here
 * restates a route by hand.
 * @returns The published path templates, in the order the document lists them.
 */
function publishedPaths(): readonly string[] {
  const templates: string[] = [];
  for (const line of rawGenerated.split("\n")) {
    const match = /^ {4}"(\/api\/[^"]+)": \{$/.exec(line);
    if (match !== null && match[1] !== undefined) {
      templates.push(match[1]);
    }
  }
  return templates;
}

describe("the routes this module publishes", () => {
  it("names exactly the method-and-path pairs the technical design publishes", () => {
    // Arrange: the rows `docs/roleward-technical-design.md` §5 and I5.10/I5.13 publish, verbatim.
    const published = [
      { method: "GET", path: "/api/v1/skill-profile" },
      { method: "PUT", path: "/api/v1/skill-profile" },
      { method: "GET", path: "/api/v1/skills" },
    ];

    // Act
    const declared = Object.values(SKILL_PROFILE_ROUTES).map((route) => ({
      method: route.method,
      path: route.path,
    }));

    // Assert: a typo in a path or a method is a failing assertion here, not a 404 at runtime.
    expect(declared).toEqual(published);
    expect(SKILL_PROFILE_ROUTES.catalog.path).toBe("/api/v1/skills");
  });

  it("addresses only paths the committed generated document publishes", () => {
    // Arrange: each constant is also declared `satisfies keyof paths`, which is the compile-time
    // half of this claim; this is the runtime half, so the document is read as it was generated.
    const generated = publishedPaths();

    // Act
    const declared = Object.values(SKILL_PROFILE_ROUTES).map((route) => route.path);

    // Assert: every path this module calls is one the committed document names.
    for (const path of declared) {
      expect(generated).toContain(path);
    }
  });
});
