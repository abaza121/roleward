/**
 * The bounded response form: one labelled textarea, one assistance choice and one explicit submit.
 *
 * The form invents no rule the contract does not publish. It applies no length ceiling (the server
 * documents its own byte cap and refuses a longer answer with its published code, which the page
 * renders), it offers only the four assistance levels the contract defines, and it does not choose
 * the evidence method: the server derives that from the submitted text. The attempt context states
 * the ordinal the page knows, because the page never receives a list of earlier attempts.
 *
 * Completeness is the only thing checked here — an empty response and an unrecorded assistance
 * choice — and the message is tied to the control with `aria-describedby` and `aria-invalid`, with
 * focus moved to the first incomplete control. Whether the answer is long enough, acceptable or
 * evidence of anything is the server's judgement and is never pre-empted.
 *
 * The text is the caller's state: a refusal does not clear it, and the form never writes a draft to
 * storage, a cookie or the URL.
 */
import { useId, useRef, useState } from "react";
import type { JSX } from "react";
import styles from "./AssessmentPage.module.css";
import type { AssistanceLevel } from "../../api/assessment";

/** Props of the response form. */
export type AttemptFormProps = {
  /** The learner's response, exactly as they wrote it. */
  readonly response: string;
  /** Assistance the learner chose, or the empty string before a choice is made. */
  readonly assistance: AssistanceLevel | "";
  /** Ordinal the page knows: 1 for a first attempt, the feedback's own number for a retry. */
  readonly attemptNumber: number;
  /** Whether a stored attempt already exists, which makes this submission a new attempt. */
  readonly newAttempt: boolean;
  /** Whether the displayed stored attempt actually carries a judgement. */
  readonly judgedAttempt: boolean;
  /** Whether a request is in flight; every control is disabled while it is. */
  readonly busy: boolean;
  /** Why submission is refused, or null when the form may submit. */
  readonly blockedReason: string | null;
  /** Reports the edited response without validating it. */
  readonly onResponseChange: (value: string) => void;
  /** Reports the chosen assistance level. */
  readonly onAssistanceChange: (value: AssistanceLevel) => void;
  /** Sends the validated draft; the caller owns the request, the replay key and the state. */
  readonly onSubmit: () => void;
};

/** One incomplete control and the sentence that explains what is missing. */
type Problem = {
  /** Sentence tied to the control. */
  readonly message: string;
  /** Control that receives focus, in the order the controls appear. */
  readonly control: "response" | "assistance";
};

/** The four assistance levels in the order the control offers them, with the sentence each states. */
const ASSISTANCE_CHOICES: readonly {
  readonly value: AssistanceLevel;
  readonly label: string;
}[] = [
  { value: "unassisted", label: "No assistance: I worked this out independently" },
  { value: "hints", label: "Hints or partial guidance" },
  { value: "direct_solution", label: "I was shown a direct solution" },
  { value: "unknown", label: "Not recorded: I cannot say how much help I had" },
];

/**
 * Reports the first incomplete control, in the order the form presents them.
 * @param response The learner's response, still untrimmed.
 * @param assistance The chosen level, or the empty string before a choice is made.
 * @returns The message and control to focus, or null when the draft is complete.
 */
function problemOf(response: string, assistance: AssistanceLevel | ""): Problem | null {
  if (response.trim() === "") {
    return { message: "Write your response before submitting.", control: "response" };
  }
  if (assistance === "") {
    return { message: "Choose how much assistance you received.", control: "assistance" };
  }
  return null;
}

/**
 * Writes the attempt-context sentence for the submission the form offers.
 *
 * The page never receives a list of earlier attempts, so the sentence states exactly what it knows
 * about the displayed attempt: nothing for a first submission, whether it was judged, and that a
 * new submission is a new immutable attempt whose ordinal the server assigns.
 * @param newAttempt Whether a stored attempt already exists for this target.
 * @param judgedAttempt Whether that stored attempt carries a judgement.
 * @returns The sentence that follows the attempt number.
 */
function attemptContext(newAttempt: boolean, judgedAttempt: boolean): string {
  if (!newAttempt) {
    return (
      ": the next ordinal for this activity. Your response is saved as one immutable attempt " +
      "against the frozen lesson and rubric above."
    );
  }
  // A second submission keeps the same frozen target and is a new record, never an edit.
  const shared =
    " What you submit here is a new immutable attempt against the same frozen lesson and rubric, " +
    "and the server assigns the new ordinal.";
  return judgedAttempt
    ? ": that attempt was judged." + shared
    : ": that attempt was saved but has not been judged yet." + shared;
}

/**
 * Renders the response form for the attempt the learner is about to submit.
 *
 * The attempt context is a fact, not a control: the page holds no route that lists attempts, so it
 * states the ordinal it knows and says who assigns the next one.
 * @param props Current values, the attempt context and the submit handler.
 * @returns The response form region.
 */
