import { fireEvent, render, screen } from "@testing-library/react";
import { RouterProvider, createMemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "../app/providers";
import { APP_ROUTES } from "../app/routes";

/** The meta document the route publishes, with the members the shell's badges read. */
const META_DOCUMENT = {
  schema_version: 1,
  build_id: "roleward/test",
  mode: "fixture",
  environment: "test",
  feature_flags: {
    schema_version: 1,
    dev_fixtures: false,
    live_provider: false,
    streaming_chat: false,
  },
};

const fetchMock = vi.fn<typeof fetch>();

/**
 * Builds a JSON response for the stubbed fetch.
 * @param status HTTP status the response carries.
 * @param body Value to serialise as the response body.
 * @returns A response the client can read without a network round trip.
 */
function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/**
 * Mounts the real route table on a memory history at one address.
 * @param path Address to render, for example `/contracts`.
 */
function renderAt(path: string): void {
  const router = createMemoryRouter(APP_ROUTES, { initialEntries: [path] });
  render(
    <AppProviders>
      <RouterProvider router={router} />
    </AppProviders>,
  );
}

beforeEach(() => {
  fetchMock.mockReset();
  // A fresh response per call: a body can be read once, and the shell may read meta twice.
  fetchMock.mockImplementation(() => Promise.resolve(jsonResponse(200, META_DOCUMENT)));
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Layout", () => {
  it("renders one banner, one named navigation, one main landmark and one top-level heading", () => {
    // Arrange
    renderAt("/");

    // Act
    const headings = screen.getAllByRole("heading", { level: 1 });
    const main = screen.getByRole("main");

    // Assert
    expect(screen.getByRole("banner")).toBeDefined();
    expect(screen.getByRole("navigation", { name: "Main" })).toBeDefined();
    expect(main).toBeDefined();
    expect(headings).toHaveLength(1);
    expect(main.textContent).toContain("Roleward foundation build");
  });

  it("shows the mode, environment and build identifier the metadata route reports", async () => {
    // Arrange
    renderAt("/");

    // Act
    const mode = await screen.findByText("fixture");

    // Assert
    expect(mode).toBeDefined();
    expect(screen.getByText("test")).toBeDefined();
    expect(screen.getByText("roleward/test")).toBeDefined();
    expect(screen.queryByText("unknown")).toBeNull();
  });

  it("states that the metadata is unknown when the route fails instead of inventing a mode", async () => {
    // Arrange
    fetchMock.mockImplementation(() =>
      Promise.resolve(
        jsonResponse(500, {
          schema_version: 1,
          status: "failed",
          result: {
            schema_version: 1,
            code: "INTERNAL",
            message: "The server returned a response this client cannot read.",
            details: {},
            retryable: false,
          },
        }),
      ),
    );

    // Act
    renderAt("/");
    const unknown = await screen.findAllByText("unknown");

    // Assert
    expect(unknown).toHaveLength(3);
  });

  it("puts the skip link first and moves focus to main when it is activated", () => {
    // Arrange
    renderAt("/");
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
});
