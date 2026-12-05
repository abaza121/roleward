import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "../../app/providers";
import { ContractsPreviewPage, PREVIEW_ANSWER } from "../../features/contracts/ContractsPreviewPage";
import { CitationAnchor } from "../CitationAnchor";
import type { CitationRecord } from "../CitationAnchor";
import { MarkdownView } from "../MarkdownView";
import { MermaidFence } from "../MermaidFence";

/**
 * Safety and feature matrix for the Markdown renderer and the citation markers.
 *
 * Every assertion is made on the rendered result — roles, accessible names and text — and on the
 * absence of elements the renderer must never produce, so a change to the pipeline internals can
 * still be proved safe. The hostile cases are not a list of strings to filter: each one proves that
 * its unsafe form is absent from the DOM, which is the property ADR-006 requires.
 */

/** Elements a rendered response must never contain, whatever the source asked for. */
const FORBIDDEN_SELECTOR = "script, iframe, object, embed, form, base, meta, style, link";

/** One hostile source document, named for the case it proves. */
type HostileCase = {
  /** What the source tries to do, used in the test title. */
  readonly name: string;
  /** Markdown source carrying the attempt. */
  readonly markdown: string;
};

/** The raw-HTML and URL cases the matrix runs. */
const HOSTILE_CASES: readonly HostileCase[] = [
  { name: "a script element", markdown: "<script>window.__xss = 1;</script>\n\nAfter the script." },
  {
    name: "an image with an error handler",
    markdown: 'Before <img src="x" onerror="alert(1)"> after.',
  },
  { name: "an inline frame", markdown: '<iframe src="https://example.test/"></iframe>' },
  { name: "a javascript link", markdown: "[click me](javascript:alert(1))" },
  {
    name: "a data document link",
    markdown: "[data link](<data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==>)",
  },
  { name: "an entity-encoded javascript link", markdown: "[entity link](&#106;avascript:alert(1))" },
  { name: "a tab-split javascript link", markdown: "[tab link](<java\tscript:alert(1)>)" },
  { name: "a mixed-case javascript link", markdown: "[mixed](JaVaScRiPt:alert(1))" },
  { name: "a javascript autolink", markdown: "<javascript:alert(1)>" },
  {
    name: "a data image",
    markdown: "![pixel](<data:image/png;base64,iVBORw0KGgoAAAANSUhEUg==>)",
  },
];

/** The resolved citation the citation cases declare. */
const RESOLVED_CITATION: CitationRecord = {
  sourceTitle: "Synthetic operations note: request keys and duplicate writes",
  locator: "Section 3, Recording the outcome",
  excerpt: "The service replays the stored status code and body and does not run the handler again.",
};

/** Markdown source the GFM cases render. */
const GFM_SOURCE = [
  "| Endpoint | Retry |",
  "| --- | --- |",
  "| `POST /orders` | yes |",
  "",
  "- [x] store the outcome",
  "- [ ] coordinate two instances",
  "",
  "> A quotation from the source note.",
  "",
  "```ts",
  "const key = request.headers['Idempotency-Key'];",
  "```",
].join("\n");

/**
 * Renders one Markdown document and returns the container.
 * @param markdown Untrusted source the renderer processes.
 * @returns The rendered container.
 */
function renderMarkdown(markdown: string): HTMLElement {
  const { container } = render(<MarkdownView markdown={markdown} />);
  return container;
}

/**
 * Lists the elements a rendered tree must never contain.
 * @param container Rendered tree to inspect.
 * @returns One entry per forbidden element, empty when the tree is clean.
 */
function forbiddenMarkup(container: HTMLElement): string[] {
  return Array.from(container.querySelectorAll(FORBIDDEN_SELECTOR)).map(
    (element) => element.outerHTML,
  );
}

/**
 * Lists every event-handler attribute in a rendered tree.
 * @param container Rendered tree to inspect.
 * @returns Attribute names such as `onerror`, empty when the tree carries none.
 */
