/**
 * Job and candidate intake controls: both input modes of each, their errors and their results.
 *
 * This module is the presentational half of the intake step (PRD US-02, US-03; S2-02). It is built
 * against typed fixture props that mirror the I1.17/I1.19 service documents — an accepted snapshot,
 * a refusal that a retry may change, a refusal that only pasted text can resolve, and a PDF preview
 * — so the page that owns the requests can substitute the generated client there without touching a
 * control. Nothing here fetches, uploads or stores: `onSubmit` reports the draft, and the page
 * decides what to send and which idempotency key to use (I1.26).
 *
 * The rules the controls guarantee are the acceptance criteria of I1.20:
 *
 * **Nothing is cleared implicitly.** Every control stays mounted, so switching a mode hides a value
 * instead of discarding it, and a refusal never rewrites what the learner typed. The paste fallback
 * a refused URL or PDF needs is a visible, labelled action that moves focus to the alternative.
 *
 * **A draft belongs to one actor and to this component.** All values live in `useState`; no
 * `localStorage`, `sessionStorage`, cookie or URL parameter is read or written, and the exported
 * wrapper keys the draft on `draftOwner`, so a change of actor remounts the form and leaves nothing
 * behind.
 *
 * **Service text is text.** A refusal message, an accepted title and the extracted preview excerpt
 * are rendered as React text nodes or as a text area's value; no `dangerouslySetInnerHTML`, no HTML
 * parser and no Markdown renderer is involved (ADR-006).
 *
 * **Every state is reachable and named.** Controls carry visible labels and hints, errors are tied
 * to their control with `aria-describedby` and `aria-invalid`, several failures produce one summary
 * that receives focus and links to each field, refusals are `role="alert"`, and the asynchronous
 * states are announced through a polite live region.
 *
 * **A saved confirmation is a sentence first and an animation second.** An accepted answer renders
 * its status line in the same commit as any other answer, inside the polite live region, so nothing
 * about reading it, tabbing away from it or acting on it is delayed. The stylesheet adds one short
 * flash behind that line, and only under `prefers-reduced-motion: no-preference`; with reduced
 * motion the line is the ordinary status text and the state change is immediate and static. The line
 * is keyed by the accepted save it reports, so a different save replaces the element instead of
 * restyling it: the motion plays once for that save and is never replayed by an unrelated render. A
 * refusal renders its own alert and no status line at all, so no emphasis can run over an error.
 */

import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { FormEvent, JSX } from "react";
import { PdfPreview } from "./PdfPreview";
import type { PdfPreviewDocument, PreviewConfirmation } from "./PdfPreview";
import styles from "./IntakeFields.module.css";

/**
 * Closed set of reasons a job locator produces no text, mirroring I1.17's `AcquisitionRefusal`.
 *
 * The vocabulary is copied rather than imported because the generated client does not publish the
 * intake documents until I1.23. Keeping the members identical is the point: I1.26 can map a server
 * refusal onto this type without a translation table, and a member the server stops reporting fails
 * this module's exhaustive label record instead of rendering an empty line.
 */
export type JobRefusal =
  | "unknown_locator"
  | "unsupported_locator"
  | "unsafe_destination"
  | "blocked"
  | "oversize";

/**
 * Closed set of reasons a private PDF produces no preview, mirroring I1.09's `PreviewRefusal`.
 *
 * As with `JobRefusal`, the members are the server's own so the learner-facing explanation is
 * derived from what the port actually refused rather than from a second policy.
 */
export type PdfRefusal =
  | "wrong_media_type"
  | "bad_signature"
  | "oversize"
  | "malicious"
  | "scan_unavailable"
  | "timeout"
  | "active_content"
  | "encrypted"
  | "malformed"
  | "image_only";

/** How the job is supplied: a locator the service resolves, or the advert text pasted in. */
export type JobMode = "url" | "paste";

/** How the candidate's experience is supplied: pasted text, or a private PDF. */
export type ExperienceMode = "text" | "pdf";

/** One complete job draft, discriminated by the mode it was entered in. */
export type JobDraft = { readonly mode: "url"; readonly url: string } | {
  readonly mode: "paste";
  readonly text: string;
};

/** One complete experience draft, discriminated by the mode it was entered in. */
export type ExperienceDraft =
  | { readonly mode: "text"; readonly text: string }
  | { readonly mode: "pdf"; readonly file: File };

