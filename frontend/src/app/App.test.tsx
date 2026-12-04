import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { failureBody, jsonResponse, metaResponse, stubFetch } from "../test/apiStubs";
import { App } from "./App";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("App", () => {
  it("renders one top-level heading inside the main landmark", async () => {
    // Arrange: the application root reads both the metadata and the session on mount.
    vi.stubGlobal(
      "fetch",
      stubFetch([
        { path: "/api/v1/meta", respond: metaResponse },
        {
          path: "/api/v1/auth/session",
          respond: () => jsonResponse(401, failureBody("UNAUTHENTICATED", "Authentication is required.")),
        },
      ]),
    );

    // Act
    render(<App />);
    await screen.findByRole("link", { name: "Sign in" });

    // Assert
    const headings = screen.getAllByRole("heading", { level: 1 });
    const main = screen.getByRole("main");

    expect(headings).toHaveLength(1);
    expect(main.textContent).toContain("Roleward foundation build");
    expect(screen.getByRole("banner")).toBeDefined();
  });
});
