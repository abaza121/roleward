/**
 * Journey data controls: the danger zone for one journey and for each of its sources.
 *
 * The region states what a journey deletion removes and what survives *before* it offers any action,
 * and it states policy rather than a live count: a reader sees the counts the server returns in the
 * receipt, never a number this page computed.
 *
 * Three facts drive the copy and the controls:
 *
 * * **The profile survives a journey deletion.** It is the learner's one durable onboarding record,
 *   so the danger zone says so in the same breath as what is removed, and a reader is never left to
 *   discover it in a receipt.
 * * **The goal, the path and the evidence go with the journey.** They are journey data, so the
 *   consequence text names them.
 * * **A source deletion removes retrieval material, not evidence.** It takes away the stored text,
 *   its passages and their index rows, and every attempt and evaluation the learner proved stays.
 *   The receipt says the historical citation is no longer available instead of implying it resolved.
 *
 * The expected version is what makes each action safe: the journey version and the source version
 * come from the metadata read, they are shown to the reader, and they travel with the request. A
 * stale refusal keeps the typed confirmation, reports both numbers and offers one explicit reload.
 * It never deletes a second time on its own.
 *
 * States are announced rather than colour-coded: pending is a polite status, a refusal is an alert
 * that names the closed code, and a completed deletion renders the receipt as durable evidence.
 */
import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { JSX } from "react";
import { ApiError, getJourney, listJourneys } from "../../api/client";
import type { ApiErrorCode, ApiErrorDetails, JourneyDetail } from "../../api/client";
import { deleteJourney, deleteSource } from "../../api/journeyData";
import type { JourneyDeletionReceipt, SourceDeletionReceipt } from "../../api/journeyData";
import { listJourneyInputs } from "../../api/i1Inputs";
import type { InputMetadata } from "../../api/i1Inputs";
import { useSession } from "../auth/sessionContext";
import styles from "./AccountData.module.css";

/** Identifier of this region inside the data page, so the page copy can link to it. */
const SECTION_ID = "journey-deletion";

/** Fixed phrase a reader types to confirm deleting a journey, used when the title is unknown. */
const JOURNEY_CONFIRMATION_FALLBACK = "delete this journey";

/** One reported failure, reduced to the facts the region renders. */
type Failure = {
  /** Closed error code the failure published, or null when the answer was not a typed failure. */
  readonly code: ApiErrorCode | null;
  /** Safe explanation shown to the reader: the server's message or this client's fixed sentence. */
  readonly message: string;
  /** Whether the server said the same request may succeed later. */
  readonly retryable: boolean;
};

/** The journey metadata the region renders, or the state of the read that would provide it. */
type JourneyState =
  | { readonly status: "reading" }
  | { readonly status: "ready"; readonly journey: JourneyDetail; readonly sources: readonly InputMetadata[] }
  | { readonly status: "failed"; readonly failure: Failure };

/** Step of the journey deletion flow. */
type JourneyDeletionState =
  | { readonly kind: "closed" }
  | { readonly kind: "confirming" }
  | { readonly kind: "pending" }
  | {
      readonly kind: "stale";
      readonly expectedVersion: number;
      readonly actualVersion: number | null;
      readonly message: string;
    }
  | { readonly kind: "refused"; readonly failure: Failure }
  | { readonly kind: "complete"; readonly receipt: JourneyDeletionReceipt };

/** Step of one source's deletion flow, keyed by the source it addresses. */
type SourceDeletionState =
  | { readonly kind: "closed" }
  | { readonly kind: "confirming" }
  | { readonly kind: "pending" }
  | {
      readonly kind: "stale";
      readonly expectedVersion: number;
      readonly actualVersion: number | null;
      readonly message: string;
    }
  | { readonly kind: "refused"; readonly failure: Failure }
  | { readonly kind: "complete"; readonly receipt: SourceDeletionReceipt };

/** Text shown when a read failed for a reason the server did not type. */
const READ_FAILURE =
  "The journey's own data could not be read, so these controls are unavailable. Nothing has been " +
  "deleted.";

/** Text shown when a deletion failed without a documented failure. */
const DELETION_UNKNOWN_FAILURE =
  "The deletion request received no documented answer, so this page cannot confirm what the server " +
  "did. No receipt was returned, and the receipt is the only evidence a deletion leaves.";