export function AttemptForm({
  response,
  assistance,
  attemptNumber,
  newAttempt,
  judgedAttempt,
  busy,
  blockedReason,
  onResponseChange,
  onAssistanceChange,
  onSubmit,
}: AttemptFormProps): JSX.Element {
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const contextId = `${prefix}-context`;
  const responseId = `${prefix}-response`;
  const responseHintId = `${prefix}-response-hint`;
  const assistanceId = `${prefix}-assistance`;
  const assistanceHintId = `${prefix}-assistance-hint`;
  const responseRef = useRef<HTMLTextAreaElement>(null);
  const assistanceRef = useRef<HTMLSelectElement>(null);
  const [problem, setProblem] = useState<Problem | null>(null);

  // A blocked form keeps its explanation visible; nothing is disabled by a state the learner
  // cannot see, so the reason is rendered beside the control, and busy disables every control.
  const blocked = blockedReason !== null;
  const disabled = busy || blocked;

  /**
   * Validates the draft and either focuses the first incomplete control or asks the caller to send.
   * @returns Nothing; the request is the caller's operation.
   */
  const submit = (): void => {
    const found = problemOf(response, assistance);
    setProblem(found);
    // Complete drafts go to the caller, which owns the request; incomplete ones stay here with
    // focus on the first control to fix.
    if (found === null) {
      onSubmit();
      return;
    }
    if (found.control === "response") {
      responseRef.current?.focus();
    } else {
      assistanceRef.current?.focus();
    }
  };

  return (
    <section className={styles.section} aria-labelledby={titleId}>
      <h2 className={styles.sectionTitle} id={titleId}>
        Your response
      </h2>
      <p className={styles.body} id={contextId}>
        <strong>Attempt {attemptNumber}</strong>
        {attemptContext(newAttempt, judgedAttempt)}
      </p>
      <div className={styles.field}>
        <label className={styles.label} htmlFor={responseId}>
          Your response
        </label>
        <p className={styles.hint} id={responseHintId}>
          Write the work that answers the exercise. Your text is stored as data: it is never executed,
          fetched or sent to a shell. This page sets no length limit of its own; the server&rsquo;s
          documented limit is the only ceiling, and it refuses a longer answer with its published
          error code. The server derives the evidence method from what you write, so there is nothing
          to choose here.
        </p>
        <textarea
          aria-describedby={
            problem === null ? responseHintId : `${responseHintId} ${responseId}-error`
          }
          aria-invalid={problem?.control === "response"}
          className={styles.textarea}
          disabled={disabled}
          id={responseId}
          onChange={(event) => {
            setProblem(null);
            onResponseChange(event.target.value);
          }}
          ref={responseRef}
          rows={10}
          value={response}
        />
        {problem?.control === "response" ? (
          <p className={styles.error} id={`${responseId}-error`}>
            {problem.message}
          </p>
        ) : null}
      </div>
      <div className={styles.field}>
        <label className={styles.label} htmlFor={assistanceId}>
          Assistance you received
        </label>
        <p className={styles.hint} id={assistanceHintId}>
          An assisted answer is recorded as supported practice. The classification is the
          server&rsquo;s own value; this page never turns help you received into independent evidence.
        </p>
        <select
          aria-describedby={
            problem === null ? assistanceHintId : `${assistanceHintId} ${assistanceId}-error`
          }
          aria-invalid={problem?.control === "assistance"}
          className={styles.select}
          disabled={disabled}
          id={assistanceId}
          onChange={(event) => {
            const value = choiceOf(event.target.value);
            setProblem(null);
            if (value !== null) {
              onAssistanceChange(value);
            }
          }}
          ref={assistanceRef}
          value={assistance}
        >
          <option value="">Choose how much help you had</option>
          {ASSISTANCE_CHOICES.map((choice) => (
            <option key={choice.value} value={choice.value}>
              {choice.label}
            </option>
          ))}
        </select>
        {problem?.control === "assistance" ? (
          <p className={styles.error} id={`${assistanceId}-error`}>
            {problem.message}
          </p>
        ) : null}
      </div>
      <div className={styles.actions}>
        <button
          className={styles.button}
          disabled={disabled}
          onClick={submit}
          type="button"
        >
          {busy ? "Submitting your attempt" : "Submit this attempt"}
        </button>
      </div>
      {blockedReason === null ? null : (
        <p className={styles.refusal} role="note">
          {blockedReason}
        </p>
      )}
    </section>
  );
}

/**
 * Reports whether a value read from the select is one of the published assistance levels.
 * @param value The select's own value.
 * @returns The level, or null for the empty prompt option.
 */
function choiceOf(value: string): AssistanceLevel | null {
  const match = ASSISTANCE_CHOICES.find((choice) => choice.value === value);
  return match === undefined ? null : match.value;
}