/** What one submit reports: the values exactly as the learner entered them, nothing derived. */
export type IntakeDraft = {
  /** The job input, in the mode the learner chose. */
  readonly job: JobDraft;
  /** The experience input, in the mode the learner chose. */
  readonly experience: ExperienceDraft;
};

/**
 * What the job half of the service reported, as one closed set of fixture outcomes.
 *
 * `accepted` and `preview` are successes, `rejected` and `needs_paste` are the two refusals the
 * backend distinguishes. `rejected` is transient — the port marked it retryable, so the learner may
 * send the same input again — while `needs_paste` is deterministic and only pasted text can
 * proceed. Both keep everything already typed, which is why the difference is a status and not a
 * clearing rule.
 */
export type JobIntakeResult =
  | { readonly status: "pending" }
  | { readonly status: "accepted"; readonly title: string }
  | { readonly status: "rejected"; readonly reason: JobRefusal; readonly message: string }
  | { readonly status: "needs_paste"; readonly reason: JobRefusal; readonly message: string };

/**
 * What the experience half of the service reported, as one closed set of fixture outcomes.
 *
 * `preview` is the only additional member the PDF path needs: it carries the editable extraction
 * and nothing saved. Its `text` is not a snapshot, so the controls render a preview rather than an
 * accepted result until the learner confirms it.
 */
export type ExperienceIntakeResult =
  | { readonly status: "pending" }
  | { readonly status: "accepted"; readonly title: string }
  | { readonly status: "preview"; readonly preview: PdfPreviewDocument }
  | { readonly status: "rejected"; readonly reason: PdfRefusal; readonly message: string }
  | { readonly status: "needs_paste"; readonly reason: PdfRefusal; readonly message: string };

/** Props of the intake controls. */
export type IntakeFieldsProps = {
  /**
   * Identifier of the learner whose draft this is.
   *
   * It is not displayed. A different value starts an empty draft, because a form that kept one
   * actor's text and showed it to the next would be the leak this control has to prevent.
   */
  draftOwner: string;
  /** Fixture answer for the job input, or `null` before anything was sent. */
  jobResult: JobIntakeResult | null;
  /** Fixture answer for the experience input, or `null` before anything was sent. */
  experienceResult: ExperienceIntakeResult | null;
  /** Reports the complete draft; the page owns the request, its idempotency key and its answers. */
  onSubmit(draft: IntakeDraft): void;
  /** Reports the text and preview provenance of an explicit preview confirmation. */
  onConfirmPreview(confirmation: PreviewConfirmation): void;
  /** Discards the preview and nothing else. */
  onCancelPreview(): void;
};

/** The controls one draft form holds, in the shape the fields read and write. */
type IntakeValues = {
  /** Chosen job mode. */
  jobMode: JobMode;
  /** Job locator as typed, kept while another mode is active. */
  jobUrl: string;
  /** Pasted job advert as typed, kept while another mode is active. */
  jobText: string;
  /** Chosen experience mode. */
  experienceMode: ExperienceMode;
  /** Pasted experience as typed, kept while another mode is active. */
  experienceText: string;
  /** Chosen PDF, or `null` before one is picked; a File is local and never serialised here. */
  experienceFile: File | null;
};

/** The empty draft one actor starts from. */
const EMPTY_DRAFT: IntakeValues = {
  jobMode: "url",
  jobUrl: "",
  jobText: "",
  experienceMode: "text",
  experienceText: "",
  experienceFile: null,
};

/** Every control a completeness check can report, in the order the summary lists them. */
const INTAKE_CONTROLS = ["jobUrl", "jobText", "experienceText", "experienceFile"] as const;

/** One control that a completeness check can report. */
type IntakeControl = (typeof INTAKE_CONTROLS)[number];

/** The message of each control that is missing a value; empty when the draft is complete. */
type IntakeErrors = Partial<Record<IntakeControl, string>>;

/** Visible name of each control, used by the error summary's links. */
const CONTROL_LABELS: Readonly<Record<IntakeControl, string>> = {
  jobUrl: "Job URL",
  jobText: "Job advert text",
  experienceText: "Experience text",
  experienceFile: "Experience PDF",
};

/** Short learner-facing label for each closed job refusal reason. */
const JOB_REFUSAL_LABELS: Readonly<Record<JobRefusal, string>> = {
  unknown_locator: "This build has no copy of that page.",
  unsupported_locator: "The address is not an https web address.",
  unsafe_destination: "The address is not a public web page.",
  blocked: "The page could not be reached.",
  oversize: "The page is too large to use.",
};