/**
 * Reduces one caught failure to the facts the region renders.
 * @param error Rejection reason from the request, still unknown until narrowed here.
 * @param fallback Fixed client sentence for a failure the server did not type.
 * @returns The failure facts the region renders.
 */
function failureOf(error: unknown, fallback: string): Failure {
  if (error instanceof ApiError) {
    return { code: error.code, message: error.message, retryable: error.retryable };
  }
  return { code: null, message: fallback, retryable: true };
}

/**
 * Reads the stored version a stale refusal reported.
 * @param details Structured facts of the failure envelope; keys are limited to D-06's allowlist.
 * @returns The integer the server reported, or null when it published none.
 */
function actualVersionOf(details: ApiErrorDetails): number | null {
  const value = details["actual_version"];
  return typeof value === "number" && Number.isInteger(value) && value >= 1 ? value : null;
}

/**
 * Reports whether a caught failure is the stale-version refusal.
 * @param error Rejection reason from the request.
 * @returns True when the server refused the expected version.
 */
function isStale(error: unknown): error is ApiError {
  return error instanceof ApiError && error.code === "STALE_VERSION";
}

/**
 * Renders the journey data danger zone: the journey's metadata, its sources and two deletions.
 * @returns The region, with a per-source action and a journey deletion section.
 */
