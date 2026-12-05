import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import type { FormEvent, JSX } from "react";
import { ApiError, createJourney, updateJourney } from "../../api/client";
import type { JourneyDetail } from "../../api/client";
import { useSession } from "../auth/sessionContext";
import { JourneyErrorSummary } from "./JourneyErrorSummary";
import { JourneyFields } from "./JourneyFields";
import type { JourneyFieldIds } from "./JourneyFields";
import {
  clockTime,
  defaultJourneyForm,
  formFromJourney,
  hasJourneyErrors,
  journeySignature,
  savedHorizon,
  toCreatePayload,
  toUpdatePayload,
  todayIso,
  validateJourneyForm,
} from "./journeyConstraints";
import type { JourneyField, JourneyFormValues } from "./journeyConstraints";
import styles from "./JourneyForm.module.css";

/** Delay between the last edit and the autosave request, in milliseconds. */
const AUTOSAVE_DELAY_MS = 800;

/** Text of the status line while a create is in flight. */
const STATUS_CREATING = "Creating your journey…";

/** Text of the status line while a replacement is in flight. */
const STATUS_SAVING = "Saving your changes…";

/** Text of the status line after a write the server refused. */
const STATUS_FAILED = "Save failed";

/** Text of the status line when a stale version stopped the autosave. */
const STATUS_CONFLICT = "Save stopped: the journey changed elsewhere";

/** Text of the status line before a new journey has been created. */
const STATUS_NOT_CREATED = "Not saved yet";

/**
 * What the editor is doing, as one closed set.
 *
 * `conflict` is separate from `failed`: a stale version is not a rejected save but a save the client
 * must not repeat until the reader chooses to reload, so it needs its own state and its own action.
 */
type SavePhase = "idle" | "creating" | "saving" | "failed" | "conflict";

/** Why autosave is holding still, or `null` when it is allowed to run. */
type BlockReason = "conflict" | "csrf";

/** What the form starts from: no journey yet, or the saved journey it resumes. */
export type JourneyEditorSource =
  | { kind: "new" }
  | { kind: "resumed"; journey: JourneyDetail };

/** Props of the journey constraint editor. */
export type JourneyFormProps = {
  /** Initial values: an empty form or the saved journey's constraints. */
  source: JourneyEditorSource;
  /** Reports that a create was refused because the account already has an active journey. */
  onActiveJourneyExists(): void;
  /** Publishes the authoritative revision returned by a successful write. */
  onSaved(detail: JourneyDetail): void;
  /** Reloads the saved journey after a version conflict, discarding the unsaved edits. */
  onReloadSaved(): void;
};

/**
 * Describes the state the status line reports.
 * @param phase Current save phase.
 * @param created Whether the journey exists on the server yet.
 * @param dirty Whether the form differs from the last saved values.
 * @param saved When and at which version the server last confirmed a write.
 * @returns One sentence the status line renders.
 */
function describeStatus(
  phase: SavePhase,
  created: boolean,
  dirty: boolean,
  saved: { at: string | null; version: number } | null,
): string {
  switch (phase) {
    case "creating":
      return STATUS_CREATING;
    case "saving":
      return STATUS_SAVING;
    case "failed":
      return STATUS_FAILED;
    case "conflict":
      return STATUS_CONFLICT;
    case "idle":
      if (!created) {
        return STATUS_NOT_CREATED;
      }
      if (dirty) {
        return "Unsaved changes";
      }
      if (saved === null) {
        return "Saved";
      }
      return saved.at === null
        ? `Saved (version ${String(saved.version)})`
        : `Saved at ${saved.at} (version ${String(saved.version)})`;
  }
}

/**
 * Describes the journey a resumed form was rebuilt from.
 *
 * The week count is the server's own derived horizon: a duration-bound journey reports the weeks it
 * was saved with, and a deadline-bound journey reports the study weeks the server derived from the
 * deadline, including a partial final week. The form never recomputes either from the dates.
 * @param journey Journey document the editor resumed from.
 * @returns A sentence for the resume note.
 */
function describeResume(journey: JourneyDetail): string {
  const horizon = savedHorizon(journey);
  const weeks = `${String(horizon.weeks)} study ${horizon.weeks === 1 ? "week" : "weeks"}`;
  const base =
    "Resuming your journey. Every value below is the one the server saved, and each change is " +
    "saved automatically.";
  if (journey.constraints.target_date === null || journey.constraints.target_date === undefined) {
    return `${base} The saved journey spans ${weeks}.`;
  }
  return horizon.partialFinalWeek
    ? `${base} The deadline works out as ${weeks}, and the final week is partial.`
    : `${base} The deadline works out as ${weeks}.`;
}

