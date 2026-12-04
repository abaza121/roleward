import { render, screen } from "@testing-library/react";
import { RouterProvider, createMemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RouteErrorBoundary } from "./RouteErrorBoundary";

/** A route element that always fails, standing in for a page with a rendering defect. */
function BrokenPage(): never {
  throw new Error("Synthetic render failure");
}

let consoleError: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  // React and React Router log a caught render error; the assertion is about what the reader sees,
  // and silencing the expected log keeps a real unexpected error visible in the output.
  consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
});

afterEach(() => {
  consoleError.mockRestore();
});

describe("RouteErrorBoundary", () => {
  it("replaces only the failing route with a recoverable page and a way back", () => {
    // Arrange
    const router = createMemoryRouter(
      [
        {
          path: "/broken",
          element: <BrokenPage />,
          errorElement: <RouteErrorBoundary />,
        },
      ],
      { initialEntries: ["/broken"] },
    );

    // Act
    render(<RouterProvider router={router} />);

    // Assert
    expect(
      screen.getByRole("heading", { level: 1, name: "This page could not be shown" }),
    ).toBeDefined();
    expect(screen.queryByText(/Synthetic render failure/)).toBeNull();
    expect(screen.getByRole("link", { name: "Return to the start page" })).toBeDefined();
  });
});