function eventHandlerAttributes(container: HTMLElement): string[] {
  return Array.from(container.querySelectorAll("*")).flatMap((element) =>
    Array.from(element.attributes)
      .map((attribute) => attribute.name)
      .filter((name) => /^on/iu.test(name)),
  );
}

/**
 * Lists every rendered link or image target whose scheme is not allowlisted.
 *
 * The check reads the URL the browser would follow, not the source text: a scheme the renderer
 * failed to neutralise shows up here even when the Markdown around it looks harmless.
 * @param container Rendered tree to inspect.
 * @returns One entry per disallowed target, empty when every target is allowed.
 */
function disallowedUrlTargets(container: HTMLElement): string[] {
  const targets = Array.from(container.querySelectorAll("a[href], img[src]")).map(
    (element) => element.getAttribute("href") ?? element.getAttribute("src") ?? "",
  );
  return targets.filter((target) => {
    const scheme = /^([a-zA-Z][a-zA-Z0-9+.-]*):/u.exec(target);
    const name = scheme?.[1] ?? "";
    return scheme !== null && !/^(https?|mailto)$/iu.test(name);
  });
}

/**
 * Renders the contracts preview against stubbed API documents.
 *
 * The page reads `/api/v1/meta` and the fixture list through the typed client, so the stubs carry
 * exactly the documents those routes publish; the renderer preview below them needs no other read.
 * @returns The rendered container once the preview section is on screen.
 */
