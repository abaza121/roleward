import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { App } from "./App";

describe("App placeholder shell", () => {
  it("renders one top-level heading inside the main landmark", () => {
    // Arrange
    render(<App />);

    // Act
    const headings = screen.getAllByRole("heading", { level: 1 });
    const main = screen.getByRole("main");

    // Assert
    expect(headings).toHaveLength(1);
    expect(main.textContent).toContain("Roleward foundation build");
    expect(screen.getByRole("banner")).toBeDefined();
  });
});
