import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import styles from "./IntakeFields.module.css";
import { IntakeFields } from "./IntakeFields";
import type { ExperienceIntakeResult, IntakeDraft, JobIntakeResult } from "./IntakeFields";
import type { PdfPreviewDocument, PreviewConfirmation } from "./PdfPreview";

/**
 * Component tests for the I1.20 intake controls.
 *
 * Every fixture is synthetic: a `.test` address, an invented advert and an invented profile, and a
 * PDF whose bytes are never parsed because jsdom is not a PDF reader. The tests prove the claims the
 * card makes rather than the component's internals: both input modes are named and reachable, a
 * refusal keeps every entered value and offers the paste fallback, the preview saves nothing until
 * an explicit confirmation, editing drops the page hint, service text is escaped, and no draft
 * survives an actor change or reaches browser storage.
 *
 * The saved confirmation is proved the two ways jsdom can prove motion: the rendered element is
 * checked for its emphasis class and for its identity across renders, so a re-render cannot replay a
 * one-shot animation, and the stylesheet is read from disk to show that every animation is declared
 * inside `prefers-reduced-motion: no-preference` and that the flash never hides the sentence.
 *
 * jsdom cannot move focus with Tab, and this workspace has no `user-event` dependency, so keyboard
 * evidence here is limited to native element semantics plus the focus moves the component performs
 * itself. A live-browser pass belongs to I1.26, which mounts the section on a route.
 */

/** First actor whose draft the tests type into. */
const ACTOR_ONE = "actor:learner-one";

/** Second actor the draft must not survive. */
const ACTOR_TWO = "actor:learner-two";

/** Synthetic job address; `.test` is reserved for fixtures and never resolves. */
const SYNTHETIC_JOB_URL = "https://jobs.example.test/synthetic-role";

/** Synthetic advert text; no real employer, role or requirement appears in this file. */
const SYNTHETIC_JOB_TEXT = "Synthetic advert: a fixture role with a fixture requirement.";

/** Synthetic experience text. */
const SYNTHETIC_EXPERIENCE = "Synthetic experience: a fixture project and a fixture skill.";

/** First page of the synthetic preview, used to compute its locator. */
const PAGE_ONE = "Synthetic learner profile";

/** Second page of the synthetic preview. */
const PAGE_TWO = "Fixture project: a task list";

/** Preview text the locators below address: the two pages joined by one line feed. */
const PREVIEW_TEXT = `${PAGE_ONE}\n${PAGE_TWO}`;

/**
 * A preview whose two locators reconstruct its text, as the I1.09 builder guarantees.
 *
 * The hash is a synthetic 64-character value; nothing in this component hashes text, and the test
 * only proves the value is echoed back unchanged on confirmation.
 */
const SYNTHETIC_PREVIEW: PdfPreviewDocument = {
  text: PREVIEW_TEXT,
  pages: [
    { pageNumber: 1, start: 0, end: PAGE_ONE.length },
    { pageNumber: 2, start: PAGE_ONE.length + 1, end: PREVIEW_TEXT.length },
  ],
  pageCount: 2,
  parser: "pypdf 7.2.0",
  contentHash: "0".repeat(64),
};

/** Markup that must never be parsed as HTML by any surface of these controls. */
const MARKUP = '<img src=x onerror="alert(1)"><script>alert(2)</script>';

/** Reports what the form submitted; the page owns the request in production. */
const onSubmit = vi.fn<(draft: IntakeDraft) => void>();

/** Reports an explicit preview confirmation. */
const onConfirmPreview = vi.fn<(confirmation: PreviewConfirmation) => void>();

/** Reports that the preview was discarded. */
const onCancelPreview = vi.fn<() => void>();

/** The result props one render carries; the callbacks are shared spies. */
type HarnessProps = {
  /** Actor whose draft this form holds. */
  draftOwner: string;
  /** Fixture answer for the job input. */
  jobResult: JobIntakeResult | null;
  /** Fixture answer for the experience input. */
  experienceResult: ExperienceIntakeResult | null;
};

/** What a test needs back from a render to act again. */
type IntakeHarness = {
  /** The rendered container, for markup-level assertions. */
  container: HTMLElement;
  /** Re-renders with changed props, keeping the form mounted unless the owner changes. */
  rerender(update: Partial<HarnessProps>): void;
  /** Unmounts the tree, as a page change would. */
  unmount(): void;
};

