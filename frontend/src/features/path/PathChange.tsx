/**
 * The change panel inside the path page: state a new weekly availability, review the difference, then
 * approve it or decline it.
 *
 * **A preview is the only way to see a change, and it writes nothing.** The panel offers one control
 * for the learner's new minutes and one optional note, and one `Preview the change` button. The
 * button sends a request only when the minutes are a whole number the contract accepts and differ
 * from the request already previewed against this same path version, so pressing it twice cannot ask
 * the server the same question twice. Nothing is previewed on mount.
 *
 * **The approval is the review.** Once a diff is on screen, the panel renders the reviewed versions
 * beside it — the path, goal and profile versions the preview carried — together with the minutes and
 * note the learner stated, and offers `Approve this change` and `Decline`. The approval repeats
 * exactly those versions, through `usePathChange`, so a change can never be applied against a version
 * the learner did not read.
 *
 * **A decline sends nothing and re-reads nothing.** It discards the local preview, keeps the learner's
 * typed values, and says the path is unchanged, because it is: no request was made.
 *
 * **A stale refusal keeps the review and stops.** When a reviewed version moved on, the preview stays
 * on screen, the approve control is disabled rather than hidden, and the only action offered is
 * reading the path again, which discards the preview and asks the page's own read to run. Every other
 * failure is reported with its typed code and leaves the path untouched.
 *
 * **Nothing here deletes or promises.** The diff's own component states that affected evidence stays
 * addressable, and this panel never turns a removed step or minutes saved into a claim about mastery,
 * hiring or time the learner will certainly have.
 */
import { useId, useState } from "react";
import type { JSX, ReactNode } from "react";
import type { SkillPathVersion } from "../../api/path";
import type { ReadFailure } from "./pathFailure";
import { DiffReview } from "./DiffReview";
import { CHANGE_NOTE_MAX_LENGTH, usePathChange } from "./usePathChange";
import type { PathChangeBody, PathChangeState } from "./usePathChange";
import styles from "./PathPage.module.css";

/** Props of the path-change panel. */
export type PathChangeProps = {
  /** The path version on screen, whose own pins every request carries. */
  readonly path: SkillPathVersion;
  /** Journey the change is stated inside, from the caller's authorised read. */
  readonly journeyId: string;
  /** Session token the two unsafe routes echo, or null while no session is held. */
  readonly csrfToken: string | null;
  /** Receives the path version an approval committed, which the page re-reads. */
  readonly onCommitted: (path: SkillPathVersion) => void;
  /** Re-reads the path when the stale refusal's one action asks for it. */
  readonly onReadRequested: () => void;
  /** Ends the session when a failure proved it is gone. */
  readonly onSessionExpired: () => void;
};

/**
 * Parses the minutes control's text into the integer the contract accepts.
 *
 * The contract's own bound is a whole number of at least zero, so an empty box, a fraction, a
 * negative figure or a stranded character stays `null` and the preview control stays disabled: this
 * panel never rounds, guesses or sends a value the server would refuse.
 * @param stated Text the minutes control holds.
 * @returns The whole number of minutes, or null when the box does not state one.
 */
function minutesOf(stated: string): number | null {
  const trimmed = stated.trim();
  if (!/^\d+$/u.test(trimmed)) {
    return null;
  }
  const value = Number(trimmed);
  return Number.isSafeInteger(value) ? value : null;
}

/**
 * Reads the request a settled state carries, if it carries one.
 * @param state The panel's current state.
 * @returns The body the last call sent, or null while nothing has been sent.
 */
function requestOf(state: PathChangeState): PathChangeBody | null {
  return state.kind === "idle" ? null : state.request;
}

/**
 * Reads the diff a state still holds, if it holds one.
 * @param state The panel's current state.
 * @returns The review to render, or null while no preview has settled.
 */
function reviewOf(state: PathChangeState) {
  return state.kind === "idle" ? null : state.review;
}

/** Props of one labelled failure or refusal alert. */
type ChangeAlertProps = {
  /** Heading naming what was refused and what was not written. */
  readonly title: string;
  /** What the refusal reported, or null for the stale case, which states both versions instead. */
  readonly failure: ReadFailure | null;
  /** The panel's own explanation and its recovery action. */
  readonly children: ReactNode;
};

/**
 * Renders one refusal as an alert the reader meets before the controls.
 *
 * A refusal is never a partial success, so every panel says in its own words that nothing was
 * written. The heading and the facts are the caller's; this component decides only that a refusal is
 * an alert, and names the typed code when there is one so a reader can quote it.
 * @param props The heading, the failure facts and the panel's own explanation and actions.
 * @returns The alert region.
 */