/** Short learner-facing label for each closed PDF refusal reason. */
const PDF_REFUSAL_LABELS: Readonly<Record<PdfRefusal, string>> = {
  wrong_media_type: "The file is not a PDF.",
  bad_signature: "The file does not look like a PDF.",
  oversize: "The file is larger than the PDF limit.",
  malicious: "The upload scan rejected this file.",
  scan_unavailable: "The file could not be scanned.",
  timeout: "Reading the PDF took too long.",
  active_content: "The PDF contains active content.",
  encrypted: "The PDF is encrypted.",
  malformed: "The PDF could not be read.",
  image_only: "The PDF has no text to extract, as a scanned document does.",
};

/**
 * Builds an `aria-describedby` value from the ids that are rendered for one control.
 * @param ids Identifiers of the hint and error elements that exist for the control.
 * @returns The space-separated attribute value, or `undefined` when nothing describes it.
 */
function describedBy(ids: readonly (string | undefined)[]): string | undefined {
  const present = ids.filter((id): id is string => id !== undefined);
  return present.length === 0 ? undefined : present.join(" ");
}

/**
 * Renders one control's message when validation is being shown and the control is incomplete.
 * @param id Identifier of the message element, referenced by the control's `aria-describedby`.
 * @param message Message for the control, or `undefined` when it is complete.
 * @returns The message paragraph, or `null`.
 */
function errorText(id: string, message: string | undefined): JSX.Element | null {
  if (message === undefined) {
    return null;
  }
  return (
    <p className={styles.error} id={id}>
      {message}
    </p>
  );
}

/**
 * Reports which controls are missing a value.
 *
 * The check is completeness only. Scheme, media type, signature, size, scan verdict, page count and
 * parse time are the server's gates (I1.09, I1.17, I1.19), so this function never restates one: an
 * input the service refuses arrives as a result and keeps everything the learner typed, which is
 * exactly the fallback the acceptance criteria ask for. Blankness is judged on trimmed text but the
 * reported value is never trimmed, because rewriting a learner's text is not this form's job.
 * @param values Current draft values.
 * @returns One message per incomplete control, in `INTAKE_CONTROLS` order when read that way.
 */
function validateIntake(values: IntakeValues): IntakeErrors {
  const errors: IntakeErrors = {};
  if (values.jobMode === "url") {
    if (values.jobUrl.trim() === "") {
      errors.jobUrl = "Enter the job URL, or choose to paste the advert text instead.";
    }
  } else if (values.jobText.trim() === "") {
    errors.jobText = "Paste the job advert text, or choose the job URL instead.";
  }
  if (values.experienceMode === "text") {
    if (values.experienceText.trim() === "") {
      errors.experienceText = "Paste your experience, or choose a PDF instead.";
    }
  } else if (values.experienceFile === null) {
    errors.experienceFile = "Choose a PDF file, or paste your experience text instead.";
  }
  return errors;
}

/**
 * Builds the complete draft one submit reports.
 *
 * The function is the typed twin of `validateIntake`: it returns `null` for exactly the cases the
 * check reports, so a caller that validates first can never assemble a half-filled draft, and a
 * future change to one of the two functions fails a test instead of sending an empty value.
 * @param values Current draft values.
 * @returns The draft, or `null` when a control the chosen modes need is still empty.
 */
function draftFrom(values: IntakeValues): IntakeDraft | null {
  let job: JobDraft;
  if (values.jobMode === "url") {
    if (values.jobUrl.trim() === "") {
      return null;
    }
    job = { mode: "url", url: values.jobUrl };
  } else {
    if (values.jobText.trim() === "") {
      return null;
    }
    job = { mode: "paste", text: values.jobText };
  }

  let experience: ExperienceDraft;
  if (values.experienceMode === "text") {
    if (values.experienceText.trim() === "") {
      return null;
    }
    experience = { mode: "text", text: values.experienceText };
  } else {
    if (values.experienceFile === null) {
      return null;
    }
    experience = { mode: "pdf", file: values.experienceFile };
  }

  return { job, experience };
}

/**
 * Builds a content fingerprint of one service result.
 *
 * The fingerprint, not the object identity, decides whether the learner has already dismissed a
 * refusal: a page that rebuilds an equal result on every render must not resurrect a panel the
 * learner closed, and a genuinely new answer must appear even when the page reuses an object.
 * @param result Fixture result to fingerprint, or `null` before anything was sent.
 * @returns A stable string, empty for no result.
 */