/**
 * Renders the intake controls with synthetic results.
 * @param initial Props that differ from the empty draft and no result.
 * @returns The container and the ways to change the props.
 */
function renderIntake(initial: Partial<HarnessProps> = {}): IntakeHarness {
  let props: HarnessProps = {
    draftOwner: ACTOR_ONE,
    jobResult: null,
    experienceResult: null,
    ...initial,
  };
  const view = render(
    <IntakeFields
      {...props}
      onCancelPreview={onCancelPreview}
      onConfirmPreview={onConfirmPreview}
      onSubmit={onSubmit}
    />,
  );
  return {
    container: view.container,
    rerender(update: Partial<HarnessProps>): void {
      props = { ...props, ...update };
      view.rerender(
        <IntakeFields
          {...props}
          onCancelPreview={onCancelPreview}
          onConfirmPreview={onConfirmPreview}
          onSubmit={onSubmit}
        />,
      );
    },
    unmount(): void {
      view.unmount();
    },
  };
}

/**
 * Builds one synthetic PDF file.
 *
 * jsdom never reads the bytes, so the content only has to look like a PDF header; the test asserts
 * the file the draft carries, not what a parser would extract from it.
 * @returns A file object the file input accepts as a selection.
 */
function syntheticPdf(): File {
  return new File(["%PDF-1.7 synthetic fixture"], "synthetic-profile.pdf", {
    type: "application/pdf",
  });
}

/**
 * Types a job address into the visible URL control.
 * @param value Address to enter; the synthetic fixture address when omitted.
 */
function fillJobUrl(value: string = SYNTHETIC_JOB_URL): void {
  fireEvent.change(screen.getByLabelText("Job URL"), { target: { value } });
}

/**
 * Types experience text into the visible experience control.
 * @param value Text to enter; the synthetic fixture text when omitted.
 */
function fillExperience(value: string = SYNTHETIC_EXPERIENCE): void {
  fireEvent.change(screen.getByLabelText("Experience text"), { target: { value } });
}

/** Activates the form's one submit button. */
function submit(): void {
  fireEvent.click(screen.getByRole("button", { name: "Save these inputs" }));
}

/**
 * Reads the text of every element one `aria-describedby` attribute points at.
 * @param control Control whose description is read.
 * @returns The joined text of the described elements.
 */
function descriptionOf(control: HTMLElement): string {
  const describedBy = control.getAttribute("aria-describedby") ?? "";
  return describedBy
    .split(" ")
    .filter((id) => id !== "")
    .map((id) => document.getElementById(id)?.textContent ?? "")
    .join(" ");
}

/** The one member of Node's file-system module the stylesheet check calls. */
const NODE_FILE_SYSTEM = "node:fs";

/**
 * Reads the module stylesheet these controls are written to.
 *
 * The file is read from the test process rather than imported: a CSS-module import resolves to an
 * object of hashed class names, and the rules that decide whether an animation exists at all are
 * declarations, not names. The path is built from the running test file, so the suite assumes no
 * working directory.
 * @returns The stylesheet text, or `null` when the file is not beside this test.
 */
async function readStylesheet(): Promise<string | null> {
  const loaded: unknown = await import(NODE_FILE_SYSTEM);
  if (
    typeof loaded !== "object" ||
    loaded === null ||
    typeof (loaded as Record<string, unknown>).readFileSync !== "function"
  ) {
    return null;
  }
  const reader = loaded as { readFileSync: (path: string, encoding: "utf8") => string };
  const testPath = expect.getState().testPath;
  if (testPath === undefined) {
    return null;
  }
  const directory = testPath.split(/[\\/]/u).slice(0, -1).join("/");
  try {
    return reader.readFileSync(`${directory}/IntakeFields.module.css`, "utf8");
  } catch {
    return null;
  }
}

/**
 * Removes block comments from a stylesheet.
 *
 * A comment sits between one rule and the next, so leaving it in would make a declaration's selector
 * begin with the prose that explains it and no lookup by class name would match.
 * @param css Stylesheet text.
 * @returns The same text without its block comments.
 */