function ChangeAlert({ title, failure, children }: ChangeAlertProps): JSX.Element {
  return (
    <div className={styles.alert} role="alert">
      <h3 className={styles.alertTitle}>{title}</h3>
      {failure === null ? null : (
        <p>
          {failure.code === null
            ? "The request did not reach the server."
            : `The server answered ${failure.code}.`}
        </p>
      )}
      {children}
    </div>
  );
}

/** Props of the reviewed-versions list. */
type ReviewedVersionsProps = {
  /** The body the preview carried: the versions, the minutes and the note the learner stated. */
  readonly request: PathChangeBody;
  /** Identifier prefix of the panel instance. */
  readonly prefix: string;
};

/**
 * Renders the exact versions, minutes and note the preview was computed from.
 *
 * The list is what makes the approval honest: the learner sees the three versions the review pins,
 * so a stale refusal that names a different server version is readable against it.
 * @param props The preview's body and the panel's identifier prefix.
 * @returns The labelled definition list.
 */
function ReviewedVersions({ request, prefix }: ReviewedVersionsProps): JSX.Element {
  const titleId = `${prefix}-reviewed-title`;
  return (
    <section aria-labelledby={titleId} className={styles.changeReviewed}>
      <h4 className={styles.diffTitle} id={titleId}>
        The versions you are reviewing
      </h4>
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Path version</dt>
          <dd className={styles.factValue}>{request.expected_path_version}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Goal version</dt>
          <dd className={styles.factValue}>{request.goal_version}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Skill profile version</dt>
          <dd className={styles.factValue}>{request.profile_version}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Minutes per week you stated</dt>
          <dd className={styles.factValue}>
            {request.availability_minutes === null ? "Not stated" : request.availability_minutes}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Your note</dt>
          <dd className={styles.factValue}>
            {request.note === null ? "None, so none was sent." : request.note}
          </dd>
        </div>
      </dl>
    </section>
  );
}

/**
 * Renders the path-change panel.
 *
 * The panel is mounted once by the path page for a loaded path version, and only there: a journey
 * whose path is not covered renders no change control, because there is no path to change.
 * @param props The loaded path, the journey, the session token and the page's three callbacks.
 * @returns The labelled change region with its form, its review and its refusals.
 */