function resultFingerprint(
  result: JobIntakeResult | ExperienceIntakeResult | null,
): string {
  if (result === null) {
    return "";
  }
  switch (result.status) {
    case "pending":
      return "pending";
    case "accepted":
      return `accepted:${result.title}`;
    case "preview":
      return `preview:${result.preview.contentHash}`;
    case "rejected":
      return `rejected:${result.reason}:${result.message}`;
    case "needs_paste":
      return `needs_paste:${result.reason}:${result.message}`;
  }
}

/** The facts a refusal panel renders, narrowed from either result union. */
type RefusalPanel = {
  /** Whether sending the same input again may succeed; a deterministic refusal offers no retry. */
  readonly retryable: boolean;
  /** Short label of the closed refusal reason. */
  readonly reasonLabel: string;
  /** Safe message the service reported, rendered as text. */
  readonly message: string;
};

/**
 * Narrows one job result to the refusal panel, or to nothing.
 * @param result Job result being rendered.
 * @returns The panel facts for a refusal, otherwise `null`.
 */
function jobRefusalPanel(result: JobIntakeResult): RefusalPanel | null {
  if (result.status !== "rejected" && result.status !== "needs_paste") {
    return null;
  }
  return {
    retryable: result.status === "rejected",
    reasonLabel: JOB_REFUSAL_LABELS[result.reason],
    message: result.message,
  };
}

/**
 * Narrows one experience result to the refusal panel, or to nothing.
 * @param result Experience result being rendered.
 * @returns The panel facts for a refusal, otherwise `null`.
 */
function experienceRefusalPanel(result: ExperienceIntakeResult): RefusalPanel | null {
  if (result.status !== "rejected" && result.status !== "needs_paste") {
    return null;
  }
  return {
    retryable: result.status === "rejected",
    reasonLabel: PDF_REFUSAL_LABELS[result.reason],
    message: result.message,
  };
}

/**
 * Describes the job status line, or hides it when the refusal panel speaks instead.
 *
 * The line is the polite live region's content, so it stays short: a sentence the reader hears as
 * the answer arrives, with the saved title as escaped text rather than as markup.
 * @param result Visible job result, or `null`.
 * @returns One sentence, or `null` when there is nothing to announce.
 */
function jobStatusText(result: JobIntakeResult | null): string | null {
  if (result === null) {
    return null;
  }
  switch (result.status) {
    case "pending":
      return "Checking the job input…";
    case "accepted":
      return `Saved as a private job source titled “${result.title}”.`;
    case "rejected":
    case "needs_paste":
      // The alert panel below the line carries the refusal, so repeating it would announce twice.
      return null;
  }
}

/**
 * Describes the experience status line, including the asynchronous preview state.
 * @param result Visible experience result, or `null`.
 * @returns One sentence, or `null` when there is nothing to announce.
 */
function experienceStatusText(result: ExperienceIntakeResult | null): string | null {
  if (result === null) {
    return null;
  }
  switch (result.status) {
    case "pending":
      return "Reading the experience input…";
    case "accepted":
      return `Saved as a private experience source titled “${result.title}”.`;
    case "preview":
      return "The PDF was read. Check the extracted text in the preview, then save it.";
    case "rejected":
    case "needs_paste":
      return null;
  }
}

/**
 * Builds the class list of one status line, adding the saved confirmation's one-shot emphasis.
 *
 * The emphasis class exists only inside the `prefers-reduced-motion: no-preference` query in the
 * stylesheet, so a reduced-motion reader gets exactly the ordinary `.status` line. It is added for
 * an accepted save and for nothing else: the pending and preview sentences are waiting text, and a
 * refusal renders a panel instead of a status line.
 * @param saved Whether the visible result is an accepted save.
 * @returns The space-separated class names of the status paragraph.
 */
function statusClassName(saved: boolean): string {
  return [styles.status, saved ? styles.statusSaved : undefined]
    .filter((name): name is string => name !== undefined)
    .join(" ");
}

/** What one focus request moves to: the error summary, or one control by name. */
type FocusTarget = "summary" | IntakeControl;

/** One pending focus request; the nonce is what re-runs the effect for a repeated target. */
type FocusRequest = {
  /** Where focus should go after the commit. */
  readonly target: FocusTarget;
  /** Monotonic counter, so two requests for the same target both run. */
  readonly nonce: number;
};

/**
 * The job and candidate intake controls.
 *
 * The exported component is a thin wrapper so that a change of actor is a remount: React discards
 * the inner form's state when its key changes, which is a stronger guarantee than resetting fields
 * one by one and cannot forget a value, a file selection or an error.
 * @param props Draft owner, fixture results and the callbacks the page owns.
 * @returns The named intake section with its draft form.
 */
