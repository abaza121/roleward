/**
 * The correction form: what the learner decides about one displayed mapping (PRD US-06, I1.32).
 *
 * The form is the only place a decision becomes a request, so every rule the card states lives
 * here or in `api/i1Analysis.ts`.
 *
 * **The learner edits their own statement, never the analysis.** The displayed requirement and
 * analysed skill are rendered as facts and have no control: the panel shows them, the form cannot
 * change them. A correction states the learner's own classification and the
 * self-reported claims it rests on, which the review policy keeps distinct from documented
 * experience and from an assessment (IDD §5.1); nothing here offers a proficiency, readiness or
 * hiring value, and confirming a mapping is not presented as claiming competence.
 *
 * **One attempt, one replay key.** The attempt is minted by `CorrectionAttempts` from the decision
 * and the displayed version, and is reused when the learner retries the same decision after a
 * failure. Sending again therefore replays the first commit instead of writing a second version. A
 * changed decision, or the same decision restated against the version an explicit reload reported,
 * is a different body and gets a fresh key.
 *
 * **A refusal keeps everything.** Note, classification, cited claims and the removal confirmation
 * live in `useState` and no failure path rewrites them, so a stale version, an idempotency conflict
 * or a dropped request leaves the draft exactly as it was. Nothing is written to storage, a cookie
 * or a URL: the draft is this component's memory and nothing else, and unmounting discards it.
 *
 * **The displayed version changes only on request.** A stale decision shows both the version the
 * form sent and the version the server holds, and offers one labelled reload action. Nothing
 * re-reads on mount, on error or on a timer, so a learner's edits are never quietly re-based onto a
 * version they have not seen.
 *
 * **States, focus and text.** Busy and reloading disable every control and are announced through a
 * polite live region; a refusal is an alert that receives focus; a validation message is tied to
 * its control with `aria-describedby` and `aria-invalid` and focus moves to the first incomplete
 * control. After a commit, focus moves to the committed result that carries the reload action;
 * after a reload, focus moves to the send button, so the re-based decision can be sent in one
 * keystroke. All text — requirement wording, the learner's note, claim identifiers and the
 * server's safe messages — is rendered as React text nodes: there is no
 * `dangerouslySetInnerHTML` and no Markdown pipeline here, so a value containing markup shows its
 * characters instead of running them.
 */
import type { RefObject } from "react";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { JSX } from "react";
import { ApiError } from "../../api/client";
import type { ApiErrorCode } from "../../api/client";
import {
  CorrectionAttempts,
  readCorrectionVersion,
  submitCorrection,
} from "../../api/i1Analysis";
import type {
  CorrectionCitation,
  CorrectionClassification,
  CorrectionDecision,
  CorrectionIntent,
  GapReviewTarget,
  ReviewedGap,
} from "../../api/i1Analysis";

/**
 * The mapping the learner is looking at, rendered so the decision has a subject.
 *
 * Both members are the analysis's own values. `requirementText` is null when the caller has no
 * requirement wording to show, and the form then says so rather than inventing a sentence; the
 * skill identifier is displayed as given and is never editable.
 */
export type ReviewSubject = {
  /** The requirement's wording, or null when the caller supplied none. */
  readonly requirementText: string | null;
  /** Canonical skill the analysed requirement maps to. */
  readonly skillId: string;
};

/** Props of the correction form. */
export type CorrectionFormProps = {
  /** The displayed review version and the scope it belongs to. */
  readonly target: GapReviewTarget;
  /** The mapping under review, shown as a fact and never edited here. */
  readonly subject: ReviewSubject;
  /** Session token the unsafe route requires; never read from storage by this form. */
  readonly csrfToken: string;
  /**
   * The self-reported claims the caller read, offered for citation.
   *
   * A claim the learner cannot cite cannot support a correction, so an empty list is shown as
   * such: the form then lets the learner confirm or remove, and explains why correcting is not
   * available instead of letting them submit a value the route refuses.
   */
  readonly citations: readonly CorrectionCitation[];
  /** Reports the committed review so the page can re-read the authoritative panels. */
  readonly onCommitted?: ((result: ReviewedGap) => void) | undefined;
};