async function renderContractsPreview(): Promise<HTMLElement> {
  const fetchMock = vi.fn<typeof fetch>().mockImplementation((input) => {
    const path = typeof input === "string" ? input : "";
    const body =
      path === "/api/v1/dev/fixtures"
        ? {
            schema_version: 1,
            status: "complete",
            result: {
              schema_version: 1,
              scenarios: [
                {
                  schema_version: 1,
                  scenario_id: "backend-01",
                  manifest_sha256: "a".repeat(64),
                  synthetic: true,
                },
              ],
            },
          }
        : {
            schema_version: 1,
            build_id: "roleward/test",
            mode: "fixture",
            environment: "dev",
            feature_flags: {
              schema_version: 1,
              dev_fixtures: true,
              live_provider: false,
              streaming_chat: false,
            },
          };
    return Promise.resolve(
      new Response(JSON.stringify(body), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  const { container } = render(
    <AppProviders>
      <ContractsPreviewPage />
    </AppProviders>,
  );
  await screen.findByRole("heading", { level: 2, name: "Rendered answer preview" });
  return container;
}

/**
 * Collapses runs of whitespace so rendered text can be compared with source text.
 *
 * Markdown turns the source's line breaks into spaces and React may split text across nodes, so the
 * comparison is made on meaning rather than on the exact layout of either form.
 * @param text Text to normalise.
 * @returns The text with every whitespace run collapsed to one space.
 */
function normalised(text: string): string {
  return text.replace(/\s+/gu, " ").trim();
}

/** Segments from the repository root to the frozen answer the renderer preview embeds. */
const FROZEN_ANSWER_SEGMENTS: readonly string[] = [
  "evaluations",
  "scenarios",
  "backend-01",
  "answers",
  "independent-cross-instance.txt",
];

/** Segments from the repository root to the scenario's frozen citation document. */
const FROZEN_CITATIONS_SEGMENTS: readonly string[] = [
  "evaluations",
  "scenarios",
  "backend-01",
  "citations.json",
];

/** How many directories above the test file the repository root may sit. */
const MAX_ANCESTOR_HOPS = 8;

/**
 * The one member of Node's file-system module the drift check calls.
 *
 * The module name is held in a variable because the application's `tsconfig` types the browser
 * build only: a literal `import("node:fs")` would need Node's ambient types, which this package
 * deliberately does not install. The module is loaded at run time and the shape the check uses is
 * proved below, the same way the client proves a response before it reads it. `?raw` imports are not
 * an alternative: the Vite dev server's allow list covers `frontend/` only, and the fixtures live
 * one directory above it.
 */
const NODE_FILE_SYSTEM = "node:fs";

/** The file-system reader the drift check needs. */
type FileReader = {
  readFileSync: (path: string, encoding: "utf8") => string;
};

/**
 * Proves that one loaded module exposes the reader the drift check calls.
 * @param module Value resolved from the module system, still unknown.
 * @returns True when the module can read a file as UTF-8 text.
 */
function isFileReader(module: unknown): module is FileReader {
  return (
    typeof module === "object" &&
    module !== null &&
    typeof (module as Record<string, unknown>).readFileSync === "function"
  );
}

/**
 * Reads one repository file from the test process.
 *
 * The path is built from the running test file and its ancestors, because the suite has no Node
 * path helper and must not assume the working directory; the first ancestor that carries the file
 * wins. A file that is not in this checkout returns `null`, which is how a drift check skips on a
 * tree that does not ship the fixtures.
 * @param segments Path of the file below the repository root.
 * @returns The file's text, or `null` when no ancestor carries it.
 */
async function readRepositoryFile(segments: readonly string[]): Promise<string | null> {
  const loaded: unknown = await import(NODE_FILE_SYSTEM);
  const reader = isFileReader(loaded) ? loaded : null;
  const testPath = expect.getState().testPath;
  if (reader === null || testPath === undefined) {
    return null;
  }
  const directories = testPath.split(/[\\/]/u);
  directories.pop();
  for (let hop = 0; hop <= MAX_ANCESTOR_HOPS && directories.length > 0; hop += 1) {
    try {
      return reader.readFileSync([...directories, ...segments].join("/"), "utf8");
    } catch {
      // Not this level: the fixture sits above the frontend package, not beside the test file.
    }
    directories.pop();
  }
  return null;
}

/** The passage and source title the renderer preview's resolved citation points at. */
type FrozenCitation = {
  sourceTitle: string;
  locator: string;
  excerpt: string;
};

/**
 * Reads one passage of the frozen citation document.
 *
 * Every member is proved before it is read, so a document that changes shape makes the drift check
 * report an unreadable fixture instead of comparing the preview against nothing.
 * @param document Parsed `citations.json`, still unknown.
 * @param spanId Identifier the renderer preview declares.
 * @returns The passage with its snapshot title, or `null` when the document does not carry it.
 */
function readFrozenCitation(document: unknown, spanId: string): FrozenCitation | null {
  if (typeof document !== "object" || document === null) {
    return null;
  }
  const passages: unknown = (document as { passages?: unknown }).passages;
  const snapshots: unknown = (document as { snapshots?: unknown }).snapshots;
  if (typeof passages !== "object" || passages === null || !Array.isArray(snapshots)) {
    return null;
  }
  const passage: unknown = (passages as Record<string, unknown>)[spanId];
  const snapshot: unknown = snapshots[0];
  if (typeof passage !== "object" || passage === null || typeof snapshot !== "object") {
    return null;
  }
  const { locator, excerpt } = passage as { locator?: unknown; excerpt?: unknown };
  const { title } = snapshot as { title?: unknown };
  if (typeof locator !== "string" || typeof excerpt !== "string" || typeof title !== "string") {
    return null;
  }
  return { sourceTitle: title, locator, excerpt };
}

/** The frozen answer text, or `null` when this checkout does not carry the fixtures. */
const frozenAnswer = await readRepositoryFile(FROZEN_ANSWER_SEGMENTS);

/** The frozen citation document, or `null` when this checkout does not carry the fixtures. */
const frozenCitations = await readRepositoryFile(FROZEN_CITATIONS_SEGMENTS);

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("MarkdownView raw HTML", () => {
  it.each(HOSTILE_CASES)("does not render $name as markup", ({ markdown }) => {
    // Act
    const container = renderMarkdown(markdown);

    // Assert
    expect(forbiddenMarkup(container)).toEqual([]);
    expect(eventHandlerAttributes(container)).toEqual([]);
    expect(disallowedUrlTargets(container)).toEqual([]);
  });

  it("drops a script element and keeps the text around it", () => {
    // Act
    const container = renderMarkdown("<script>window.__xss = 1;</script>\n\nAfter the script.");

    // Assert
    expect(container.querySelector("script")).toBeNull();
    expect(container.textContent).not.toContain("window.__xss");
    expect(screen.getByText("After the script.")).toBeDefined();
  });

  it("keeps an image with an error handler out of the document", () => {
    // Act
    const container = renderMarkdown('Before <img src="x" onerror="alert(1)"> after.');

    // Assert
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toContain("Before  after.");
  });
});

describe("MarkdownView URL allowlist", () => {
  it("leaves a javascript link as plain text with no target", () => {
    // Act
    const container = renderMarkdown("[click me](javascript:alert(1))");
    const anchor = container.querySelector("a");

    // Assert
    expect(anchor).not.toBeNull();
    expect(anchor?.hasAttribute("href")).toBe(false);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText("click me")).toBeDefined();
  });

  it("neutralises an entity-encoded scheme after the character reference is decoded", () => {
    // Act
    const container = renderMarkdown("[entity link](&#106;avascript:alert(1))");

    // Assert
    expect(container.querySelector("a")?.hasAttribute("href")).toBe(false);
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("neutralises a scheme separated by a tab", () => {
    // Act
    const container = renderMarkdown("[tab link](<java\tscript:alert(1)>)");

    // Assert
    expect(container.querySelector("a")?.hasAttribute("href")).toBe(false);
  });

  it("neutralises a data document link", () => {
    // Act
    const container = renderMarkdown(
      "[data link](<data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==>)",
    );

    // Assert
    expect(container.querySelector("a")?.hasAttribute("href")).toBe(false);
  });

  it("keeps an allowlisted external link and nulls the opener", () => {
    // Act
    renderMarkdown("[docs](https://example.test/guide)");
    const link = screen.getByRole("link", { name: "docs" });

    // Assert
    expect(link.getAttribute("href")).toBe("https://example.test/guide");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(link.getAttribute("target")).toBeNull();
  });

  it("keeps a relative link without an opener attribute it cannot use", () => {
    // Act
    renderMarkdown("[start](/start)");

    // Assert
    expect(screen.getByRole("link", { name: "start" }).getAttribute("rel")).toBeNull();
  });

  it("keeps a mailto link", () => {
    // Act
    renderMarkdown("[mail](mailto:evaluation@example.test)");

    // Assert
    expect(screen.getByRole("link", { name: "mail" }).getAttribute("href")).toBe(
      "mailto:evaluation@example.test",
    );
  });
});

describe("MarkdownView GFM", () => {
  it("renders a table with its header cells and body cells", () => {
    // Act
    const container = renderMarkdown("| Endpoint | Retry |\n| --- | --- |\n| `POST /orders` | yes |");
    const table = screen.getByRole("table");

    // Assert
    expect(within(table).getByRole("columnheader", { name: "Endpoint" })).toBeDefined();
    expect(within(table).getByRole("cell", { name: "yes" })).toBeDefined();
    expect(container.querySelectorAll("thead th")).toHaveLength(2);
  });

  it("renders task list items as disabled checkboxes", () => {
    // Act
    renderMarkdown("- [x] store the outcome\n- [ ] coordinate two instances");
    const checkboxes = screen.getAllByRole("checkbox");

    // Assert
    expect(checkboxes).toHaveLength(2);
    const [stored, pending] = checkboxes;
    expect(checkboxes.every((box) => box.hasAttribute("disabled"))).toBe(true);
    expect((stored as HTMLInputElement | undefined)?.checked).toBe(true);
    expect((pending as HTMLInputElement | undefined)?.checked).toBe(false);
    expect(screen.getByText("coordinate two instances")).toBeDefined();
  });

  it("renders a fenced code block as inert preformatted text", () => {
    // Act
    const container = renderMarkdown("```ts\nconst key = request.headers['Idempotency-Key'];\n```");
    const code = container.querySelector("pre > code");

    // Assert
    expect(code).not.toBeNull();
    expect(code?.className).toContain("language-ts");
    expect(code?.textContent).toBe("const key = request.headers['Idempotency-Key'];\n");
    expect(container.querySelectorAll("button")).toHaveLength(0);
    const block = code?.closest("pre");
    expect(block?.tabIndex).toBe(0);
    block?.focus();
    expect(document.activeElement).toBe(block);
  });

  it("renders a blockquote and a nested list", () => {
    // Act
    const container = renderMarkdown("> A quotation.\n\n1. first\n   - nested\n2. second");

    // Assert
    expect(container.querySelector("blockquote")?.textContent).toContain("A quotation.");
    expect(container.querySelectorAll("ol > li")).toHaveLength(2);
    expect(container.querySelectorAll("ol ul > li")).toHaveLength(1);
    expect(screen.getByText("nested")).toBeDefined();
  });

  it("renders the whole GFM document without unsafe markup", () => {
    // Act
    const container = renderMarkdown(GFM_SOURCE);

    // Assert
    expect(screen.getByRole("table")).toBeDefined();
    expect(screen.getAllByRole("checkbox")).toHaveLength(2);
    expect(container.querySelector("blockquote")).not.toBeNull();
    expect(container.querySelector("pre > code.language-ts")).not.toBeNull();
    expect(forbiddenMarkup(container)).toEqual([]);
  });
});

describe("MarkdownView citations", () => {
  it("names a resolved citation with its source title and locator", () => {
    // Arrange
    const onCitationSelect = vi.fn<(citation: CitationRecord) => void>();
    render(
      <MarkdownView
        markdown="A settled answer."
        citations={[{ citationId: "span:known", citation: RESOLVED_CITATION }]}
        onCitationSelect={onCitationSelect}
      />,
    );

    // Act
    const marker = screen.getByRole("button", {
      name: /^Source 1: Synthetic operations note: request keys and duplicate writes, Section 3, Recording the outcome$/u,
    });
    marker.focus();

    // Assert
    expect(document.activeElement).toBe(marker);
    expect(marker.getAttribute("title")).toBe(
      "Synthetic operations note: request keys and duplicate writes: Section 3, Recording the outcome",
    );
    fireEvent.click(marker);
    expect(onCitationSelect).toHaveBeenCalledWith(RESOLVED_CITATION);
  });

  it("states that an unknown citation has no source instead of offering a dead link", () => {
    // Act
    render(
      <MarkdownView
        markdown="A settled answer."
        citations={[{ citationId: "span:missing", citation: null }]}
      />,
    );

    // Assert
    const unavailable = screen.getByText(/source unavailable/iu);
    expect(unavailable.textContent).toContain("span:missing");
    expect(within(unavailable.closest("li") as HTMLElement).queryByRole("button")).toBeNull();
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText("1")).toBeDefined();
  });

  it("renders no citation region when the answer declares none", () => {
    // Act
    const { container } = render(<MarkdownView markdown="A settled answer." />);

    // Assert
    expect(container.querySelector("section")).toBeNull();
    expect(screen.queryByRole("list")).toBeNull();
  });
});

describe("MermaidFence", () => {
  it("shows a Mermaid block as inert text with a notice", () => {
    // Act
    const container = renderMarkdown(
      '```mermaid\ngraph TD\n  A --> B\n  click A "javascript:alert(1)"\n```',
    );

    // Assert
    expect(screen.getByText(/Diagram renderer not enabled/iu)).toBeDefined();
    const code = container.querySelector("pre > code");
    expect(code?.textContent).toContain("graph TD");
    expect(code?.textContent).toContain('click A "javascript:alert(1)"');
    expect(container.querySelectorAll("iframe, svg, canvas")).toHaveLength(0);
    expect(document.querySelectorAll("script")).toHaveLength(0);
    expect(container.querySelector("pre")?.tabIndex).toBe(0);
  });

  it("keeps a diagram's HTML as escaped text", () => {
    // Act
    const { container } = render(<MermaidFence source={'graph TD\n  A["<script>alert(1)</script>"]'} />);

    // Assert
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("pre > code")?.textContent).toContain("<script>alert(1)</script>");
  });
});

describe("CitationAnchor", () => {
  it("reports the unavailable identifier and number in the marker's own text", () => {
    // Act
    const { container } = render(
      <CitationAnchor marker={2} citationId="span:unknown" citation={null} onSelect={vi.fn()} />,
    );

    // Assert
    expect(screen.getByText(/source unavailable/iu).textContent).toContain("span:unknown");
    expect(screen.getByText("2")).toBeDefined();
    expect(container.querySelector("button")).toBeNull();
  });
});

describe("Contracts preview answer preview", () => {
  it("renders the frozen answer with a resolved and an unavailable citation", async () => {
    // Act
    const container = await renderContractsPreview();

    // Assert
    expect(normalised(container.textContent ?? "")).toContain(
      "A durable request key has to be owned by the client",
    );
    expect(
      screen.getByRole("button", {
        name: /^Source 1: Synthetic operations note: request keys and duplicate writes, Section 3, Recording the outcome$/u,
      }),
    ).toBeDefined();
    expect(screen.getByText(/source unavailable/iu).textContent).toContain("span:00000000-0000-7000-8000-000000000000");
    expect(forbiddenMarkup(container)).toEqual([]);
  });

  it("opens the cited source in a focused panel when the marker is activated", async () => {
    // Arrange
    const container = await renderContractsPreview();
    const marker = screen.getByRole("button", { name: /^Source 1: /u });

    // Act
    marker.focus();
    fireEvent.click(marker);

    // Assert
    const panel = screen.getByRole("region", { name: "Cited source" });
    expect(document.activeElement).toBe(panel);
    expect(normalised(panel.textContent ?? "")).toContain(
      "Synthetic operations note: request keys and duplicate writes",
    );
    expect(normalised(panel.textContent ?? "")).toContain("Section 3, Recording the outcome");
    expect(container.querySelector("a[href^='javascript']")).toBeNull();
  });
});

describe("Renderer preview drift gate", () => {
  it.skipIf(frozenAnswer === null)(
    "keeps the embedded preview answer identical to the frozen fixture",
    () => {
      // Arrange: the fixture ends with one line feed, which carries no Markdown meaning here.
      const expected = frozenAnswer?.endsWith("\n") === true ? frozenAnswer.slice(0, -1) : frozenAnswer;

      // Assert
      expect(PREVIEW_ANSWER).toBe(expected);
    },
  );

  it.skipIf(frozenCitations === null)(
    "keeps the preview citation identical to the frozen citation document",
    async () => {
      // Arrange
      const parsed: unknown = JSON.parse(frozenCitations ?? "null");
      const frozen = readFrozenCitation(parsed, "span:01a24276-7600-71e9-a083-f932b7e2d623");
      expect(frozen).not.toBeNull();

      // Act
      await renderContractsPreview();
      fireEvent.click(screen.getByRole("button", { name: /^Source 1: /u }));
      const panel = normalised(screen.getByRole("region", { name: "Cited source" }).textContent ?? "");

      // Assert
      expect(panel).toContain(normalised(frozen?.sourceTitle ?? ""));
      expect(panel).toContain(normalised(frozen?.locator ?? ""));
      expect(panel).toContain(normalised(frozen?.excerpt ?? ""));
    },
  );
});