export function JourneyData(): JSX.Element {
  const titleId = useId();
  const journeyStepRef = useRef<HTMLDivElement>(null);
  const { session } = useSession();
  const csrfToken = session?.csrf_token ?? null;
  const [journey, setJourney] = useState<JourneyState>({ status: "reading" });
  const [journeyDeletion, setJourneyDeletion] = useState<JourneyDeletionState>({ kind: "closed" });
  const [typedJourney, setTypedJourney] = useState("");
  const [sourceStates, setSourceStates] = useState<Readonly<Record<string, SourceDeletionState>>>({});
  const [typedSource, setTypedSource] = useState<Readonly<Record<string, string>>>({});
  const mounted = useRef(true);

  // A response that arrives after the region unmounts must not write state.
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  /**
   * Reads the journey and its sources once, on mount.
   *
   * The journey list is the one route that reports the journey version and the sources are the
   * journey's own metadata-only input list, so both expected versions come from the server rather
   * than from a value this page remembered.
   */
  const read = useCallback(async (): Promise<void> => {
    setJourney({ status: "reading" });
    try {
      const journeys = await listJourneys();
      const summary = journeys[0];
      if (summary === undefined) {
        if (mounted.current) {
          setJourney({
            status: "failed",
            failure: { code: "NOT_FOUND", message: READ_FAILURE, retryable: false },
          });
        }
        return;
      }
      const [detail, sources] = await Promise.all([
        getJourney(summary.journey_id),
        listJourneyInputs(summary.journey_id),
      ]);
      if (mounted.current) {
        setJourney({ status: "ready", journey: detail, sources });
      }
    } catch (error: unknown) {
      if (mounted.current) {
        setJourney({ status: "failed", failure: failureOf(error, READ_FAILURE) });
      }
    }
  }, []);

  useEffect(() => {
    void read();
  }, [read]);

  // The confirmation step is a different set of controls, so focus moves to its explanation rather
  // than to the destructive action.
  useEffect(() => {
    if (journeyDeletion.kind === "confirming") {
      journeyStepRef.current?.focus();
    }
  }, [journeyDeletion.kind]);

  /**
   * Sends the one journey deletion when the typed confirmation matches.
   * @param journeyId Journey to delete.
   * @param expectedVersion Journey version the metadata read reported.
   */
  const sendJourneyDeletion = async (
    journeyId: string,
    expectedVersion: number,
  ): Promise<void> => {
    setJourneyDeletion({ kind: "pending" });
    try {
      const receipt = await deleteJourney({ journeyId, csrfToken: csrfToken ?? "", expectedVersion });
      if (mounted.current) {
        setJourneyDeletion({ kind: "complete", receipt });
      }
    } catch (error: unknown) {
      if (!mounted.current) {
        return;
      }
      if (isStale(error)) {
        setJourneyDeletion({
          kind: "stale",
          expectedVersion,
          actualVersion: actualVersionOf(error.details),
          message: error.message,
        });
        return;
      }
      setJourneyDeletion({
        kind: "refused",
        failure: failureOf(error, DELETION_UNKNOWN_FAILURE),
      });
    }
  };

  /**
   * Sends the one source deletion for a source.
   * @param journeyId Journey the source belongs to.
   * @param sourceId Source to delete.
   * @param expectedVersion Source version the metadata read reported.
   */
  const sendSourceDeletion = async (
    journeyId: string,
    sourceId: string,
    expectedVersion: number,
  ): Promise<void> => {
    setSourceStates((current) => ({ ...current, [sourceId]: { kind: "pending" } }));
    try {
      const receipt = await deleteSource({
        journeyId,
        sourceId,
        csrfToken: csrfToken ?? "",
        expectedVersion,
      });
      if (mounted.current) {
        setSourceStates((current) => ({ ...current, [sourceId]: { kind: "complete", receipt } }));
      }
    } catch (error: unknown) {
      if (!mounted.current) {
        return;
      }
      if (isStale(error)) {
        setSourceStates((current) => ({
          ...current,
          [sourceId]: {
            kind: "stale",
            expectedVersion,
            actualVersion: actualVersionOf(error.details),
            message: error.message,
          },
        }));
        return;
      }
      setSourceStates((current) => ({
        ...current,
        [sourceId]: { kind: "refused", failure: failureOf(error, DELETION_UNKNOWN_FAILURE) },
      }));
    }
  };

  const state = journey.status;
  const ready = journey.status === "ready" ? journey : null;
  const confirmationPhrase = ready === null ? JOURNEY_CONFIRMATION_FALLBACK : ready.journey.title;
  const journeyEnabled =
    ready !== null &&
    csrfToken !== null &&
    journeyDeletion.kind === "confirming" &&
    typedJourney === confirmationPhrase;

  return (
    <section aria-labelledby={titleId} className={styles.section} id={SECTION_ID}>
      <h2 className={styles.title} id={titleId}>
        Delete a journey or a source
      </h2>
      <p className={styles.body}>
        Deleting your journey removes the journey itself and everything derived from it: its goal,
        its learning path, its step progress, its plans, source packs, passages, notebooks, lessons,
        tutor sessions, attempts, evaluations, evidence, projections and exports. Deleting one source
        removes that source&rsquo;s stored text, the passages cut from it and their search index rows;
        it leaves every attempt and evaluation you have already had judged.
      </p>
      <p className={styles.body}>
        <strong>Your skill profile survives.</strong> It is your one durable record of the skills you
        stated at the start, it belongs to your account rather than to this journey, and only deleting
        your account removes it.
      </p>
      <p className={styles.body}>
        Nothing here counts your stored data. The counts appear only in the receipt the server returns
        after a deletion, and that receipt is the evidence that the transaction ran.
      </p>

      {state === "reading" ? (
        <p className={styles.body} role="status">
          Reading this journey and its sources. Nothing has been sent.
        </p>
      ) : null}
      {journey.status === "failed" ? (
        <div className={styles.alert} role="alert">
          <p className={styles.noticeTitle}>The journey could not be read</p>
          <p>{journey.failure.message}</p>
        </div>
      ) : null}

      {ready === null ? null : (
        <>
          <dl className={styles.evidence}>
            <div className={styles.evidenceRow}>
              <dt className={styles.evidenceTerm}>Journey</dt>
              <dd className={styles.evidenceValue}>{ready.journey.title}</dd>
            </div>
            <div className={styles.evidenceRow}>
              <dt className={styles.evidenceTerm}>Status</dt>
              <dd className={styles.evidenceValue}>{ready.journey.status}</dd>
            </div>
            <div className={styles.evidenceRow}>
              <dt className={styles.evidenceTerm}>Journey version</dt>
              <dd className={styles.evidenceValue}>
                <strong>{String(ready.journey.version)}</strong>
              </dd>
            </div>
          </dl>

          <h3 className={styles.title}>Sources</h3>
          {ready.sources.length === 0 ? (
            <p className={styles.body}>
              This journey holds no source. A source you add appears here with its own delete action.
            </p>
          ) : (
            <ul className={styles.body}>
              {ready.sources.map((source) => (
                <li key={source.input_id}>
                  <SourceRow
                    journeyId={ready.journey.journey_id}
                    source={source}
                    state={sourceStates[source.input_id] ?? { kind: "closed" }}
                    typed={typedSource[source.input_id] ?? ""}
                    onTyped={(next) => {
                      setTypedSource((current) => ({ ...current, [source.input_id]: next }));
                    }}
                    onOpen={() => {
                      setTypedSource((current) => ({ ...current, [source.input_id]: "" }));
                      setSourceStates((current) => ({
                        ...current,
                        [source.input_id]: { kind: "confirming" },
                      }));
                    }}
                    onCancel={() => {
                      setSourceStates((current) => ({
                        ...current,
                        [source.input_id]: { kind: "closed" },
                      }));
                    }}
                    onDelete={sendSourceDeletion}
                  />
                </li>
              ))}
            </ul>
          )}

          <h3 className={styles.title}>Delete this journey</h3>
          {journeyDeletion.kind === "complete" ? (
            <div className={styles.complete}>
              <div className={styles.completeNotice} role="status" aria-live="polite">
                <p className={styles.noticeTitle}>The journey was deleted</p>
                <p>
                  The receipt below is the server&rsquo;s evidence: one count per stored family, the
                  deletion time and the receipt&rsquo;s own hash. Your skill profile was kept.
                </p>
              </div>
              <ReceiptTable receipt={journeyDeletion.receipt} caption="Rows the server removed, by stored family" />
            </div>
          ) : journeyDeletion.kind === "confirming" ||
            journeyDeletion.kind === "pending" ||
            journeyDeletion.kind === "stale" ||
            journeyDeletion.kind === "refused" ? (
            <div
              className={styles.step}
              aria-labelledby={`${titleId}-journey-step`}
              ref={journeyStepRef}
              role="group"
              tabIndex={-1}
            >
              <p className={styles.stepIntro} id={`${titleId}-journey-step`}>
                This is the confirmation step, and nothing has been sent. Deleting this journey
                removes the goal and the path with it and cannot be undone from this page. Your skill
                profile is not part of the deletion.
              </p>
              <JourneyNotice state={journeyDeletion} />
              <div className={styles.field}>
                <label className={styles.label} htmlFor={`${titleId}-journey-confirm`}>
                  Type the journey title to confirm
                </label>
                <p className={styles.hint} id={`${titleId}-journey-hint`}>
                  The exact title is <strong>{confirmationPhrase}</strong>. The comparison trims
                  nothing and changes no letter case.
                </p>
                <input
                  aria-describedby={`${titleId}-journey-hint`}
                  aria-invalid={typedJourney.length > 0 && typedJourney !== confirmationPhrase}
                  autoComplete="off"
                  className={styles.input}
                  disabled={journeyDeletion.kind === "pending"}
                  id={`${titleId}-journey-confirm`}
                  onChange={(event) => {
                    setTypedJourney(event.target.value);
                  }}
                  spellCheck={false}
                  type="text"
                  value={typedJourney}
                />
              </div>
              <p className={styles.generation}>
                Journey version: <strong>{String(ready.journey.version)}</strong>. The server refuses
                this deletion if the journey moved on since that number was read.
              </p>
              <div className={styles.actions}>
                <button
                  className={styles.secondaryButton}
                  disabled={journeyDeletion.kind === "pending"}
                  onClick={() => {
                    setTypedJourney("");
                    setJourneyDeletion({ kind: "closed" });
                  }}
                  type="button"
                >
                  Cancel
                </button>
                <button
                  className={styles.dangerButton}
                  disabled={!journeyEnabled}
                  onClick={() => {
                    void sendJourneyDeletion(ready.journey.journey_id, ready.journey.version);
                  }}
                  type="button"
                >
                  Delete this journey and its derived data
                </button>
              </div>
              <p className={styles.warning}>
                The destructive action is not the default: it stays disabled until the exact title is
                typed, and a refusal keeps it disabled until you read the journey again.
              </p>
            </div>
          ) : (
            <div>
              <p className={styles.body}>
                Deleting this journey is a two-step control. Opening the confirmation sends nothing;
                the deletion runs only after you type the journey title and activate the destructive
                action. Your skill profile survives either way.
              </p>
              <button
                className={styles.secondaryButton}
                onClick={() => {
                  setTypedJourney("");
                  setJourneyDeletion({ kind: "confirming" });
                }}
                type="button"
              >
                Open the journey deletion confirmation
              </button>
            </div>
          )}
        </>
      )}
    </section>
  );
}