/** The three decisions, in the order the controls present them. */
const INTENTS: readonly CorrectionIntent[] = ["confirm", "correct", "remove"];

/** Label of each decision's radio control. */
const INTENT_LABELS: Readonly<Record<CorrectionIntent, string>> = {
  confirm: "Confirm as proposed",
  correct: "Correct my statement",
  remove: "Remove from my review",
};

/** One sentence saying what each decision does, so a label is never the only explanation. */
const INTENT_HINTS: Readonly<Record<CorrectionIntent, string>> = {
  confirm:
    "The analysis's statement stays as it is. Confirming records that you agree with how your experience was read; it is not an assessment of your ability.",
  correct:
    "You state what you claim in your own words and choose the claims it rests on. A correction is a self-report, never documented experience and never an assessment.",
  remove:
    "The mapping no longer applies to you. It leaves your applicable set, and its earlier versions stay readable.",
};

/**
 * The classifications a correction may state, in a fixed order, with the sentence each one makes.
 *
 * The members are the self-reported set the review policy accepts (`GAP_BASIS_CLASSIFICATIONS`
 * for `self_reported`, IDD §5.1). Offering the whole generated vocabulary would send a value the
 * route refuses after the learner had filled the form in.
 */
const CLASSIFICATIONS: readonly {
  readonly value: CorrectionClassification;
  readonly label: string;
}[] = [
  { value: "supported", label: "I claim my recorded experience supports this" },
  { value: "partially_supported", label: "I claim it partly supports this" },
  {
    value: "confirmed_learning_gap",
    label: "I claim this is a gap I still need to learn",
  },
];

/** The flow state the form is in. Only one member is rendered at a time. */
type Notice =
  | { readonly kind: "none" }
  | {
      readonly kind: "stale";
      readonly expectedVersion: number;
      readonly actualVersion: number | null;
      readonly message: string;
    }
  | { readonly kind: "idempotency"; readonly message: string }
  | { readonly kind: "failed"; readonly code: ApiErrorCode | null; readonly message: string }
  | { readonly kind: "committed"; readonly result: ReviewedGap }
  | { readonly kind: "reloaded"; readonly version: number };

/** One validation message per control, present only while that control is incomplete. */
type FieldErrors = {
  readonly note?: string;
  readonly classification?: string;
  readonly citations?: string;
  readonly removal?: string;
};

/** A control a validation failure sends focus to. */
type FocusTarget =
  | "note"
  | "classification"
  | "citations"
  | "removal"
  | "notice"
  | "committed"
  | "send";

/** One pending focus request, with the nonce that tells a render to apply it exactly once. */
type FocusRequest = { readonly target: FocusTarget; readonly nonce: number };

/** The versions the form displays, and the caller-supplied versions they were derived against. */
type DisplayedVersions = {
  /** Analysis version a decision is stated against. */
  readonly analysis: number;
  /** Profile version a decision is stated against, or null when none exists yet. */
  readonly profile: number | null;
  /** Caller-supplied versions in force when this one was adopted. */
  readonly from: { readonly analysis: number; readonly profile: number | null };
};

/** The editable values of one decision, exactly as the learner typed and chose them. */
type Draft = {
  readonly intent: CorrectionIntent;
  readonly note: string;
  readonly classification: CorrectionClassification | "";
  readonly citedClaimIds: readonly string[];
  readonly removalConfirmed: boolean;
};

/** What validation reports: one message per incomplete control and where focus belongs. */
type Validation =
  | { readonly complete: false; readonly errors: FieldErrors; readonly first: FocusTarget }
  | { readonly complete: true };

/**
 * Validates the draft before anything is sent.
 *
 * The rules are completeness only — a stated change for a correction, at least one claim to rest
 * it on, a confirmed removal and a non-blank note in the learner's words. Scheme, policy and
 * version rules stay the server's: a refusal arrives as a typed outcome and keeps the draft.
 * @param draft Current editable values.
 * @param citations Claims the caller offered for citation.
 * @returns The messages to show and the control that receives focus, or that the draft is complete.
 */