export function PathChange({
  path,
  journeyId,
  csrfToken,
  onCommitted,
  onReadRequested,
  onSessionExpired,
}: PathChangeProps): JSX.Element {
  const prefix = useId();
  const titleId = `${prefix}-change-title`;
  const minutesId = `${prefix}-minutes`;
  const minutesHintId = `${prefix}-minutes-hint`;
  const noteId = `${prefix}-note`;
  const noteHintId = `${prefix}-note-hint`;
  const [minutes, setMinutes] = useState("");
  const [note, setNote] = useState("");
  const change = usePathChange({
    path,
    journeyId,
    csrfToken,
    onCommitted,
    onReadRequested,
    onSessionExpired,
  });
  const { state, announcement } = change;

  const statedMinutes = minutesOf(minutes);
  const statedNote = note.trim();
  const lastRequest = requestOf(state);
  // A request is new when it names another minutes figure or note, or was built from another path
  // version: re-asking the server an identical question is disabled, and nothing else is.
  const alreadyAsked =
    lastRequest !== null &&
    lastRequest.expected_path_version === path.version &&
    lastRequest.availability_minutes === statedMinutes &&
    (lastRequest.note ?? "") === statedNote;
  const busy = state.kind === "previewing" || state.kind === "applying";
  const previewable =
    csrfToken !== null &&
    statedMinutes !== null &&
    !alreadyAsked &&
    !busy &&
    state.kind !== "stale";
  const review = reviewOf(state);

  return (
    <section aria-labelledby={titleId} className={styles.panel}>
      <h2 className={styles.panelTitle} id={titleId}>
        Change this path
      </h2>
      <p className={styles.body}>
        Tell this page how much time you now have in a week, and it asks the server what the path
        would look like. Asking writes nothing: the steps, evidence and plan stay exactly as they are
        until you approve the difference you were shown.
      </p>
      <p aria-live="polite" className={styles.status} role="status">
        {announcement}
      </p>

      {state.kind === "stale" ? (
        <ChangeAlert failure={null} title="Nothing was changed: a version you reviewed moved on">
          <dl className={styles.facts}>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>Version this request asserted</dt>
              <dd className={styles.factValue}>{state.expectedVersion}</dd>
            </div>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>Version the server reported</dt>
              <dd className={styles.factValue}>
                {state.actualVersion === null ? "Not reported" : state.actualVersion}
              </dd>
            </div>
          </dl>
          <p>
            {state.stage === "preview"
              ? "Your path, goal or skill profile is no longer the version this preview was computed from, so the server refused it and wrote nothing."
              : "Your path, goal or skill profile moved on between the preview and this approval, so the server refused it and wrote nothing."}{" "}
            The difference below is kept on screen for you to read, and it cannot be approved: it
            was computed against a path that is no longer current.
          </p>
          <div className={styles.actions}>
            <button className={styles.secondaryButton} onClick={change.readAgain} type="button">
              Read the path again
            </button>
          </div>
        </ChangeAlert>
      ) : null}

      {state.kind === "preview_failure" ? (
        <ChangeAlert failure={state.failure} title="Your change was not previewed">
          <p>
            Nothing was written: a preview stores no record, and a refused preview stores nothing at
            all. Your path, plan and evidence are exactly as they were.
          </p>
        </ChangeAlert>
      ) : null}

      {state.kind === "apply_failure" ? (
        <ChangeAlert failure={state.failure} title="Your change was not applied">
          <p>
            Nothing was written. The path on this page is still version {path.version}, and the
            difference below was not applied. Previewing the change again is a separate action.
          </p>
        </ChangeAlert>
      ) : null}

      {state.kind === "applied" ? (
        <div className={styles.applied}>
          <h3 className={styles.alertTitle}>Your change was applied</h3>
          <p>
            Path version {state.path.version} is stored, and this page reads it again below. The
            version you reviewed was {state.review.expected_path_version}, and it stays readable: an
            applied change adds a version rather than rewriting the one you had.
          </p>
        </div>
      ) : null}

      {state.kind === "stale" ? null : (
        <div className={styles.changeControls}>
          <div className={styles.field}>
            <label className={styles.label} htmlFor={minutesId}>
              Minutes per week you now have
            </label>
            <input
              aria-describedby={minutesHintId}
              className={styles.numberInput}
              id={minutesId}
              inputMode="numeric"
              min={0}
              onChange={(event) => {
                setMinutes(event.target.value);
              }}
              step={1}
              type="number"
              value={minutes}
            />
            <p className={styles.hint} id={minutesHintId}>
              A whole number of minutes, zero or more. It is the availability the change is reasoned
              from, and it is not a promise about the time your plan will schedule.
            </p>
          </div>
          <div className={styles.field}>
            <label className={styles.label} htmlFor={noteId}>
              Why are you changing it? You can leave this empty.
            </label>
            <textarea
              aria-describedby={noteHintId}
              className={styles.textarea}
              id={noteId}
              maxLength={CHANGE_NOTE_MAX_LENGTH}
              onChange={(event) => {
                setNote(event.target.value);
              }}
              rows={2}
              value={note}
            />
            <p className={styles.hint} id={noteHintId}>
              Your own words, at most {CHANGE_NOTE_MAX_LENGTH} characters. It is recorded with the
              change you approve, or it travels as no note at all.
            </p>
          </div>
          <div className={styles.actions}>
            <button
              className={styles.secondaryButton}
              disabled={!previewable}
              onClick={() => {
                if (statedMinutes !== null) {
                  void change.preview(statedMinutes, note);
                }
              }}
              type="button"
            >
              {state.kind === "previewing" ? "Previewing the change" : "Preview the change"}
            </button>
          </div>
        </div>
      )}

      {review === null || lastRequest === null ? null : (
        <>
          <DiffReview
            added={review.added}
            affectedEvidenceIds={review.affected_evidence_ids}
            affectedRubricIds={review.affected_rubric_ids}
            minutesDelta={review.minutes_delta}
            removed={review.removed}
            reordered={review.reordered}
          />
          <ReviewedVersions prefix={prefix} request={lastRequest} />
          <div className={styles.actions}>
            <button
              className={styles.primaryButton}
              disabled={!change.canApprove}
              onClick={() => {
                void change.approve();
              }}
              type="button"
            >
              {state.kind === "applying" ? "Approving this change" : "Approve this change"}
            </button>
            {change.canApprove ? (
              <button className={styles.secondaryButton} onClick={change.decline} type="button">
                Decline
              </button>
            ) : null}
          </div>
          <p className={styles.hint}>
            Approving applies the difference above and adds a path version. Declining sends nothing
            and re-reads nothing: your path stays exactly as it is.
          </p>
        </>
      )}
    </section>
  );
}