/**
 * Renders one source with its own delete action and confirmation.
 * @param props The source, its version, its flow state and the four callbacks.
 * @returns The row's content: the source metadata and its delete control.
 */
function SourceRow({
  journeyId,
  source,
  state,
  typed,
  onTyped,
  onOpen,
  onCancel,
  onDelete,
}: {
  readonly journeyId: string;
  readonly source: InputMetadata;
  readonly state: SourceDeletionState;
  readonly typed: string;
  readonly onTyped: (next: string) => void;
  readonly onOpen: () => void;
  readonly onCancel: () => void;
  readonly onDelete: (journeyId: string, sourceId: string, expectedVersion: number) => Promise<void>;
}): JSX.Element {
  const inputId = `source-confirm-${source.input_id}`;
  // The fixed phrase is the confirmation for a source: its title is a learner-authored label, and
  // asking for it back would make an already-typed phrase depend on stored metadata that can change.
  const confirmation = SOURCE_CONFIRMATION_PHRASE;
  const matches = typed === confirmation;

  if (state.kind === "complete") {
    return (
      <div>
        <p role="status" aria-live="polite">
          The source <strong>{source.title}</strong> was deleted. Its stored text, its passages and
          their search index rows are gone, and a citation that quoted one of its passages is no
          longer available. Attempts and evaluations are untouched.
        </p>
        <p>
          Passages removed: <strong>{String(state.receipt.removed_passages)}</strong>; source records
          removed: <strong>{String(state.receipt.removed_records)}</strong>; citations available:{" "}
          <strong>{String(state.receipt.citations_available)}</strong>.
        </p>
      </div>
    );
  }

  return (
    <div>
      <p>
        <strong>{source.title}</strong> — {source.kind}, version{" "}
        <strong>{String(source.version)}</strong>, {String(source.byte_count)} bytes.
      </p>
      {state.kind === "closed" ? (
        <button className={styles.secondaryButton} onClick={onOpen} type="button">
          Delete source
        </button>
      ) : (
        <div className={styles.step} role="group" aria-labelledby={inputId}>
          <p className={styles.stepIntro} id={inputId}>
            Deleting this source removes its stored text, the passages cut from it and their search
            index rows. A citation that quoted one of those passages becomes unavailable. Your
            attempts and evaluations are not removed.
          </p>
          <SourceNotice state={state} />
          <div className={styles.field}>
            <label className={styles.label} htmlFor={`${inputId}-field`}>
              Type {confirmation} to confirm
            </label>
            <input
              autoComplete="off"
              className={styles.input}
              disabled={state.kind === "pending"}
              id={`${inputId}-field`}
              onChange={(event) => {
                onTyped(event.target.value);
              }}
              spellCheck={false}
              type="text"
              value={typed}
            />
          </div>
          <p className={styles.generation}>
            Source version: <strong>{String(source.version)}</strong>. The server refuses this
            deletion if the source moved on since that number was read.
          </p>
          <div className={styles.actions}>
            <button
              className={styles.secondaryButton}
              disabled={state.kind === "pending"}
              onClick={onCancel}
              type="button"
            >
              Cancel
            </button>
            <button
              className={styles.dangerButton}
              disabled={!matches || state.kind === "pending"}
              onClick={() => {
                void onDelete(journeyId, source.input_id, source.version);
              }}
              type="button"
            >
              Delete this source
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

/** The fixed phrase a reader types to confirm deleting one source. */
const SOURCE_CONFIRMATION_PHRASE = "delete this source";

/**
 * Renders the announced notice of one journey deletion state.
 * @param props The flow state to explain.
 * @returns The notice region, or null for a state that needs none.
 */
function JourneyNotice({ state }: { readonly state: JourneyDeletionState }): JSX.Element | null {
  if (state.kind === "pending") {
    return (
      <div className={styles.pendingNotice} role="status" aria-live="polite">
        <p className={styles.noticeTitle}>The journey deletion is running</p>
        <p>
          Every control here is disabled until the server answers. Nothing is reported as deleted
          before the receipt arrives, and this page sends no second request.
        </p>
      </div>
    );
  }
  if (state.kind === "stale") {
    return (
      <div className={styles.alert} role="alert">
        <p className={styles.noticeTitle}>The deletion was refused as a stale version</p>
        <p>
          This page asked to delete the journey at version{" "}
          <strong>{String(state.expectedVersion)}</strong>.{" "}
          {state.actualVersion === null ? (
            <>The server did not publish the version it holds.</>
          ) : (
            <>
              The server holds version <strong>{String(state.actualVersion)}</strong>.
            </>
          )}
        </p>
        <p>
          Reported error code: <code className={styles.code}>STALE_VERSION</code>.
        </p>
        <p>{state.message}</p>
        <p>Nothing was deleted, and the typed confirmation stays in the field below.</p>
      </div>
    );
  }
  if (state.kind === "refused") {
    return (
      <div className={styles.alert} role="alert">
        <p className={styles.noticeTitle}>The server refused the deletion</p>
        <p>
          {state.failure.code === null ? (
            <>The request failed without a published error code.</>
          ) : (
            <>
              Reported error code: <code className={styles.code}>{state.failure.code}</code>.
            </>
          )}{" "}
          {state.failure.message}
        </p>
        <p>Nothing was deleted, and the journey remains.</p>
      </div>
    );
  }
  return null;
}

/**
 * Renders the announced notice of one source deletion state.
 * @param props The flow state to explain.
 * @returns The notice region, or null for a state that needs none.
 */
function SourceNotice({ state }: { readonly state: SourceDeletionState }): JSX.Element | null {
  if (state.kind === "pending") {
    return (
      <div className={styles.pendingNotice} role="status" aria-live="polite">
        <p className={styles.noticeTitle}>The source deletion is running</p>
        <p>Nothing is reported as deleted before the server answers.</p>
      </div>
    );
  }
  if (state.kind === "stale") {
    return (
      <div className={styles.alert} role="alert">
        <p className={styles.noticeTitle}>The deletion was refused as a stale source version</p>
        <p>
          This page asked to delete the source at version{" "}
          <strong>{String(state.expectedVersion)}</strong>.{" "}
          {state.actualVersion === null ? (
            <>The server did not publish the version it holds.</>
          ) : (
            <>
              The server holds version <strong>{String(state.actualVersion)}</strong>.
            </>
          )}
        </p>
        <p>Nothing was deleted.</p>
      </div>
    );
  }
  if (state.kind === "refused") {
    return (
      <div className={styles.alert} role="alert">
        <p className={styles.noticeTitle}>The server refused the source deletion</p>
        <p>
          {state.failure.code === null ? (
            <>The request failed without a published error code.</>
          ) : (
            <>
              Reported error code: <code className={styles.code}>{state.failure.code}</code>.
            </>
          )}{" "}
          {state.failure.message}
        </p>
        <p>Nothing was deleted, and the source remains.</p>
      </div>
    );
  }
  return null;
}

/**
 * Renders one receipt exactly as the server returned it.
 *
 * The table carries the counts and the definition list carries the three values the receipt states
 * about itself — its target, its instant and its own hash — because the prose above the panel
 * promises all three. The hash is what lets a later reader check that the numbers were not edited,
 * so dropping it would leave the receipt looking like a number this page computed.
 * @param props The receipt and the table caption.
 * @returns The evidence table and list, with zero counts kept visible.
 */
function ReceiptTable({
  receipt,
  caption,
}: {
  readonly receipt: JourneyDeletionReceipt;
  readonly caption: string;
}): JSX.Element {
  return (
    <>
      <table className={styles.counts}>
      <caption className={styles.countsCaption}>{caption}</caption>
      <thead>
        <tr>
          <th className={styles.countsHead} scope="col">
            Stored family
          </th>
          <th className={styles.countsHead} scope="col">
            Rows removed
          </th>
        </tr>
      </thead>
      <tbody>
        {receipt.counts.map((count, index) => (
          // The contract states each table once; the position keeps a malformed duplicate from
          // collapsing two counts into one row.
          <tr key={`${count.table}-${String(index)}`}>
            <th className={styles.countsCell} scope="row">
              <code>{count.table}</code>
            </th>
            <td className={styles.countsNumber}>{String(count.rows)}</td>
          </tr>
        ))}
      </tbody>
    </table>
      <dl className={styles.evidence}>
        <div className={styles.evidenceRow}>
          <dt className={styles.evidenceTerm}>Target (as the server recorded it)</dt>
          <dd className={styles.evidenceValue}>
            <code>{receipt.target}</code>
          </dd>
        </div>
        <div className={styles.evidenceRow}>
          <dt className={styles.evidenceTerm}>Deletion time (as the server recorded it)</dt>
          <dd className={styles.evidenceValue}>
            <code>{receipt.deleted_at}</code>
          </dd>
        </div>
        <div className={styles.evidenceRow}>
          <dt className={styles.evidenceTerm}>Receipt hash</dt>
          <dd className={styles.evidenceValue}>
            <code>{receipt.receipt_hash}</code>
          </dd>
        </div>
      </dl>
    </>
  );
}