function validate(draft: Draft, citations: readonly CorrectionCitation[]): Validation {
  const errors: {
    classification?: string;
    citations?: string;
    removal?: string;
    note?: string;
  } = {};
  if (draft.intent === "correct" && draft.classification === "") {
    errors.classification = "Choose the statement your correction makes.";
  }
  if (draft.intent === "correct" && draft.citedClaimIds.length === 0) {
    errors.citations =
      citations.length === 0
        ? "No self-reported claim is available to cite, so a correction cannot be saved. Confirm the mapping or remove it instead."
        : "Choose at least one of your own claims this correction rests on.";
  }
  if (draft.intent === "remove" && !draft.removalConfirmed) {
    errors.removal = "Confirm that you want to remove this mapping from your review.";
  }
  if (draft.note.trim() === "") {
    errors.note =
      draft.intent === "correct"
        ? "State the change in your own words."
        : "State your reason in your own words.";
  }
  // The order is the order the controls appear in, so focus lands on the first thing to fix.
  if (errors.classification !== undefined) {
    return { complete: false, errors, first: "classification" };
  }
  if (errors.citations !== undefined) {
    return { complete: false, errors, first: "citations" };
  }
  if (errors.removal !== undefined) {
    return { complete: false, errors, first: "removal" };
  }
  if (errors.note !== undefined) {
    return { complete: false, errors, first: "note" };
  }
  return { complete: true };
}

/**
 * Builds the decision the client sends from a validated draft.
 *
 * A correction carries at least one citation, proved here by taking the first selected claim and
 * emptying the list first; no assertion or cast is used. Any other intent states no
 * classification and no claim, which is what the route requires of it.
 * @param draft Current editable values, already validated.
 * @param citations Claims the caller offered for citation.
 * @returns The typed decision, or null when a correction has nothing to cite after all.
 */
function decisionOf(
  draft: Draft,
  citations: readonly CorrectionCitation[],
): CorrectionDecision | null {
  if (draft.intent !== "correct") {
    return { intent: draft.intent, note: draft.note };
  }
  if (draft.classification === "") {
    return null;
  }
  const selected = citations.filter((citation) => draft.citedClaimIds.includes(citation.claimId));
  const [first, ...rest] = selected;
  if (first === undefined) {
    return null;
  }
  return {
    intent: "correct",
    classification: draft.classification,
    citations: [first, ...rest],
    note: draft.note,
  };
}

/**
 * Turns one caught failure into the notice the form renders.
 *
 * Only the failure's typed code, retryability and safe message are read: a response body is
 * untrusted text and never becomes markup here.
 * @param error Value caught from the request, still unknown until narrowed here.
 * @returns A failed notice carrying the code and message, or a fixed message when it was not an API
 * failure at all (a dropped connection, for example).
 */
function failureNotice(error: unknown): Notice {
  if (error instanceof ApiError) {
    return { kind: "failed", code: error.code, message: error.message };
  }
  return {
    kind: "failed",
    code: null,
    message: "The decision could not be sent. Nothing was saved; your edits are still here.",
  };
}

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
 * Report whether the learner's draft is the correction flow, which shows the extra controls.
 * @param draft Current editable values.
 * @returns True when the correction classification and citations are shown.
 */
function isCorrecting(draft: Draft): boolean {
  return draft.intent === "correct";
}

/**
 * Whether the learner must confirm a removal, which is shown beside the note.
 * @param draft Current editable values.
 * @returns True when the removal confirmation is shown.
 */
function isRemoving(draft: Draft): boolean {
  return draft.intent === "remove";
}

/**
 * Renders the version the decision is stated against, so the learner can see it.
 * @param props The displayed analysis and profile versions.
 * @returns The version facts as a definition list.
 */
function VersionFacts({
  analysisVersion,
  profileVersion,
}: {
  readonly analysisVersion: number;
  readonly profileVersion: number | null;
}): JSX.Element {
  return (
    <dl>
      <dt>Analysis version</dt>
      <dd>{analysisVersion}</dd>
      <dt>Profile version</dt>
      <dd>{profileVersion === null ? "None yet" : profileVersion}</dd>
    </dl>
  );
}