function withoutComments(css: string): string {
  return css.replace(/\/\*[\s\S]*?\*\//gu, "");
}

/**
 * Splits a stylesheet into one entry per declaration block.
 * @param css Stylesheet text, already stripped of comments.
 * @returns One entry per innermost block, with its selector, declarations and offset.
 */
function blocksOf(css: string): readonly { selector: string; body: string; index: number }[] {
  return [...css.matchAll(/([^{}]+)\{([^{}]*)\}/gu)].map((match) => ({
    selector: (match[1] ?? "").trim(),
    body: match[2] ?? "",
    index: match.index ?? 0,
  }));
}

/** The stack of class names one rendered element carries. */
function classesOf(element: Element): readonly string[] {
  return element.className.split(" ").filter((name) => name !== "");
}

/**
 * Reads the body of one `@keyframes` at-rule, braces balanced.
 *
 * A plain slice from one at-rule to the next would include the rules written between them, so the
 * closing brace is found by counting nesting instead of assuming what follows.
 * @param css Stylesheet text, already stripped of comments.
 * @param name Animation name the at-rule declares.
 * @returns The declarations inside the at-rule, or `null` when it is absent or unbalanced.
 */
function keyframesBody(css: string, name: string): string | null {
  const start = css.indexOf(`@keyframes ${name}`);
  if (start === -1) {
    return null;
  }
  const open = css.indexOf("{", start);
  if (open === -1) {
    return null;
  }
  let depth = 0;
  for (let index = open; index < css.length; index += 1) {
    if (css[index] === "{") {
      depth += 1;
    } else if (css[index] === "}") {
      depth -= 1;
      if (depth === 0) {
        return css.slice(open + 1, index);
      }
    }
  }
  return null;
}

beforeEach(() => {
  onSubmit.mockReset();
  onConfirmPreview.mockReset();
  onCancelPreview.mockReset();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("IntakeFields", () => {
  it("names both input modes and describes every control it exposes", () => {
    // Arrange
    renderIntake();

    // Act
    const url = screen.getByLabelText<HTMLInputElement>("Job URL");

    // Assert: the section and both groups are named, and each mode is a labelled radio choice.
    expect(screen.getByRole("heading", { level: 2, name: "Your job and experience" })).toBeDefined();
    expect(screen.getByRole("group", { name: "The job you are targeting" })).toBeDefined();
    expect(screen.getByRole("group", { name: "Your experience" })).toBeDefined();
    expect(screen.getByRole("group", { name: "How you want to supply the job" })).toBeDefined();
    expect(
      screen.getByRole("group", { name: "How you want to supply your experience" }),
    ).toBeDefined();
    expect(screen.getByRole<HTMLInputElement>("radio", { name: "From a job URL" }).checked).toBe(
      true,
    );
    expect(
      screen.getByRole<HTMLInputElement>("radio", { name: "By pasting the advert text" }).checked,
    ).toBe(false);
    expect(screen.getByRole<HTMLInputElement>("radio", { name: "From a PDF" }).checked).toBe(false);
    expect(screen.getByRole("button", { name: "Save these inputs" })).toBeDefined();

    // Assert: the visible control is described by its hint, and the hidden alternative is not
    // exposed to assistive technology even though it stays mounted to keep its value.
    expect(descriptionOf(url)).toContain("The full address of the advert");
    expect(screen.queryByRole("textbox", { name: "Job advert text" })).toBeNull();
    expect(
      screen.getByLabelText<HTMLTextAreaElement>("Job advert text").closest("[hidden]"),
    ).not.toBeNull();
    expect(descriptionOf(screen.getByLabelText("Experience text"))).toContain(
      "Describe the roles, projects and skills",
    );
  });

  it("summarises both missing values, focuses the summary and links each entry to its control", () => {
    // Arrange
    renderIntake();

    // Act
    submit();

    // Assert: one alert lists both fields, and focus leaves the button for it.
    const summary = screen.getByRole("alert");
    expect(document.activeElement).toBe(summary);
    expect(within(summary).getAllByRole("listitem")).toHaveLength(2);
    expect(
      within(summary).getByRole("link", { name: /^Job URL: Enter the job URL/ }),
    ).toBeDefined();
    expect(
      within(summary).getByRole("link", { name: /^Experience text: Paste your experience/ }),
    ).toBeDefined();
    expect(onSubmit).not.toHaveBeenCalled();

    // Assert: the invalid control is marked and points at its own message.
    const url = screen.getByLabelText<HTMLInputElement>("Job URL");
    expect(url.getAttribute("aria-invalid")).toBe("true");
    expect(descriptionOf(url)).toContain("Enter the job URL, or choose to paste the advert text");

    // Act: activating a summary entry puts the caret where the fix belongs.
    fireEvent.click(within(summary).getByRole("link", { name: /^Job URL: / }));

    // Assert
    expect(document.activeElement).toBe(url);
  });

  it("keeps the typed address when the service refuses it and offers the paste fallback", () => {
    // Arrange
    const harness = renderIntake();
    fillJobUrl();
    fillExperience();

    // Act
    submit();

    // Assert: the draft is reported exactly as typed, in the mode the learner chose.
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit.mock.calls[0]?.[0]).toEqual({
      job: { mode: "url", url: SYNTHETIC_JOB_URL },
      experience: { mode: "text", text: SYNTHETIC_EXPERIENCE },
    });

    // Act: a deterministic refusal arrives, which only pasted text can resolve.
    harness.rerender({
      jobResult: {
        status: "needs_paste",
        reason: "unknown_locator",
        message: "This build holds no copy of that synthetic page.",
      },
    });

    // Assert: the refusal is an alert with its reason and the service's own message, no retry.
    const refusal = screen.getByRole("alert");
    expect(within(refusal).getByText("The job URL cannot be used")).toBeDefined();
    expect(within(refusal).getByText("This build has no copy of that page.")).toBeDefined();
    expect(within(refusal).getByText("This build holds no copy of that synthetic page.")).toBeDefined();
    expect(within(refusal).queryByRole("button", { name: "Try again" })).toBeNull();
    expect(screen.getByLabelText<HTMLInputElement>("Job URL").value).toBe(SYNTHETIC_JOB_URL);

    // Act
    fireEvent.click(within(refusal).getByRole("button", { name: "Paste the job text instead" }));

    // Assert: the paste alternative is now the exposed control, focused, and the URL is kept.
    expect(document.activeElement).toBe(screen.getByLabelText("Job advert text"));
    expect(screen.queryByRole("textbox", { name: "Job URL" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();

    // Act: switching back is one radio choice, and nothing has to be retyped.
    fireEvent.click(screen.getByRole("radio", { name: "From a job URL" }));

    // Assert
    expect(screen.getByRole("textbox", { name: "Job URL" })).toBeDefined();
    expect(screen.getByLabelText<HTMLInputElement>("Job URL").value).toBe(SYNTHETIC_JOB_URL);
  });

  it("offers a retry only for a refusal the same input may survive", () => {
    // Arrange
    const harness = renderIntake();
    fillJobUrl();
    fillExperience();
    submit();
    onSubmit.mockClear();

    // Act
    harness.rerender({
      jobResult: {
        status: "rejected",
        reason: "blocked",
        message: "The synthetic page could not be reached.",
      },
    });

    // Assert: a transient refusal carries the retry, which resends the same untouched draft.
    const refusal = screen.getByRole("alert");
    expect(within(refusal).getByText("The job URL could not be read yet")).toBeDefined();
    expect(within(refusal).getByText("The page could not be reached.")).toBeDefined();
    fireEvent.click(within(refusal).getByRole("button", { name: "Try again" }));

    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit.mock.calls[0]?.[0]).toEqual({
      job: { mode: "url", url: SYNTHETIC_JOB_URL },
      experience: { mode: "text", text: SYNTHETIC_EXPERIENCE },
    });
    expect(screen.getByLabelText<HTMLInputElement>("Job URL").value).toBe(SYNTHETIC_JOB_URL);
    expect(screen.getByLabelText<HTMLTextAreaElement>("Experience text").value).toBe(
      SYNTHETIC_EXPERIENCE,
    );
  });

  it("keeps a rejected PDF chosen and moves focus to the paste alternative", () => {
    // Arrange
    const harness = renderIntake();
    fireEvent.click(screen.getByRole("radio", { name: "From a PDF" }));
    const file = syntheticPdf();
    fireEvent.change(screen.getByLabelText("Experience PDF"), { target: { files: [file] } });
    fillJobUrl();

    // Act
    submit();

    // Assert: the file itself is the draft value; nothing is read or serialised here.
    expect(onSubmit.mock.calls[0]?.[0]?.experience.mode).toBe("pdf");
    expect(onSubmit.mock.calls[0]?.[0]?.experience).toHaveProperty("file", file);

    // Act
    harness.rerender({
      experienceResult: {
        status: "needs_paste",
        reason: "image_only",
        message: "The synthetic PDF carries no extractable text, so paste the text instead.",
      },
    });

    // Assert: the refusal names the reason, the file stays selected, nothing was saved.
    const refusal = screen.getByRole("alert");
    expect(within(refusal).getByText("The PDF cannot be used")).toBeDefined();
    expect(
      within(refusal).getByText("The PDF has no text to extract, as a scanned document does."),
    ).toBeDefined();
    expect(screen.getByLabelText<HTMLInputElement>("Experience PDF").files?.[0]?.name).toBe(
      "synthetic-profile.pdf",
    );

    // Act
    fireEvent.click(within(refusal).getByRole("button", { name: "Paste your experience instead" }));

    // Assert
    expect(document.activeElement).toBe(screen.getByLabelText("Experience text"));
    expect(screen.queryByRole("region", { name: "Preview of the extracted text" })).toBeNull();
  });

  it("shows the extracted text and page hint and saves only on an explicit confirmation", () => {
    // Arrange
    const harness = renderIntake();
    fillJobUrl();
    fillExperience();
    submit();

    // Act
    harness.rerender({ experienceResult: { status: "preview", preview: SYNTHETIC_PREVIEW } });

    // Assert: the preview is a named region, its hint names both pages, and nothing was confirmed.
    const preview = screen.getByRole("region", { name: "Preview of the extracted text" });
    const text = within(preview).getByLabelText<HTMLTextAreaElement>("Extracted text (editable)");
    expect(text.value).toBe(PREVIEW_TEXT);
    const hint = within(preview).getByText(/covers characters/);
    expect(hint.textContent).toContain(`page 1 covers characters 1–${String(PAGE_ONE.length)}`);
    expect(hint.textContent).toContain(
      `page 2 covers characters ${String(PAGE_ONE.length + 2)}–${String(PREVIEW_TEXT.length)}`,
    );
    expect(hint.textContent).toContain("Extracted by pypdf 7.2.0");
    expect(onConfirmPreview).not.toHaveBeenCalled();
    // The asynchronous state is announced through the polite region, not by an assertive alert.
    expect(
      screen.getByText("The PDF was read. Check the extracted text in the preview, then save it."),
    ).toBeDefined();

    // Act
    fireEvent.click(within(preview).getByRole("button", { name: "Save this text" }));

    // Assert: one confirmation, carrying the text and the provenance the server compares.
    expect(onConfirmPreview).toHaveBeenCalledTimes(1);
    expect(onConfirmPreview.mock.calls[0]?.[0]).toEqual({
      text: PREVIEW_TEXT,
      contentHash: SYNTHETIC_PREVIEW.contentHash,
      pageCount: 2,
      parser: "pypdf 7.2.0",
      pages: SYNTHETIC_PREVIEW.pages,
    });
  });

  it("drops the page hint once the text is edited and confirms the edited text", () => {
    // Arrange
    const harness = renderIntake();
    fillJobUrl();
    fillExperience();
    submit();
    harness.rerender({ experienceResult: { status: "preview", preview: SYNTHETIC_PREVIEW } });
    const preview = screen.getByRole("region", { name: "Preview of the extracted text" });
    const text = within(preview).getByLabelText<HTMLTextAreaElement>("Extracted text (editable)");

    // Act
    fireEvent.change(text, { target: { value: `${PREVIEW_TEXT} (edited by hand)` } });

    // Assert: the locator hint is gone and the reason is stated in words, not only in colour.
    expect(within(preview).queryByText(/covers characters/)).toBeNull();
    expect(
      within(preview).getByText(
        "You have edited the text, so the page hints no longer apply and will not be saved with it.",
      ),
    ).toBeDefined();

    // Act
    fireEvent.click(within(preview).getByRole("button", { name: "Save this text" }));

    // Assert: the edit is what is confirmed, with the preview hash the server compares against.
    expect(onConfirmPreview.mock.calls[0]?.[0]?.text).toBe(`${PREVIEW_TEXT} (edited by hand)`);
    expect(onConfirmPreview.mock.calls[0]?.[0]?.contentHash).toBe(SYNTHETIC_PREVIEW.contentHash);
  });

  it("refuses to confirm an empty preview text", () => {
    // Arrange
    const harness = renderIntake();
    fillJobUrl();
    fillExperience();
    submit();
    harness.rerender({ experienceResult: { status: "preview", preview: SYNTHETIC_PREVIEW } });
    const preview = screen.getByRole("region", { name: "Preview of the extracted text" });
    const text = within(preview).getByLabelText<HTMLTextAreaElement>("Extracted text (editable)");

    // Act
    fireEvent.change(text, { target: { value: "   " } });

    // Assert: the disabled confirmation explains itself and reports nothing.
    const confirm = within(preview).getByRole<HTMLButtonElement>("button", {
      name: "Save this text",
    });
    expect(confirm.disabled).toBe(true);
    expect(within(preview).getByText(/Add the text you want to save/)).toBeDefined();
    fireEvent.click(confirm);
    expect(onConfirmPreview).not.toHaveBeenCalled();
  });

  it("cancels the preview without touching the chosen file or the other text", () => {
    // Arrange
    const harness = renderIntake();
    fireEvent.click(screen.getByRole("radio", { name: "From a PDF" }));
    fireEvent.change(screen.getByLabelText("Experience PDF"), {
      target: { files: [syntheticPdf()] },
    });
    fillJobUrl();
    submit();
    harness.rerender({ experienceResult: { status: "preview", preview: SYNTHETIC_PREVIEW } });
    const preview = screen.getByRole("region", { name: "Preview of the extracted text" });
    fireEvent.change(within(preview).getByLabelText("Extracted text (editable)"), {
      target: { value: "Edited, then cancelled." },
    });

    // Act
    fireEvent.click(within(preview).getByRole("button", { name: "Cancel preview" }));

    // Assert: cancelling reports only itself; no text was confirmed.
    expect(onCancelPreview).toHaveBeenCalledTimes(1);
    expect(onConfirmPreview).not.toHaveBeenCalled();

    // Act: the page discards the preview, as I1.26 will.
    harness.rerender({ experienceResult: null });

    // Assert: the file and the job address are exactly as they were.
    expect(screen.queryByRole("region", { name: "Preview of the extracted text" })).toBeNull();
    expect(screen.getByLabelText<HTMLInputElement>("Experience PDF").files?.[0]?.name).toBe(
      "synthetic-profile.pdf",
    );
    expect(screen.getByLabelText<HTMLInputElement>("Job URL").value).toBe(SYNTHETIC_JOB_URL);
  });

  it("renders service text and the preview excerpt as escaped text, never as markup", () => {
    // Arrange
    const harness = renderIntake();
    fillJobUrl();
    fillExperience();
    submit();

    // Act
    harness.rerender({
      jobResult: { status: "accepted", title: `Synthetic role ${MARKUP}` },
      experienceResult: {
        status: "preview",
        preview: { ...SYNTHETIC_PREVIEW, text: `${MARKUP}\nFixture line` },
      },
    });

    // Assert: the title is text in a leaf paragraph, not parsed HTML.
    const accepted = screen.getByText(/^Saved as a private job source titled/);
    expect(accepted.childElementCount).toBe(0);
    expect(accepted.textContent).toContain(MARKUP);
    expect(harness.container.querySelector("img")).toBeNull();
    expect(harness.container.querySelector("script")).toBeNull();
    expect(harness.container.innerHTML).not.toContain("<img");
    expect(harness.container.innerHTML).toContain("&lt;img");

    // Assert: the excerpt is a text area value, so no HTML parser is involved at all.
    expect(
      screen.getByLabelText<HTMLTextAreaElement>("Extracted text (editable)").value,
    ).toBe(`${MARKUP}\nFixture line`);
  });

  it("announces the in-flight state politely and refuses a second submit", () => {
    // Arrange
    const harness = renderIntake();
    fillJobUrl();
    fillExperience();
    submit();
    onSubmit.mockClear();

    // Act
    harness.rerender({
      jobResult: { status: "pending" },
      experienceResult: { status: "pending" },
    });

    // Assert: two polite, atomic live regions hold the waiting sentences.
    const liveRegions = harness.container.querySelectorAll('[aria-live="polite"]');
    expect(liveRegions).toHaveLength(2);
    for (const region of liveRegions) {
      expect(region.getAttribute("aria-atomic")).toBe("true");
    }
    expect(screen.getByText("Checking the job input…")).toBeDefined();
    expect(screen.getByText("Reading the experience input…")).toBeDefined();

    // Assert: the form is busy and the submit cannot be repeated while a request is open.
    expect(harness.container.querySelector("form")?.getAttribute("aria-busy")).toBe("true");
    const button = screen.getByRole<HTMLButtonElement>("button", { name: "Save these inputs" });
    expect(button.disabled).toBe(true);
    fireEvent.click(button);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("keeps every draft out of browser storage and resets it for another actor", () => {
    // Arrange
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    const harness = renderIntake();
    fillJobUrl();
    fillExperience();
    fireEvent.click(screen.getByRole("radio", { name: "By pasting the advert text" }));
    fireEvent.change(screen.getByLabelText("Job advert text"), {
      target: { value: SYNTHETIC_JOB_TEXT },
    });

    // Act
    submit();

    // Assert: the draft is reported and nothing was written anywhere persistent.
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(setItem).not.toHaveBeenCalled();
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
    expect(document.cookie).toBe("");
    expect(window.location.search).toBe("");

    // Act: the next actor's draft arrives as a new owner, which remounts the form.
    harness.rerender({ draftOwner: ACTOR_TWO });

    // Assert: every value, mode and selection is the empty default again.
    expect(screen.getByLabelText<HTMLInputElement>("Job URL").value).toBe("");
    expect(screen.getByLabelText<HTMLTextAreaElement>("Job advert text").value).toBe("");
    expect(screen.getByLabelText<HTMLTextAreaElement>("Experience text").value).toBe("");
    expect(screen.getByRole("textbox", { name: "Job URL" })).toBeDefined();
    expect(screen.queryByRole("textbox", { name: "Job advert text" })).toBeNull();
    expect(screen.getByRole<HTMLInputElement>("radio", { name: "From a job URL" }).checked).toBe(
      true,
    );
  });

  it("starts a fresh draft and no result for an actor whose form mounts again", () => {
    // Arrange
    const harness = renderIntake();
    fillJobUrl();
    fillExperience();
    submit();
    harness.unmount();
    onSubmit.mockClear();

    // Act
    const next = renderIntake({ draftOwner: ACTOR_TWO });

    // Assert: a remount carries nothing over, because nothing was ever stored.
    expect(screen.getByLabelText<HTMLInputElement>("Job URL").value).toBe("");
    expect(screen.getByLabelText<HTMLTextAreaElement>("Experience text").value).toBe("");
    expect(next.container.textContent).not.toContain(SYNTHETIC_JOB_URL);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("confirms a saved source once and never replays the emphasis on a re-render", () => {
    // Arrange: a complete draft, submitted, with the caret left in the experience control.
    const harness = renderIntake();
    fillJobUrl();
    fillExperience();
    submit();
    const experience = screen.getByLabelText<HTMLTextAreaElement>("Experience text");
    experience.focus();

    // Act: the accepted job answer arrives.
    harness.rerender({ jobResult: { status: "accepted", title: "Synthetic role" } });

    // Assert: the sentence is present immediately as one text node in the polite region, so
    // nothing about reading, focusing or acting on it waits for the animation.
    const confirmation = screen.getByText(/^Saved as a private job source titled/);
    expect(confirmation.tagName).toBe("P");
    expect(confirmation.childElementCount).toBe(0);
    expect(confirmation.closest('[aria-live="polite"]')).not.toBeNull();
    expect(document.activeElement).toBe(experience);
    const save = screen.getByRole<HTMLButtonElement>("button", { name: "Save these inputs" });
    expect(save.disabled).toBe(false);

    // Assert: the line carries the emphasis class as well as the ordinary status style.
    expect(classesOf(confirmation)).toContain(styles.status);
    expect(classesOf(confirmation)).toContain(styles.statusSaved);

    // Act: the page re-renders with an equal answer, as it does after any unrelated change.
    harness.rerender({ jobResult: { status: "accepted", title: "Synthetic role" } });

    // Assert: the same element, so the one-shot animation is not restarted.
    expect(screen.getByText(/^Saved as a private job source titled/)).toBe(confirmation);

    // Act: a different save version arrives.
    harness.rerender({ jobResult: { status: "accepted", title: "Synthetic role, revised" } });

    // Assert: the old confirmation is gone and the new one is a new element, emphasised once.
    expect(screen.queryByText(/Synthetic role”/)).toBeNull();
    const replacement = screen.getByText(/^Saved as a private job source titled/);
    expect(replacement).not.toBe(confirmation);
    expect(replacement.textContent).toContain("Synthetic role, revised");
    expect(classesOf(replacement)).toContain(styles.statusSaved);
  });

  it("clears a saved confirmation on a new submission and never emphasises a refusal", () => {
    // Arrange: both halves saved, with both confirmations emphasised.
    const harness = renderIntake();
    fillJobUrl();
    fillExperience();
    submit();
    harness.rerender({
      jobResult: { status: "accepted", title: "Synthetic role" },
      experienceResult: { status: "accepted", title: "Synthetic experience" },
    });
    expect(classesOf(screen.getByText(/^Saved as a private job source titled/))).toContain(
      styles.statusSaved,
    );
    expect(classesOf(screen.getByText(/^Saved as a private experience source titled/))).toContain(
      styles.statusSaved,
    );

    // Act: a new submission, whose answers are in flight.
    harness.rerender({ jobResult: { status: "pending" }, experienceResult: { status: "pending" } });

    // Assert: no confirmation lingers, and the waiting sentences are not emphasised.
    expect(screen.queryByText(/source titled/)).toBeNull();
    expect(document.querySelectorAll(`.${String(styles.statusSaved)}`)).toHaveLength(0);
    expect(classesOf(screen.getByText("Checking the job input…"))).not.toContain(
      styles.statusSaved,
    );

    // Act: the job is refused while the experience is accepted again.
    harness.rerender({
      jobResult: {
        status: "rejected",
        reason: "blocked",
        message: "The synthetic page could not be reached.",
      },
      experienceResult: { status: "accepted", title: "Synthetic experience" },
    });

    // Assert: the error is immediate and static, with no emphasis on or inside the alert.
    const refusal = screen.getByRole("alert");
    expect(within(refusal).getByText("The job URL could not be read yet")).toBeDefined();
    expect(classesOf(refusal)).not.toContain(styles.statusSaved);
    expect(refusal.querySelector(`.${String(styles.statusSaved)}`)).toBeNull();
    expect(within(refusal).queryByText(/source titled/)).toBeNull();

    // Assert: the refusal replaced the job's line, so the accepted experience is the only
    // confirmation on screen and the refusal did not inherit its emphasis.
    expect(document.querySelectorAll(`.${String(styles.statusSaved)}`)).toHaveLength(1);
    expect(classesOf(screen.getByText(/^Saved as a private experience source titled/))).toContain(
      styles.statusSaved,
    );
  });

  it("keeps the saved confirmation's motion inside the no-preference query", async () => {
    // Arrange
    const css = await readStylesheet();

    // Assert: the stylesheet was found, so the rules below are the shipped ones.
    expect(css).not.toBeNull();
    const text = withoutComments(css ?? "");
    const motionIndex = text.indexOf("@media (prefers-reduced-motion: no-preference)");
    expect(motionIndex).toBeGreaterThan(-1);

    // Assert: every animation and transition sits inside that query, which is what makes a
    // reduced-motion preference immediate and static rather than merely shorter.
    for (const match of text.matchAll(/animation:|transition:/gu)) {
      expect(match.index ?? 0).toBeGreaterThan(motionIndex);
    }

    // Assert: the emphasis class is declared once, inside the motion query, and animates once.
    expect((text.match(/\.statusSaved/gu) ?? []).length).toBe(1);
    const emphasis = blocksOf(text).find((entry) => entry.selector === ".statusSaved");
    expect(emphasis?.index ?? 0).toBeGreaterThan(motionIndex);
    expect(emphasis?.body).toContain("animation: saved-confirmation");
    expect(emphasis?.body).not.toContain("infinite");
    expect(emphasis?.body).not.toContain("alternate");

    // Assert: the flash moves a background and a lift only, so the sentence is never hidden or
    // delayed, and it settles back onto the plain status line.
    const keyframes = keyframesBody(text, "saved-confirmation");
    expect(keyframes).not.toBeNull();
    const frames = blocksOf(keyframes ?? "");
    expect(frames).toHaveLength(2);
    for (const frame of frames) {
      expect(frame.body).not.toMatch(/opacity|display|visibility/u);
    }
    expect(frames[0]?.body).toContain("background-color");
    expect(frames[1]?.body).toContain("background-color: transparent");
  });
});