/**
 * The journey constraint form.
 *
 * A first submit creates the journey with `POST`, and from then on every edit autosaves through
 * `PATCH` with the version the client last read, after an 800 ms pause. Each attempt carries one
 * idempotency key: it is reused while that exact payload is retried after a transport failure, so a
 * retry replays the original commit rather than creating or writing twice, and it is dropped as
 * soon as the server answers.
 *
 * Three refusals are handled differently because they mean different things. A 401 ends the session
 * and sends the reader to the sign-in page with an explanation. A 403 keeps every value in the form,
 * stops autosave and asks the reader to sign in again, because their session is still valid but the
 * request was refused. A 409 `STALE_VERSION` keeps the edits, stops autosave and offers to reload
 * the saved journey, so a newer version is never overwritten silently.
 * @param props Initial source, and the recovery actions the page owns.
 * @returns The constraint form and its status and alert regions.
 */
export function JourneyForm({
  source,
  onActiveJourneyExists,
  onReloadSaved,
  onSaved,
}: JourneyFormProps): JSX.Element {
  const { session, expireSession } = useSession();
  const csrfToken = session === null ? null : session.csrf_token;

  // The values the editor started from are a snapshot: the component is remounted by the page when
  // a different journey arrives, so this state never has to follow a changing prop.
  const [initial] = useState(() => {
    if (source.kind === "resumed") {
      const startValues = formFromJourney(source.journey);
      return {
        values: startValues,
        journeyId: source.journey.journey_id,
        version: source.journey.version,
        saved: { at: clockTime(source.journey.updated_at), version: source.journey.version },
      };
    }
    return {
      values: defaultJourneyForm(todayIso(new Date())),
      journeyId: null,
      version: null,
      saved: null,
    };
  });

  const [values, setValues] = useState<JourneyFormValues>(initial.values);
  const [journeyId, setJourneyId] = useState<string | null>(initial.journeyId);
  const [version, setVersion] = useState<number | null>(initial.version);
  const [saved, setSaved] = useState<{ at: string | null; version: number } | null>(
    initial.saved,
  );
  const [savedSignature, setSavedSignature] = useState<string | null>(
    initial.saved === null ? null : journeySignature(initial.values),
  );
  const [phase, setPhase] = useState<SavePhase>("idle");
  const [failure, setFailure] = useState<string | null>(null);
  const [retryable, setRetryable] = useState(false);
  const [blocked, setBlocked] = useState<BlockReason | null>(null);
  const [showErrors, setShowErrors] = useState(false);
  const [focusRequest, setFocusRequest] = useState(0);

  const prefix = useId();
  const ids = useMemo<JourneyFieldIds>(
    () => ({
      mode: `${prefix}-mode`,
      startsOn: `${prefix}-starts-on`,
      horizon: `${prefix}-horizon`,
      durationWeeks: `${prefix}-duration-weeks`,
      targetDate: `${prefix}-target-date`,
      finalWeekCapacityMinutes: `${prefix}-final-week-capacity`,
      hoursPerWeek: `${prefix}-hours-per-week`,
      totalCapHours: `${prefix}-total-cap-hours`,
    }),
    [prefix],
  );

  const summaryRef = useRef<HTMLDivElement>(null);
  const pendingKey = useRef<{ signature: string; key: string } | null>(null);

  const today = todayIso(new Date());
  // A resumed journey keeps its saved dates as the baseline: the start date is legitimately in the
  // past after the first day, and the exact saved value must stay saveable.
  const errors = validateJourneyForm(values, today, initial.values);
  const invalid = hasJourneyErrors(errors);
  const created = journeyId !== null;
  const dirty = savedSignature !== null && journeySignature(values) !== savedSignature;
  const busy = phase === "creating" || phase === "saving";
  // Messages are shown once the reader submits, and also as soon as an invalid field is the reason
  // a created journey cannot autosave. Deriving it keeps the rule out of an effect.
  const errorsVisible = showErrors || (created && dirty && invalid);

  /**
   * Returns the idempotency key of this payload, creating one for the first attempt.
   *
   * The key is remembered against the payload signature, so a retry after a transport failure — or
   * the same submit pressed twice — presents the key the server may already have committed, while a
   * changed payload gets a fresh one.
   * @param signature Signature of the payload the attempt will send.
   * @returns The key for this attempt.
   */
  const keyFor = useCallback((signature: string): string => {
    const pending = pendingKey.current;
    if (pending !== null && pending.signature === signature) {
      return pending.key;
    }
    const key = crypto.randomUUID();
    pendingKey.current = { signature, key };
    return key;
  }, []);

  /**
   * Turns a refused write into the state and text the form shows.
   *
   * A transport failure proves nothing about the commit, so the pending key is kept and the reader
   * can retry the same payload. A server answer settles the attempt, so the key is dropped. A 401
   * ends the session; a 403 stops autosave without ending it, because the session is still valid;
   * a stale version stops autosave and offers the reload instead of overwriting.
   * @param error Rejection reason of the write, still unknown until narrowed here.
   */
  const handleFailure = useCallback(
    (error: unknown): void => {
      if (!(error instanceof ApiError)) {
        setPhase("failed");
        setRetryable(true);
        setFailure("The save did not reach the server. Your changes are still here; try again.");
        return;
      }
      pendingKey.current = null;
      if (error.status === 401) {
        setPhase("idle");
        setFailure(null);
        expireSession();
        return;
      }
      if (error.status === 403) {
        setBlocked("csrf");
        setRetryable(false);
        setPhase("failed");
        setFailure(
          "The server rejected this request's security token. Sign out and sign in again; " +
            "nothing you entered has been lost.",
        );
        return;
      }
      if (error.code === "STALE_VERSION") {
        setBlocked("conflict");
        setRetryable(false);
        setPhase("conflict");
        setFailure(error.message);
        return;
      }
      setRetryable(error.retryable);
      setPhase("failed");
      setFailure(error.message);
    },
    [expireSession],
  );

  /**
   * Creates the journey on the server and adopts the version it committed.
   * @param valuesToSave Validated form values to send.
   */
  const create = useCallback(
    async (valuesToSave: JourneyFormValues): Promise<void> => {
      if (csrfToken === null) {
        expireSession();
        return;
      }
      const signature = journeySignature(valuesToSave);
      const key = keyFor(signature);
      setPhase("creating");
      setFailure(null);
      try {
        const payload = toCreatePayload(valuesToSave);
        const detail = await createJourney(payload, {
          csrfToken,
          idempotencyKey: key,
        });
        onSaved(detail);
        pendingKey.current = null;
        setJourneyId(detail.journey_id);
        setVersion(detail.version);
        setSaved({ at: clockTime(detail.updated_at), version: detail.version });
        setSavedSignature(signature);
        setFailure(null);
        setPhase("idle");
      } catch (error: unknown) {
        if (error instanceof ApiError && error.status === 422 && error.code === "POLICY_REJECTED") {
          // The account already has an active journey. The page reloads it through the list and
          // detail routes and prefills this form, so the reader recovers instead of dead-ending.
          pendingKey.current = null;
          setPhase("idle");
          setFailure(null);
          onActiveJourneyExists();
          return;
        }
        handleFailure(error);
      }
    },
    [csrfToken, expireSession, keyFor, handleFailure, onActiveJourneyExists, onSaved],
  );

  /**
   * Replaces the saved journey with the form's current values.
   * @param valuesToSave Validated form values to send.
   */
  const save = useCallback(
    async (valuesToSave: JourneyFormValues): Promise<void> => {
      if (journeyId === null || version === null) {
        return;
      }
      if (csrfToken === null) {
        expireSession();
        return;
      }
      const signature = journeySignature(valuesToSave);
      const key = keyFor(signature);
      setPhase("saving");
      setFailure(null);
      try {
        const payload = toUpdatePayload(valuesToSave, version);
        const detail = await updateJourney(journeyId, payload, { csrfToken, idempotencyKey: key });
        onSaved(detail);
        pendingKey.current = null;
        setVersion(detail.version);
        setSaved({ at: clockTime(detail.updated_at), version: detail.version });
        setSavedSignature(signature);
        setFailure(null);
        setPhase("idle");
      } catch (error: unknown) {
        handleFailure(error);
      }
    },
    [journeyId, version, csrfToken, expireSession, keyFor, handleFailure, onSaved],
  );

  // One debounced save per editing pause: every change restarts the timer, a blocked or in-flight
  // state schedules nothing, and an invalid form waits for the reader instead of asking the server.
  useEffect(() => {
    if (!created || !dirty || invalid || blocked !== null || phase !== "idle") {
      return;
    }
    const timer = window.setTimeout(() => {
      void save(values);
    }, AUTOSAVE_DELAY_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [created, dirty, invalid, blocked, phase, values, save]);

  // Focus moves after the render that inserts the summary, so the element exists when it is
  // focused. Without this, a refused submit would leave focus on the button with no explanation.
  useEffect(() => {
    if (focusRequest > 0) {
      summaryRef.current?.focus();
    }
  }, [focusRequest]);

  /**
   * Applies a change to the form.
   *
   * Editing clears a plain save failure so the next debounce can try again; it never clears a
   * conflict or a rejected security token, because those need the action the alert offers.
   * @param update Values to replace, keyed by field.
   */
  const changeValues = useCallback(
    (update: Partial<JourneyFormValues>): void => {
      setValues((previous) => ({ ...previous, ...update }));
      if (blocked === null && phase === "failed") {
        setPhase("idle");
        setFailure(null);
        setRetryable(false);
      }
    },
    [blocked, phase],
  );

  /**
   * Moves focus to one control from the error summary.
   *
   * The control is found by the identifier the form rendered for it, so the summary does not have to
   * hold a ref to every field. Activating a summary entry therefore behaves like following its
   * fragment link, with the focus moved here as well for browsers that only scroll.
   * @param field Field whose control receives focus.
   */
  const focusField = useCallback(
    (field: JourneyField): void => {
      document.getElementById(ids[field])?.focus();
    },
    [ids],
  );

  /**
   * Validates on submit and either reports the errors or performs the write.
   * @param event Submission of the form.
   */
  const handleSubmit = (event: FormEvent<HTMLFormElement>): void => {
    event.preventDefault();
    setShowErrors(true);
    if (invalid) {
      setFocusRequest((previous) => previous + 1);
      return;
    }
    if (!created) {
      void create(values);
      return;
    }
    if (dirty && blocked === null) {
      void save(values);
    }
  };

  /**
   * Retries the write that failed, with the payload the form currently holds.
   */
  const retry = (): void => {
    if (blocked !== null) {
      return;
    }
    if (created) {
      void save(values);
      return;
    }
    void create(values);
  };

  return (
    <>
      {source.kind === "resumed" ? (
        <p className={styles.resumeNote}>{describeResume(source.journey)}</p>
      ) : null}

      <div className={styles.statusBar}>
        <p className={styles.status} role="status">
          {describeStatus(phase, created, dirty, saved)}
        </p>
      </div>

      {blocked === "conflict" ? (
        <div className={styles.alert} role="alert">
          <p className={styles.alertTitle}>This journey changed after you opened it</p>
          <p>{failure ?? "The saved journey is at a newer version than this form."}</p>
          <p>
            Your edits are still in the form and have not been saved. Reload the saved journey to
            start again from the current version.
          </p>
          <div className={styles.alertActions}>
            <button className={styles.button} onClick={onReloadSaved} type="button">
              Reload the saved journey
            </button>
          </div>
        </div>
      ) : null}

      {phase === "failed" ? (
        <div className={styles.alert} role="alert">
          <p className={styles.alertTitle}>
            {blocked === "csrf" ? "The request was refused" : "Your changes were not saved"}
          </p>
          <p>{failure}</p>
          {retryable ? (
            <div className={styles.alertActions}>
              <button className={styles.button} onClick={retry} type="button">
                Try again
              </button>
            </div>
          ) : null}
        </div>
      ) : null}

      <form aria-busy={busy} className={styles.form} noValidate onSubmit={handleSubmit}>
        <JourneyErrorSummary
          errors={errorsVisible ? errors : {}}
          fieldId={(field) => ids[field]}
          onSelect={focusField}
          summaryRef={summaryRef}
        />
        <JourneyFields
          errors={errors}
          ids={ids}
          onValueChange={changeValues}
          showErrors={errorsVisible}
          today={today}
          values={values}
        />
        <div className={styles.actions}>
          <button className={styles.button} disabled={busy || (created && !dirty)} type="submit">
            {created ? "Save now" : "Create journey"}
          </button>
          {created ? (
            <span className={styles.hint}>Changes are saved automatically.</span>
          ) : (
            <span className={styles.hint}>Nothing is sent until you choose Create journey.</span>
          )}
        </div>
      </form>
    </>
  );
}