export function IntakeFields({ draftOwner, ...draftProps }: IntakeFieldsProps): JSX.Element {
  return <IntakeDraftFields key={draftOwner} {...draftProps} />;
}

/**
 * The draft form behind `IntakeFields`.
 *
 * Both modes of each group stay mounted and the inactive one is hidden, so switching mode never
 * discards a value or a browser file selection. The submit button is the only submit: it validates
 * every control and either focuses a summary of everything that is missing or reports the draft.
 * @param props Fixture results and the callbacks the page owns.
 * @returns The form, its result panels and the PDF preview when one is open.
 */
function IntakeDraftFields({
  jobResult,
  experienceResult,
  onSubmit,
  onConfirmPreview,
  onCancelPreview,
}: Omit<IntakeFieldsProps, "draftOwner">): JSX.Element {
  const [values, setValues] = useState<IntakeValues>(EMPTY_DRAFT);
  const [showErrors, setShowErrors] = useState(false);
  const [dismissed, setDismissed] = useState<{ job: string; experience: string }>({
    job: "",
    experience: "",
  });
  const [focusRequest, setFocusRequest] = useState<FocusRequest | null>(null);

  const prefix = useId();
  const titleId = `${prefix}-title`;
  const ids: Readonly<Record<IntakeControl, string>> = {
    jobUrl: `${prefix}-job-url`,
    jobText: `${prefix}-job-text`,
    experienceText: `${prefix}-experience-text`,
    experienceFile: `${prefix}-experience-file`,
  };
  const jobModeName = `${prefix}-job-mode`;
  const jobModeUrlId = `${prefix}-job-mode-url`;
  const jobModePasteId = `${prefix}-job-mode-paste`;
  const jobUrlHintId = `${prefix}-job-url-hint`;
  const jobTextHintId = `${prefix}-job-text-hint`;
  const experienceModeName = `${prefix}-experience-mode`;
  const experienceModeTextId = `${prefix}-experience-mode-text`;
  const experienceModePdfId = `${prefix}-experience-mode-pdf`;
  const experienceTextHintId = `${prefix}-experience-text-hint`;
  const experienceFileHintId = `${prefix}-experience-file-hint`;

  const summaryRef = useRef<HTMLDivElement>(null);
  const jobUrlRef = useRef<HTMLInputElement>(null);
  const jobTextRef = useRef<HTMLTextAreaElement>(null);
  const experienceTextRef = useRef<HTMLTextAreaElement>(null);
  const experienceFileRef = useRef<HTMLInputElement>(null);

  /**
   * Asks for focus after the next commit.
   *
   * The paste fallback focuses a control that is still hidden at click time, and a refused submit
   * focuses a summary that does not exist yet, so the request is applied by an effect after the
   * element is rendered rather than by the handler that caused it.
   * @param target Summary or the control that receives focus.
   */
  const requestFocus = useCallback((target: FocusTarget): void => {
    setFocusRequest((previous) => ({ target, nonce: (previous?.nonce ?? 0) + 1 }));
  }, []);

  // Focus is applied only for a new request (the nonce is a dependency), so an ordinary re-render
  // never steals focus from wherever the learner has put it.
  useEffect(() => {
    if (focusRequest === null) {
      return;
    }
    switch (focusRequest.target) {
      case "summary":
        summaryRef.current?.focus();
        return;
      case "jobUrl":
        jobUrlRef.current?.focus();
        return;
      case "jobText":
        jobTextRef.current?.focus();
        return;
      case "experienceText":
        experienceTextRef.current?.focus();
        return;
      case "experienceFile":
        experienceFileRef.current?.focus();
        return;
    }
  }, [focusRequest]);

  const errors = validateIntake(values);
  const visibleErrors = showErrors ? errors : {};

  const entries = INTAKE_CONTROLS.flatMap((control) => {
    const message = visibleErrors[control];
    return message === undefined ? [] : [{ control, message }];
  });

  const busy = jobResult?.status === "pending" || experienceResult?.status === "pending";

  const jobFingerprint = resultFingerprint(jobResult);
  const experienceFingerprint = resultFingerprint(experienceResult);
  const visibleJobResult =
    jobFingerprint !== "" && jobFingerprint !== dismissed.job ? jobResult : null;
  const visibleExperienceResult =
    experienceFingerprint !== "" && experienceFingerprint !== dismissed.experience
      ? experienceResult
      : null;

  const jobStatus = jobStatusText(visibleJobResult);
  const experienceStatus = experienceStatusText(visibleExperienceResult);
  const jobSaved = visibleJobResult?.status === "accepted";
  const experienceSaved = visibleExperienceResult?.status === "accepted";
  const jobPanel = visibleJobResult === null ? null : jobRefusalPanel(visibleJobResult);
  const experiencePanel =
    visibleExperienceResult === null ? null : experienceRefusalPanel(visibleExperienceResult);
  const preview =
    visibleExperienceResult !== null && visibleExperienceResult.status === "preview"
      ? visibleExperienceResult.preview
      : null;

  /**
   * Applies a change to the draft.
   *
   * No handler clears another value: a mode change only changes the mode, and a refusal only hides
   * the control the learner left.
   * @param update Values to replace, keyed by field.
   */
  const changeValues = useCallback((update: Partial<IntakeValues>): void => {
    setValues((previous) => ({ ...previous, ...update }));
  }, []);

  /**
   * Validates every control and either reports the draft or focuses the summary.
   *
   * A retry uses this same path, so the button can never send a draft the form itself would refuse,
   * and dismissing a refusal is undone by the next attempt: an answer the learner asked for again
   * must be shown even when it repeats the previous one word for word.
   */
  const submit = useCallback((): void => {
    setShowErrors(true);
    const missing = validateIntake(values);
    if (INTAKE_CONTROLS.some((control) => missing[control] !== undefined)) {
      requestFocus("summary");
      return;
    }
    const draft = draftFrom(values);
    if (draft === null) {
      // Unreachable while the checks above agree with `draftFrom`; keeping it means a later edit to
      // one of the two rules cannot post a half-filled draft.
      requestFocus("summary");
      return;
    }
    setDismissed({ job: "", experience: "" });
    onSubmit(draft);
  }, [onSubmit, requestFocus, values]);

  /**
   * Submits the draft from the form, after refusing the browser's own validation bubble.
   * @param event Submission of the intake form.
   */
  const handleSubmit = (event: FormEvent<HTMLFormElement>): void => {
    event.preventDefault();
    submit();
  };

  /**
   * Switches the job to pasted text after a refused locator and hides that refusal.
   *
   * The address stays in the hidden URL field, so switching back is a single radio choice and no
   * value has to be retyped.
   */
  const useJobPasteFallback = (): void => {
    setDismissed((previous) => ({ ...previous, job: jobFingerprint }));
    // The alternative starts clean: an error for a text the learner has not typed yet would be a
    // scold, not guidance, so validation is shown again on the next submit.
    setShowErrors(false);
    changeValues({ jobMode: "paste" });
    requestFocus("jobText");
  };

  /**
   * Switches the experience to pasted text after a refused PDF and hides that refusal.
   *
   * The chosen file is kept in the draft and in the hidden file control, so returning to the PDF
   * mode still shows the file the learner picked.
   */
  const useExperiencePasteFallback = (): void => {
    setDismissed((previous) => ({ ...previous, experience: experienceFingerprint }));
    setShowErrors(false);
    changeValues({ experienceMode: "text" });
    requestFocus("experienceText");
  };

  return (
    <section aria-labelledby={titleId} className={styles.section}>
      <h2 className={styles.title} id={titleId}>
        Your job and experience
      </h2>
      <p className={styles.lede}>
        Supply the job you are targeting and the experience you want considered. Both stay in this
        form until you save them, and nothing is fetched, uploaded or stored before then.
      </p>

      <form aria-busy={busy} className={styles.form} noValidate onSubmit={handleSubmit}>
        {entries.length > 0 ? (
          <div className={styles.summary} role="alert" ref={summaryRef} tabIndex={-1}>
            <p className={styles.summaryTitle}>These inputs were not saved: check these fields</p>
            <ul className={styles.summaryList}>
              {entries.map((entry) => (
                <li key={entry.control}>
                  <a
                    className={styles.summaryLink}
                    href={`#${ids[entry.control]}`}
                    onClick={(event) => {
                      event.preventDefault();
                      requestFocus(entry.control);
                    }}
                  >
                    {CONTROL_LABELS[entry.control]}: {entry.message}
                  </a>
                </li>
              ))}
            </ul>
          </div>
        ) : null}

        <fieldset className={styles.group}>
          <legend className={styles.legend}>The job you are targeting</legend>
          <p className={styles.hint}>
            A job URL, or the advert text pasted in. If the address cannot be read, it stays in the
            form and you can paste the text instead.
          </p>

          <fieldset className={styles.modeGroup}>
            <legend className={styles.modeLegend}>How you want to supply the job</legend>
            <div className={styles.choices}>
              <span className={styles.choice}>
                <input
                  checked={values.jobMode === "url"}
                  id={jobModeUrlId}
                  name={jobModeName}
                  onChange={() => {
                    changeValues({ jobMode: "url" });
                  }}
                  type="radio"
                />
                <label htmlFor={jobModeUrlId}>From a job URL</label>
              </span>
              <span className={styles.choice}>
                <input
                  checked={values.jobMode === "paste"}
                  id={jobModePasteId}
                  name={jobModeName}
                  onChange={() => {
                    changeValues({ jobMode: "paste" });
                  }}
                  type="radio"
                />
                <label htmlFor={jobModePasteId}>By pasting the advert text</label>
              </span>
            </div>
          </fieldset>

          <div className={styles.field} hidden={values.jobMode !== "url"}>
            <label className={styles.label} htmlFor={ids.jobUrl}>
              Job URL
            </label>
            <input
              aria-describedby={describedBy([
                jobUrlHintId,
                visibleErrors.jobUrl === undefined ? undefined : `${ids.jobUrl}-error`,
              ])}
              aria-invalid={visibleErrors.jobUrl !== undefined}
              autoComplete="off"
              className={styles.input}
              id={ids.jobUrl}
              inputMode="url"
              onChange={(event) => {
                changeValues({ jobUrl: event.target.value });
              }}
              ref={jobUrlRef}
              type="url"
              value={values.jobUrl}
            />
            <p className={styles.hint} id={jobUrlHintId}>
              The full address of the advert, starting with https. It is fetched only when you
              save.
            </p>
            {errorText(`${ids.jobUrl}-error`, visibleErrors.jobUrl)}
          </div>

          <div className={styles.field} hidden={values.jobMode !== "paste"}>
            <label className={styles.label} htmlFor={ids.jobText}>
              Job advert text
            </label>
            <textarea
              aria-describedby={describedBy([
                jobTextHintId,
                visibleErrors.jobText === undefined ? undefined : `${ids.jobText}-error`,
              ])}
              aria-invalid={visibleErrors.jobText !== undefined}
              autoComplete="off"
              className={styles.textarea}
              id={ids.jobText}
              onChange={(event) => {
                changeValues({ jobText: event.target.value });
              }}
              ref={jobTextRef}
              rows={8}
              value={values.jobText}
            />
            <p className={styles.hint} id={jobTextHintId}>
              Paste the advert here. It is kept exactly as you typed it.
            </p>
            {errorText(`${ids.jobText}-error`, visibleErrors.jobText)}
          </div>

          <div aria-atomic="true" aria-live="polite">
            {jobStatus === null ? null : (
              // The key is the answer this line reports: a different answer mounts a new line, so
              // the confirmation flash runs once for one save and a re-render cannot replay it.
              <p className={statusClassName(jobSaved)} key={jobFingerprint}>
                {jobStatus}
              </p>
            )}
          </div>

          {jobPanel === null ? null : (
            <div className={styles.resultRejected} role="alert">
              <p className={styles.resultTitle}>
                {jobPanel.retryable
                  ? "The job URL could not be read yet"
                  : "The job URL cannot be used"}
              </p>
              <p className={styles.reason}>{jobPanel.reasonLabel}</p>
              <p className={styles.resultText}>{jobPanel.message}</p>
              <div className={styles.actions}>
                {jobPanel.retryable ? (
                  <button className={styles.button} disabled={busy} onClick={submit} type="button">
                    Try again
                  </button>
                ) : null}
                {values.jobMode === "url" ? (
                  <button
                    className={styles.secondaryButton}
                    onClick={useJobPasteFallback}
                    type="button"
                  >
                    Paste the job text instead
                  </button>
                ) : null}
              </div>
              <p className={styles.hint}>
                {jobPanel.retryable
                  ? "Trying again is safe: nothing was saved and nothing you entered was cleared."
                  : "Sending the same address again cannot change this answer, so paste the text instead."}
              </p>
            </div>
          )}
        </fieldset>

        <fieldset className={styles.group}>
          <legend className={styles.legend}>Your experience</legend>
          <p className={styles.hint}>
            Paste your experience, or choose a résumé PDF. A PDF is previewed first, and its text is
            only saved when you confirm it.
          </p>

          <fieldset className={styles.modeGroup}>
            <legend className={styles.modeLegend}>How you want to supply your experience</legend>
            <div className={styles.choices}>
              <span className={styles.choice}>
                <input
                  checked={values.experienceMode === "text"}
                  id={experienceModeTextId}
                  name={experienceModeName}
                  onChange={() => {
                    changeValues({ experienceMode: "text" });
                  }}
                  type="radio"
                />
                <label htmlFor={experienceModeTextId}>By pasting the text</label>
              </span>
              <span className={styles.choice}>
                <input
                  checked={values.experienceMode === "pdf"}
                  id={experienceModePdfId}
                  name={experienceModeName}
                  onChange={() => {
                    changeValues({ experienceMode: "pdf" });
                  }}
                  type="radio"
                />
                <label htmlFor={experienceModePdfId}>From a PDF</label>
              </span>
            </div>
          </fieldset>

          <div className={styles.field} hidden={values.experienceMode !== "text"}>
            <label className={styles.label} htmlFor={ids.experienceText}>
              Experience text
            </label>
            <textarea
              aria-describedby={describedBy([
                experienceTextHintId,
                visibleErrors.experienceText === undefined
                  ? undefined
                  : `${ids.experienceText}-error`,
              ])}
              aria-invalid={visibleErrors.experienceText !== undefined}
              autoComplete="off"
              className={styles.textarea}
              id={ids.experienceText}
              onChange={(event) => {
                changeValues({ experienceText: event.target.value });
              }}
              ref={experienceTextRef}
              rows={10}
              value={values.experienceText}
            />
            <p className={styles.hint} id={experienceTextHintId}>
              Describe the roles, projects and skills you want considered, in your own words.
            </p>
            {errorText(`${ids.experienceText}-error`, visibleErrors.experienceText)}
          </div>

          <div className={styles.field} hidden={values.experienceMode !== "pdf"}>
            <label className={styles.label} htmlFor={ids.experienceFile}>
              Experience PDF
            </label>
            <input
              accept="application/pdf"
              aria-describedby={describedBy([
                experienceFileHintId,
                visibleErrors.experienceFile === undefined
                  ? undefined
                  : `${ids.experienceFile}-error`,
              ])}
              aria-invalid={visibleErrors.experienceFile !== undefined}
              className={styles.file}
              id={ids.experienceFile}
              onChange={(event) => {
                changeValues({ experienceFile: event.target.files?.[0] ?? null });
              }}
              ref={experienceFileRef}
              type="file"
            />
            <p className={styles.hint} id={experienceFileHintId}>
              Choose one PDF. If it cannot be read, it stays chosen and you can paste the text
              instead.
            </p>
            {errorText(`${ids.experienceFile}-error`, visibleErrors.experienceFile)}
          </div>

          <div aria-atomic="true" aria-live="polite">
            {experienceStatus === null ? null : (
              <p className={statusClassName(experienceSaved)} key={experienceFingerprint}>
                {experienceStatus}
              </p>
            )}
          </div>

          {experiencePanel === null ? null : (
            <div className={styles.resultRejected} role="alert">
              <p className={styles.resultTitle}>
                {experiencePanel.retryable
                  ? "The PDF could not be read yet"
                  : "The PDF cannot be used"}
              </p>
              <p className={styles.reason}>{experiencePanel.reasonLabel}</p>
              <p className={styles.resultText}>{experiencePanel.message}</p>
              <div className={styles.actions}>
                {experiencePanel.retryable ? (
                  <button className={styles.button} disabled={busy} onClick={submit} type="button">
                    Try again
                  </button>
                ) : null}
                {values.experienceMode === "pdf" ? (
                  <button
                    className={styles.secondaryButton}
                    onClick={useExperiencePasteFallback}
                    type="button"
                  >
                    Paste your experience instead
                  </button>
                ) : null}
              </div>
              <p className={styles.hint}>
                {experiencePanel.retryable
                  ? "Trying again is safe: nothing was saved and your file stays chosen."
                  : "Sending the same file again cannot change this answer, so paste the text instead."}
              </p>
            </div>
          )}

          {preview === null ? null : (
            // The key is the preview hash: a different extraction must not inherit this one's edits.
            <PdfPreview
              key={preview.contentHash}
              onCancel={onCancelPreview}
              onConfirm={onConfirmPreview}
              preview={preview}
            />
          )}
        </fieldset>

        <div className={styles.formActions}>
          <button className={styles.button} disabled={busy} type="submit">
            Save these inputs
          </button>
          <span className={styles.formHint}>
            Nothing is sent until you choose Save these inputs.
          </span>
        </div>
      </form>
    </section>
  );
}