/**
 * Renders the mapping the decision is about: its requirement, its skill and its versions.
 *
 * Nothing here has a control. The requirement wording and the skill are what the analysis recorded,
 * and the form deliberately offers no way to change either, so a correction cannot rewrite the
 * mapping it is a correction of.
 * @param props The subject under review and the versions the decision is stated against.
 * @returns The read-only subject section.
 */
function ReviewSubjectFacts({
  subject,
  analysisVersion,
  profileVersion,
}: {
  readonly subject: ReviewSubject;
  readonly analysisVersion: number;
  readonly profileVersion: number | null;
}): JSX.Element {
  return (
    <>
      <h3>What you are reviewing</h3>
      <p>
        {subject.requirementText === null
          ? "The requirement's wording is not shown here."
          : subject.requirementText}
      </p>
      <dl>
        <dt>Analysed skill</dt>
        <dd>
          <code>{subject.skillId}</code>
        </dd>
      </dl>
      <p>
        This form changes your own statement and your decision only. The requirement, the analysed
        skill and the mapping stay exactly as the analysis recorded them, and no decision here
        states or measures competence.
      </p>
      <VersionFacts analysisVersion={analysisVersion} profileVersion={profileVersion} />
    </>
  );
}

/**
 * Renders one decision radio with its label and explanation.
 * @param props The intent, the group name, the checked state and the change handler.
 * @returns The radio control and its explanation.
 */
function IntentChoice({
  intent,
  name,
  checked,
  disabled,
  onChange,
}: {
  readonly intent: CorrectionIntent;
  readonly name: string;
  readonly checked: boolean;
  readonly disabled: boolean;
  readonly onChange: (intent: CorrectionIntent) => void;
}): JSX.Element {
  return (
    <div>
      <input
        checked={checked}
        disabled={disabled}
        id={`${name}-${intent}`}
        name={name}
        onChange={() => onChange(intent)}
        type="radio"
        value={intent}
      />
      <label htmlFor={`${name}-${intent}`}>{INTENT_LABELS[intent]}</label>
      <p>{INTENT_HINTS[intent]}</p>
    </div>
  );
}

/**
 * Renders the correction statement and the claims it can rest on.
 *
 * The classification is a `<select>` and the claims are checkboxes inside a labelled group, so both
 * are reachable with Tab and operable with the keyboard; the group's message is tied to the group
 * rather than to one checkbox, because the rule is about the set and not about one member.
 * @param props Selected statement, cited claims, the offered claims, their messages and the handler.
 * @returns The correction-only fields.
 */
function CorrectionFields({
  classification,
  citedClaimIds,
  citations,
  disabled,
  errors,
  classificationId,
  classificationHintId,
  citationsHintId,
  citationsErrorId,
  citationsRef,
  classificationRef,
  onClassificationChange,
  onCitationToggle,
}: {
  readonly classification: CorrectionClassification | "";
  readonly citedClaimIds: readonly string[];
  readonly citations: readonly CorrectionCitation[];
  readonly disabled: boolean;
  readonly errors: FieldErrors;
  readonly classificationId: string;
  readonly classificationHintId: string;
  readonly citationsHintId: string;
  readonly citationsErrorId: string;
  readonly citationsRef: RefObject<HTMLFieldSetElement | null>;
  readonly classificationRef: RefObject<HTMLSelectElement | null>;
  readonly onClassificationChange: (value: CorrectionClassification | "") => void;
  readonly onCitationToggle: (claimId: string) => void;
}): JSX.Element {
  return (
    <>
      <p>
        <label htmlFor={classificationId}>The statement your correction makes</label>
      </p>
      <p id={classificationHintId}>
        A correction is your own self-report. It does not become documented experience and it is not
        an assessment of your ability.
      </p>
      <select
        aria-describedby={describedBy([
          classificationHintId,
          errors.classification === undefined ? undefined : `${classificationId}-error`,
        ])}
        aria-invalid={errors.classification !== undefined}
        disabled={disabled}
        id={classificationId}
        onChange={(event) => {
          const value = event.target.value;
          onClassificationChange(value === "" ? "" : asClassification(value));
        }}
        ref={classificationRef}
        value={classification}
      >
        <option value="">Choose what you claim</option>
        {CLASSIFICATIONS.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
      {errors.classification === undefined ? null : (
        <p id={`${classificationId}-error`}>{errors.classification}</p>
      )}
      <fieldset
        aria-describedby={describedBy([
          citationsHintId,
          errors.citations === undefined ? undefined : citationsErrorId,
        ])}
        ref={citationsRef}
        tabIndex={-1}
      >
        <legend>Your claims this correction rests on</legend>
        <p id={citationsHintId}>
          A correction rests on claims you already stated in this journey. Each one is pinned to the
          version you read, so a claim edited later does not silently change this correction.
        </p>
        {citations.length === 0 ? (
          <p>No self-reported claim was offered for citation, so nothing can be chosen here.</p>
        ) : (
          <ul>
            {citations.map((citation) => (
              <li key={citation.claimId}>
                <input
                  checked={citedClaimIds.includes(citation.claimId)}
                  disabled={disabled}
                  id={`${citationsHintId}-${citation.claimId}`}
                  onChange={() => onCitationToggle(citation.claimId)}
                  type="checkbox"
                />
                <label htmlFor={`${citationsHintId}-${citation.claimId}`}>
                  <code>{citation.claimId}</code> at version {citation.version}
                </label>
              </li>
            ))}
          </ul>
        )}
        {errors.citations === undefined ? null : <p id={citationsErrorId}>{errors.citations}</p>}
      </fieldset>
    </>
  );
}

/**
 * Renders the removal confirmation the remove decision requires.
 * @param props Checked state, whether it is disabled, its message and the toggle handler.
 * @returns The labelled confirmation checkbox and its message.
 */
function RemovalConfirmation({
  confirmed,
  disabled,
  error,
  errorId,
  id,
  inputRef,
  onToggle,
}: {
  readonly confirmed: boolean;
  readonly disabled: boolean;
  readonly error: string | undefined;
  readonly errorId: string;
  readonly id: string;
  readonly inputRef: RefObject<HTMLInputElement | null>;
  readonly onToggle: (confirmed: boolean) => void;
}): JSX.Element {
  return (
    <p>
      <input
        aria-describedby={error === undefined ? undefined : errorId}
        aria-invalid={error !== undefined}
        checked={confirmed}
        disabled={disabled}
        id={id}
        onChange={(event) => onToggle(event.target.checked)}
        ref={inputRef}
        type="checkbox"
      />
      <label htmlFor={id}>
        Yes, remove this mapping from my review. Its earlier versions stay readable.
      </label>
      {error === undefined ? null : <span id={errorId}> {error}</span>}
    </p>
  );
}

/**
 * Reports whether an untrusted string is one of the classifications a correction may state.
 * @param value Value read from the select control.
 * @returns True when the value is the member the option list offers.
 */
function asClassification(value: string): CorrectionClassification | "" {
  const match = CLASSIFICATIONS.find((option) => option.value === value);
  return match === undefined ? "" : match.value;
}

/** The editable draft the learner starts from: confirm, with every field empty. */
const INITIAL_DRAFT: Draft = {
  intent: "confirm",
  note: "",
  classification: "",
  citedClaimIds: [],
  removalConfirmed: false,
};

/**
 * The correction form for one displayed review version.
 *
 * The caller passes the version it read and a stable identity for the review; a new server read
 * should remount this component (`key={...}`) so the displayed version is the one the learner was
 * shown rather than a value this form guessed. Every request goes through `api/i1Analysis.ts`, so
 * the CSRF header, the replay key and the typed conflicts are the transport's business, and this
 * component only decides what to show.
 * @param props The displayed target, the subject, the session token and the offered citations.
 * @returns The correction form region.
 */
export function CorrectionForm({
  target,
  subject,
  csrfToken,
  citations,
  onCommitted,
}: CorrectionFormProps): JSX.Element {
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const intentName = `${prefix}-intent`;
  const noteId = `${prefix}-note`;
  const noteHintId = `${prefix}-note-hint`;
  const classificationId = `${prefix}-classification`;
  const classificationHintId = `${classificationId}-hint`;
  const citationsHintId = `${prefix}-citations-hint`;
  const citationsErrorId = `${prefix}-citations-error`;
  const removalId = `${prefix}-removal`;
  const removalErrorId = `${prefix}-removal-error`;

  const attempts = useRef(new CorrectionAttempts());
  const noticeRef = useRef<HTMLDivElement>(null);
  const committedRef = useRef<HTMLDivElement>(null);
  const noteRef = useRef<HTMLTextAreaElement>(null);
  const classificationRef = useRef<HTMLSelectElement>(null);
  const citationsRef = useRef<HTMLFieldSetElement>(null);
  const removalRef = useRef<HTMLInputElement>(null);
  const sendRef = useRef<HTMLButtonElement>(null);

  const [draft, setDraft] = useState<Draft>(INITIAL_DRAFT);
  // The versions this form displays, and the caller-supplied versions they were derived against.
  // A caller that supplies a newly read version wins, because its values differ from `from`; the
  // same values leave an explicitly reloaded or committed version in place. Deriving this at render
  // keeps every version change the result of a read the learner or the caller asked for.
  const [versions, setVersions] = useState<DisplayedVersions | null>(null);
  const [notice, setNotice] = useState<Notice>({ kind: "none" });
  const [errors, setErrors] = useState<FieldErrors>({});
  const [busy, setBusy] = useState(false);
  const [reloading, setReloading] = useState(false);
  const [focusRequest, setFocusRequest] = useState<FocusRequest | null>(null);

  const supplied: DisplayedVersions["from"] = {
    analysis: target.expectedVersion,
    profile: target.expectedProfileVersion,
  };
  const displayed: DisplayedVersions["from"] =
    versions === null ||
    versions.from.analysis !== supplied.analysis ||
    versions.from.profile !== supplied.profile
      ? supplied
      : { analysis: versions.analysis, profile: versions.profile };

  /**
   * Asks for focus after the next commit, so a control that does not exist yet can receive it.
   * @param target Control to focus once it is rendered.
   */
  const requestFocus = useCallback((target: FocusTarget): void => {
    setFocusRequest((previous) => ({ target, nonce: (previous?.nonce ?? 0) + 1 }));
  }, []);

  // Focus is applied only for a new request (the nonce is the dependency), so an ordinary re-render
  // never moves focus away from where the learner put it.
  useEffect(() => {
    if (focusRequest === null) {
      return;
    }
    switch (focusRequest.target) {
      case "note":
        noteRef.current?.focus();
        return;
      case "classification":
        classificationRef.current?.focus();
        return;
      case "citations":
        citationsRef.current?.focus();
        return;
      case "removal":
        removalRef.current?.focus();
        return;
      case "notice":
        noticeRef.current?.focus();
        return;
      case "committed":
        committedRef.current?.focus();
        return;
      case "send":
        sendRef.current?.focus();
        return;
    }
  }, [focusRequest]);

  const displayedTarget: GapReviewTarget = {
    ...target,
    expectedVersion: displayed.analysis,
    expectedProfileVersion: displayed.profile,
  };
  const locked = busy || reloading;

  /**
   * Sends the decision at the displayed version with the attempt this decision owns.
   * @returns Nothing; the answer becomes the rendered notice and the draft is left untouched.
   */
  const send = async (): Promise<void> => {
    const validation = validate(draft, citations);
    setErrors(validation.complete ? {} : validation.errors);
    if (!validation.complete) {
      requestFocus(validation.first);
      return;
    }
    const decision = decisionOf(draft, citations);
    if (decision === null) {
      return;
    }
    const attempt = attempts.current.begin(displayedTarget, decision);
    setBusy(true);
    setNotice({ kind: "none" });
    try {
      const outcome = await submitCorrection({
        target: displayedTarget,
        decision,
        attempt,
        csrfToken,
      });
      switch (outcome.kind) {
        case "committed":
          // The committed versions are authoritative, so the display follows them; the decision is
          // settled, so its attempt is dropped and the learner must reload before deciding again.
          attempts.current.clear();
          setVersions({
            analysis: outcome.result.analysis_version,
            profile: outcome.result.profile_version,
            from: supplied,
          });
          setNotice({ kind: "committed", result: outcome.result });
          onCommitted?.(outcome.result);
          requestFocus("committed");
          return;
        case "idempotency_conflict":
          // The key is spent on a body this form no longer holds, so the next send needs a new one.
          // The edits stay exactly as they are; only the attempt is forgotten.
          attempts.current.clear();
          setNotice({ kind: "idempotency", message: outcome.message });
          requestFocus("notice");
          return;
        case "stale":
          setNotice({
            kind: "stale",
            expectedVersion: outcome.expectedVersion,
            actualVersion: outcome.actualVersion,
            message: outcome.message,
          });
          requestFocus("notice");
          return;
      }
    } catch (error) {
      setNotice(failureNotice(error));
      requestFocus("notice");
    } finally {
      setBusy(false);
    }
  };

  /**
   * Reads the current stored version on explicit request and displays it, keeping every edit.
   *
   * The read publishes the analysis version and no profile version, so the profile version the
   * caller supplied stays as it was: re-reading the profile is the caller's read, not something
   * this form can derive, and the form never guesses a version to send.
   * @returns Nothing; a failure is reported in the notice and leaves the display as it was.
   */
  const reload = async (): Promise<void> => {
    setReloading(true);
    setErrors({});
    try {
      const stored = await readCorrectionVersion({ journeyId: target.journeyId, gapId: target.gapId });
      setVersions({ analysis: stored.version, profile: displayed.profile, from: supplied });
      setNotice({ kind: "reloaded", version: stored.version });
      requestFocus("send");
    } catch (error) {
      setNotice(failureNotice(error));
      requestFocus("notice");
    } finally {
      setReloading(false);
    }
  };

  /**
   * Replaces the draft's decision, keeping every other value the learner entered.
   * @param intent Decision the learner chose.
   */
  const chooseIntent = (intent: CorrectionIntent): void => {
    setDraft((current) => ({ ...current, intent }));
    setErrors({});
  };

  const showReload = notice.kind === "stale" || notice.kind === "committed";
  const sendDisabled = locked || notice.kind === "committed";

  return (
    <section aria-labelledby={titleId}>
      <h2 id={titleId}>Your review of this mapping</h2>
      <ReviewSubjectFacts
        analysisVersion={displayed.analysis}
        profileVersion={displayed.profile}
        subject={subject}
      />
      <fieldset disabled={locked}>
        <legend>Your decision</legend>
        {INTENTS.map((intent) => (
          <IntentChoice
            checked={draft.intent === intent}
            disabled={locked}
            intent={intent}
            key={intent}
            name={intentName}
            onChange={chooseIntent}
          />
        ))}
      </fieldset>
      {isCorrecting(draft) ? (
        <CorrectionFields
          citations={citations}
          citedClaimIds={draft.citedClaimIds}
          citationsErrorId={citationsErrorId}
          citationsHintId={citationsHintId}
          citationsRef={citationsRef}
          classification={draft.classification}
          classificationHintId={classificationHintId}
          classificationId={classificationId}
          classificationRef={classificationRef}
          disabled={locked}
          errors={errors}
          onCitationToggle={(claimId) => {
            setDraft((current) => ({
              ...current,
              citedClaimIds: current.citedClaimIds.includes(claimId)
                ? current.citedClaimIds.filter((cited) => cited !== claimId)
                : [...current.citedClaimIds, claimId],
            }));
          }}
          onClassificationChange={(value) => {
            setDraft((current) => ({ ...current, classification: value }));
          }}
        />
      ) : null}
      {isRemoving(draft) ? (
        <RemovalConfirmation
          confirmed={draft.removalConfirmed}
          disabled={locked}
          error={errors.removal}
          errorId={removalErrorId}
          id={removalId}
          inputRef={removalRef}
          onToggle={(confirmed) => {
            setDraft((current) => ({ ...current, removalConfirmed: confirmed }));
          }}
        />
      ) : null}
      <p>
        <label htmlFor={noteId}>
          {isCorrecting(draft) ? "The change in your own words" : "Your reason"}
        </label>
      </p>
      <p id={noteHintId}>
        Your words are stored with your profile correction. They are never copied into the
        analysis's own reasoning.
      </p>
      <textarea
        aria-describedby={describedBy([
          noteHintId,
          errors.note === undefined ? undefined : `${noteId}-error`,
        ])}
        aria-invalid={errors.note !== undefined}
        disabled={locked}
        id={noteId}
        onChange={(event) => {
          const value = event.target.value;
          setDraft((current) => ({ ...current, note: value }));
        }}
        ref={noteRef}
        rows={4}
        value={draft.note}
      />
      {errors.note === undefined ? null : <p id={`${noteId}-error`}>{errors.note}</p>}
      <p>
        <button disabled={sendDisabled} onClick={() => void send()} ref={sendRef} type="button">
          {busy ? "Sending your decision" : "Send this decision"}
        </button>
      </p>
      <p aria-live="polite" role="status">
        {busy
          ? "Sending your decision. Your edits stay on the form."
          : reloading
            ? "Reading the saved review."
            : notice.kind === "reloaded"
              ? `The saved review is version ${String(notice.version)}. Your edits are still on the form.`
              : ""}
      </p>
      {notice.kind === "stale" ? (
        <div ref={noticeRef} role="alert" tabIndex={-1}>
          <p>Nothing was saved, because the saved review moved on from the version you sent.</p>
          <p>
            This form sent version {notice.expectedVersion}.{" "}
            {notice.actualVersion === null
              ? "The saved review is at a newer version."
              : `The saved review is now version ${String(notice.actualVersion)}.`}
          </p>
          <p>{notice.message}</p>
          <p>The reload reads the saved version; nothing is submitted and your edits stay here.</p>
        </div>
      ) : null}
      {notice.kind === "idempotency" ? (
        <div ref={noticeRef} role="alert" tabIndex={-1}>
          <p>
            Nothing was saved, because this attempt's replay key had already committed a different
            request.
          </p>
          <p>{notice.message}</p>
          <p>
            Your edits are unchanged. Sending again starts a new attempt with a new replay key.
          </p>
        </div>
      ) : null}
      {notice.kind === "failed" ? (
        <div ref={noticeRef} role="alert" tabIndex={-1}>
          <p>{notice.message}</p>
          {notice.code === null ? null : (
            <p>
              Reported error code: <code>{notice.code}</code>
            </p>
          )}
          <p>Your edits are unchanged, and the same decision can be sent again.</p>
        </div>
      ) : null}
      {notice.kind === "committed" ? (
        <div ref={committedRef} role="status" tabIndex={-1}>
          <h3>Your decision was saved</h3>
          <p>
            {notice.result.replayed
              ? "This answer replayed the receipt the first attempt committed; nothing was written twice."
              : "The reviewed version was committed."}
          </p>
          <dl>
            <dt>Decision</dt>
            <dd>{INTENT_LABELS[notice.result.intent]}</dd>
            <dt>Reviewed analysis version</dt>
            <dd>{notice.result.analysis_version}</dd>
            <dt>Profile version</dt>
            <dd>{notice.result.profile_version}</dd>
          </dl>
          <p>
            Reload the saved review before deciding again: it reads the version the server holds and
            keeps the edits on this form.
          </p>
        </div>
      ) : null}
      {showReload ? (
        <p>
          <button disabled={locked} onClick={() => void reload()} type="button">
            {reloading ? "Reading the saved review" : "Reload the saved review"}
          </button>
        </p>
      ) : null}
    </section>
  );
}
