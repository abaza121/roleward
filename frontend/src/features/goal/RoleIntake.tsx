/**
 * The role goal's provenance controls: the job advert, the learner's own experience text, the bounded
 * job analysis and what that analysis committed.
 *
 * **The intake routes are the journey's own.** The advert and the experience text are saved through
 * `api/i1Inputs.ts` — the same `POST /journeys/{journey_id}/inputs` route the intake page uses — so
 * this page adds no upload endpoint, no draft table and no second way to store a private document.
 * The advert is saved as `job_text` and the experience as `candidate_text`, which is what the review
 * page reads to derive the learner's claims.
 *
 * **An unanalysed advert is an honest intermediate state.** A saved advert whose analysis has not
 * finished leaves the goal with no requirement targets. The page does not fill that with an invented
 * target and does not present a template target as an employer requirement: it names the reviewed
 * role template's targets as inferred preparation advice and says in words that the requirement basis
 * is absent until the analysis completes. The grouping below therefore renders those template rows in
 * their own region with their own basis label, never inside the goal's requirement rows.
 *
 * **The advert analysis is durable when the additive route is served.** The page starts one analysis
 * operation, follows the server's own stages and reads the requirements it commits, so a reload
 * reattaches to the same operation instead of losing it. Until that route is deployed the page keeps
 * its previous bounded start-and-poll path unchanged: a `404` or `405` from the additive route is the
 * signal to take that path, and no analysis is started twice on the way.
 *
 * **The analysis is bounded and never repeated by itself.** One attempt starts one run, waits a fixed
 * number of status reads and stops. A second attempt is the learner activating the control, so a
 * failure to finish never costs a second analysis behind their back.
 *
 * **The advert commits on the gestures the field already offers.** The save control, Ctrl/Command
 * plus Enter and leaving the field all commit the same draft, and a textarea keeps a bare Enter for
 * a new line so pasted, multi-line adverts survive editing. The three gestures are one commit: a
 * gesture arriving while the same text is already being saved joins that request instead of sending
 * a second, and the replay key the draft owns is what the server sees again on a retry. Saving starts
 * no analysis — that stays the learner's activation of the analysis action — and the analysis action
 * is only offered for a saved version, never for text the field still holds unsaved.
 *
 * Nothing here keeps the advert or the experience text: both live in this component's state only as
 * long as the field holds them, they are sent and forgotten, and a refusal clears no field.
 */
import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { JSX } from "react";
import { ApiError } from "../../api/client";
import { saveCandidateText, saveJobText } from "../../api/i1Inputs";
import { GOAL_TYPE_LABELS } from "./goalView";
import type { GoalTemplate } from "../../api/goal";
// The explicit `.jsx` specifier keeps this import exact on a case-insensitive worktree: the sibling
// `analysisProgress.ts` differs from this module's name only in casing, so a bare `AnalysisProgress`
// specifier would resolve to that module first. TypeScript and Vite both map `.jsx` onto `.tsx`.
import { AnalysisProgress } from "../analysis/AnalysisProgress.jsx";
import { awaitJobRequirements, startJobAnalysis } from "./roleAnalysis";
import type { RequirementStatement } from "./roleAnalysis";
import { useAdvertProgress } from "./useAdvertProgress";
import type { AdvertProgressTiming } from "./useAdvertProgress";
import styles from "./GoalPage.module.css";

/** What the advert half is currently doing. */
type AdvertStage =
  | { readonly kind: "empty" }
  | { readonly kind: "saving" }
  | { readonly kind: "saved"; readonly sourceId: string; readonly title: string }
  | {
      readonly kind: "analysing";
      readonly sourceId: string;
      readonly title: string;
      /**
       * Which analysis is running: the durable operation, or the existing bounded start-and-poll.
       *
       * The two report different things while they wait, so the page keeps which one it started
       * instead of inferring it from a failure the other one may have reported.
       */
      readonly mode: "durable" | "existing";
    }
  | {
      readonly kind: "analysed";
      readonly sourceId: string;
      readonly title: string;
      readonly requirements: readonly RequirementStatement[];
      readonly unknowns: readonly string[];
    }
  | {
      readonly kind: "unfinished";
      readonly sourceId: string;
      readonly title: string;
      readonly reason: string;
    }
  | { readonly kind: "refused"; readonly message: string };

/** What the experience half is currently doing. */
type ExperienceStage =
  | { readonly kind: "empty" }
  | { readonly kind: "saving" }
  | { readonly kind: "saved"; readonly title: string }
  | { readonly kind: "refused"; readonly message: string };

/** Props of the role goal's provenance controls. */
export type RoleIntakeProps = {
  /** Identifier prefix that keeps these controls apart from the rest of the page. */
  readonly prefix: string;
  /** Journey the two texts belong to, from the caller's authorised read. */
  readonly journeyId: string;
  /** Session token the two saves require, or null while the session is not known. */
  readonly csrfToken: string | null;
  /** Reviewed templates of the role kind, whose targets stand in while no analysis exists. */
  readonly roleTemplates: readonly GoalTemplate[];
  /** Whether saving the goal itself is in flight. */
  readonly busy: boolean;
  /**
   * Whether the reviewed role template's targets are shown while no requirement exists.
   *
   * The page passes `true` only when the goal carries no employer requirement target, because that is
   * the state in which the requirement basis is absent. Once an analysis has given the goal its own
   * requirements, a template target beside them would invite reading one as the other.
   */
  readonly inferredTargetsVisible: boolean;
  /** Reports the snapshot an advert save committed, so the goal can name it when it is saved. */
  readonly onAdvertSaved: (sourceId: string | null) => void;
  /** The saved advert the goal already names, so a reload can reattach to its analysis. */
  readonly savedAdvertId: string | null;
  /**
   * Wait and attempt schedule injected into the durable-operation client, so a test drives the poll
   * without a timer. A browser leaves it unset and the hook schedules its own bounded waits.
   */
  readonly progressTiming?: AdvertProgressTiming;
};

/**
 * Builds the one sentence a refusal is explained with.
 *
 * The server's own safe message is used only for the codes it publishes meaning for; every other
 * refusal gets this page's sentence, so no response text reaches the reader.
 * @param error Value caught from a save, still unknown until narrowed here.
 * @returns The sentence the region shows.
 */
function refusalText(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === "ACCESS_DENIED") {
      return (
        "The server rejected this request's security token, so nothing was saved. Your session is " +
        "still valid and the text you typed is still here."
      );
    }
    if (error.code === "PAYLOAD_TOO_LARGE") {
      return "The text is longer than this route accepts, so nothing was saved. Shorten it and try again.";
    }
    if (error.code === "POLICY_REJECTED" || error.code === "INVALID_DOCUMENT") {
      return `${error.message} Nothing was saved, and the text you typed is still here.`;
    }
    if (error.code === "SOURCE_UNAVAILABLE" || error.code === "PROVIDER_UNAVAILABLE") {
      return (
        "The server could not finish reading this, so nothing was saved. The text is still here and " +
        "trying again sends it once."
      );
    }
  }
  return (
    "The request did not reach the server, so nothing is known about this save. The text you typed " +
    "is still here; try again."
  );
}

/**
 * The role goal's advert, experience and analysis controls.
 * @param props Journey, session token, role templates and the advert-saved callback.
 * @returns The two intake controls, the analysis action and what the analysis committed.
 */
export function RoleIntake({
  prefix,
  journeyId,
  csrfToken,
  roleTemplates,
  busy,
  inferredTargetsVisible,
  onAdvertSaved,
  savedAdvertId,
  progressTiming,
}: RoleIntakeProps): JSX.Element {
  const advertFieldId = `${prefix}-advert-text`;
  const experienceFieldId = `${prefix}-experience-text`;
  const advertHintId = `${prefix}-advert-hint`;
  const experienceHintId = `${prefix}-experience-hint`;
  const fallbackId = useId();
  const [advertText, setAdvertText] = useState("");
  const [experienceText, setExperienceText] = useState("");
  const [advert, setAdvert] = useState<AdvertStage>({ kind: "empty" });
  const [experience, setExperience] = useState<ExperienceStage>({ kind: "empty" });
  // Replay keys per draft: the same text retried after a refusal presents the key the server may
  // already have committed, and changed text gets a fresh one. They live in this component's memory.
  const advertKey = useRef<{ text: string; key: string } | null>(null);
  const experienceKey = useRef<{ text: string; key: string } | null>(null);
  // The saved advert the existing path was already started for, so a 404 fallback starts it once.
  const legacyRef = useRef<string | null>(null);
  // The advert draft one save is in flight for, so a second gesture for the same text joins it.
  const advertCommit = useRef<{ text: string; promise: Promise<void> } | null>(null);
  // Set by a refusal and consumed once, so the sentence explaining it receives focus after it renders.
  const refusalFocus = useRef(false);
  const advertErrorRef = useRef<HTMLParagraphElement | null>(null);
  const {
    state: progressState,
    result: progressResult,
    begin: beginProgress,
    retry: retryProgress,
    reread: rereadProgress,
  } = useAdvertProgress({
    journeyId,
    csrfToken,
    savedAdvertId,
    enabled: csrfToken !== null,
    ...progressTiming,
  });

  /**
   * Returns the replay key of one draft, minting one on its first attempt.
   * @param store Holder of the key and the text it belongs to.
   * @param text Draft the key is minted for.
   * @returns The key for this attempt.
   */
  const keyFor = useCallback(
    (store: { current: { text: string; key: string } | null }, text: string): string => {
      const pending = store.current;
      if (pending !== null && pending.text === text) {
        return pending.key;
      }
      const key = crypto.randomUUID();
      store.current = { text, key };
      return key;
    },
    [],
  );

  /**
   * Saves one advert draft through the journey's own intake route and records what it committed.
   *
   * A commit is reported to the page so the goal can name the snapshot it derives requirements from;
   * the saved text is cleared from the field, because the server now holds the authoritative copy. A
   * refusal keeps the draft where it is and asks for focus on the sentence that explains it.
   * @param text Advert text exactly as the field holds it, newlines included.
   */
  const saveAdvertText = useCallback(
    async (text: string): Promise<void> => {
      if (csrfToken === null) {
        refusalFocus.current = true;
        setAdvert({ kind: "refused", message: "Sign in again to save the advert." });
        return;
      }
      setAdvert({ kind: "saving" });
      try {
        const saved = await saveJobText({
          journeyId,
          csrfToken,
          idempotencyKey: keyFor(advertKey, text),
          text,
        });
        advertKey.current = null;
        onAdvertSaved(saved.source_id);
        setAdvert({ kind: "saved", sourceId: saved.source_id, title: saved.title });
        setAdvertText("");
      } catch (error: unknown) {
        refusalFocus.current = true;
        setAdvert({ kind: "refused", message: refusalText(error) });
      }
    },
    [csrfToken, journeyId, keyFor, onAdvertSaved],
  );

  /**
   * Commits one advert draft once, whichever gesture asked for it.
   *
   * The save control, Ctrl/Command plus Enter and leaving the field are the same commit. A gesture
   * for text that is already being saved joins that request rather than sending a second one, and an
   * empty or whitespace-only draft commits nothing because the route would refuse it. A refusal
   * settles the entry, so the next deliberate gesture is a retry that reuses the draft's replay key.
   * @param draft Advert text the field holds when the gesture arrives.
   * @returns The save this gesture joined or started.
   */
  const commitAdvert = useCallback(
    (draft: string): Promise<void> => {
      if (draft.trim() === "") {
        return Promise.resolve();
      }
      const inFlight = advertCommit.current;
      if (inFlight !== null && inFlight.text === draft) {
        return inFlight.promise;
      }
      const promise = saveAdvertText(draft);
      advertCommit.current = { text: draft, promise };
      // One settled save releases its text, so a second gesture after it is a new save of changed
      // text while a gesture for the text still being saved joins the request in flight.
      void promise.then(() => {
        if (advertCommit.current?.text === draft) {
          advertCommit.current = null;
        }
      });
      return promise;
    },
    [saveAdvertText],
  );

  // A refusal is announced where the learner is looking next, so focus moves to the sentence that
  // explains it instead of staying in a field whose text was not saved.
  useEffect(() => {
    if (!refusalFocus.current) {
      return;
    }
    refusalFocus.current = false;
    if (advert.kind === "refused") {
      advertErrorRef.current?.focus();
    }
  }, [advert]);

  /**
   * Saves the learner's own experience text through the journey's own intake route.
   */
  const saveExperience = useCallback(async (): Promise<void> => {
    if (csrfToken === null) {
      setExperience({ kind: "refused", message: "Sign in again to save your experience text." });
      return;
    }
    const text = experienceText;
    setExperience({ kind: "saving" });
    try {
      const saved = await saveCandidateText({
        journeyId,
        csrfToken,
        idempotencyKey: keyFor(experienceKey, text),
        text,
      });
      experienceKey.current = null;
      setExperience({ kind: "saved", title: saved.title });
      setExperienceText("");
    } catch (error: unknown) {
      setExperience({ kind: "refused", message: refusalText(error) });
    }
  }, [csrfToken, experienceText, journeyId, keyFor]);

  /**
   * Runs the existing bounded job analysis over the saved advert and reads what it committed.
   *
   * This is the path the page took before the additive durable route existed, kept unchanged: one
   * start through the journey's own analyses route, a fixed number of status reads, and the same
   * three outcomes and messages. The durable operation falls back here only when that route answers
   * that it is not deployed, so a build without it behaves exactly as it did before.
   * @param sourceId `source:<uuid7>` identifier of the saved advert to analyse.
   * @param title Title the save answered with, so the retry keeps naming the same advert.
   */
  const runExistingAnalysis = useCallback(
    async (sourceId: string, title: string): Promise<void> => {
      if (csrfToken === null) {
        setAdvert({ kind: "refused", message: "Sign in again to analyse the advert." });
        return;
      }
      setAdvert({ kind: "analysing", sourceId, title, mode: "existing" });
      const controller = new AbortController();
      try {
        const runId = await startJobAnalysis({
          journeyId,
          csrfToken,
          idempotencyKey: crypto.randomUUID(),
          sourceId,
        });
        const outcome = await awaitJobRequirements({
          journeyId,
          runId,
          signal: controller.signal,
        });
        if (outcome.kind === "complete") {
          setAdvert({
            kind: "analysed",
            sourceId,
            title,
            requirements: outcome.requirements,
            unknowns: outcome.unknowns,
          });
          return;
        }
        if (outcome.kind === "incomplete") {
          setAdvert({
            kind: "unfinished",
            sourceId,
            title,
            reason: outcome.status,
          });
          return;
        }
        setAdvert({ kind: "refused", message: refusalText(outcome.error) });
      } catch (error: unknown) {
        setAdvert({ kind: "refused", message: refusalText(error) });
      }
    },
    [csrfToken, journeyId],
  );

  /**
   * Starts the advert analysis when the learner activates the control.
   *
   * The durable operation is started first: it is the one that survives a reload and reports the
   * server's own stages. When that route is already known to be absent, the existing path is taken
   * directly, so the requests and messages are the page's own rather than an extra failure first.
   * @param sourceId `source:<uuid7>` identifier of the saved advert to analyse.
   * @param title Title the save answered with.
   */
  const analyseAdvert = useCallback(
    (sourceId: string, title: string): void => {
      if (csrfToken === null) {
        setAdvert({ kind: "refused", message: "Sign in again to analyse the advert." });
        return;
      }
      if (progressState.kind === "unavailable") {
        legacyRef.current = sourceId;
        void runExistingAnalysis(sourceId, title);
        return;
      }
      setAdvert({ kind: "analysing", sourceId, title, mode: "durable" });
      beginProgress(sourceId);
    },
    [beginProgress, csrfToken, progressState.kind, runExistingAnalysis],
  );

  /**
   * Retries the advert through the existing path, which is the one that reported it unfinished.
   * @param sourceId `source:<uuid7>` identifier of the saved advert to analyse again.
   * @param title Title the save answered with.
   */
  const retryExistingAnalysis = useCallback(
    (sourceId: string, title: string): void => {
      legacyRef.current = sourceId;
      void runExistingAnalysis(sourceId, title);
    },
    [runExistingAnalysis],
  );

  // The durable route answering 404 or 405 means this build does not serve it yet. A start already
  // sent then falls back to the existing bounded path once, with the same messages and requests.
  useEffect(() => {
    if (advert.kind !== "analysing" || advert.mode !== "durable") {
      return;
    }
    if (progressState.kind !== "unavailable" || legacyRef.current === advert.sourceId) {
      return;
    }
    legacyRef.current = advert.sourceId;
    void runExistingAnalysis(advert.sourceId, advert.title);
  }, [advert, progressState.kind, runExistingAnalysis]);

  // The durable operation is still working, which locks the inputs without changing the field's text.
  const durableWorking = progressState.kind === "starting" || progressState.kind === "running";
  // A durable operation is in hand at all: working, or waiting for the learner's explicit action.
  const durableInHand =
    durableWorking || progressState.kind === "retryable" || progressState.kind === "timeout";
  // The existing path is the analysis in flight, which keeps the page's previous locks and messages.
  const existingInHand = advert.kind === "analysing" && advert.mode === "existing";
  // Either analysis is in hand, so the analyse control stays disabled rather than starting a second.
  const analysisInHand =
    durableInHand || existingInHand || progressState.kind === "ready";
  // Only running work locks the inputs; a recoverable outcome leaves the saved advert editable.
  const analysisLocked = durableWorking || existingInHand;
  // A summary from another advert is not this advert's progress, so it is not shown beside it.
  const shownSummary =
    progressState.kind === "running" ||
    progressState.kind === "retryable" ||
    progressState.kind === "timeout"
      ? progressState.summary
      : null;
  const summaryIsThisAdvert =
    shownSummary === null ||
    savedAdvertId === null ||
    shownSummary.inputs.some((input) => input.source_id === savedAdvertId);
  const showProgress = durableInHand && summaryIsThisAdvert;
  // A completed durable operation renders the analysed block the existing path renders, from the
  // committed document the hook read. A result belonging to another saved advert is never adopted
  // as this one's, so saving a new advert cannot present the previous advert's requirements.
  const readyForAdvert =
    savedAdvertId === null ||
    (progressState.kind === "ready" &&
      progressState.summary.inputs.some((input) => input.source_id === savedAdvertId));
  const analysedView =
    advert.kind === "analysed"
      ? { requirements: advert.requirements, unknowns: advert.unknowns }
      : progressState.kind === "ready" && progressResult !== null && readyForAdvert
        ? { requirements: progressResult.requirements, unknowns: progressResult.unknowns }
        : null;

  // Text the field holds that no save has committed. A saved advert is the pinned version only
  // while the field is empty again, so an edited draft is never analysed as if it were that version.
  const advertDraftPending = advertText.trim() !== "";

  const roleLabel = GOAL_TYPE_LABELS.role;
  const templateTargets = roleTemplates.flatMap((template) =>
    template.targets.map((target) => ({ template, target })),
  );

  return (
    <>
      <div className={styles.field}>
        <h3 className={styles.subheading}>The job advert</h3>
        <p className={styles.hint} id={advertHintId}>
          Paste the advert this goal is aimed at. It is saved to this journey, and the analysis reads
          the saved copy so the goal pins exactly the version it read. Leaving this field or pressing
          Control or Command and Enter saves it; Enter alone starts a new line.
        </p>
        <label className={styles.label} htmlFor={advertFieldId}>
          Job advert text
        </label>
        <textarea
          aria-describedby={advertHintId}
          className={styles.textarea}
          disabled={busy || advert.kind === "saving" || analysisLocked}
          id={advertFieldId}
          onBlur={() => {
            void commitAdvert(advertText);
          }}
          onChange={(event) => {
            setAdvertText(event.target.value);
          }}
          onKeyDown={(event) => {
            // A textarea keeps a bare Enter for a new line, so the commit gesture carries a modifier.
            if (event.key !== "Enter" || !(event.ctrlKey || event.metaKey)) {
              return;
            }
            // An input method is still composing the draft, so the shortcut is not a commit yet.
            if (event.nativeEvent.isComposing) {
              return;
            }
            event.preventDefault();
            void commitAdvert(advertText);
          }}
          rows={6}
          value={advertText}
        />
        <div className={styles.actions}>
          <button
            className={styles.secondaryButton}
            disabled={
              csrfToken === null ||
              advertText.trim() === "" ||
              advert.kind === "saving" ||
              analysisLocked
            }
            onClick={() => {
              void commitAdvert(advertText);
            }}
            type="button"
          >
            Save the advert to this journey
          </button>
        </div>
        {advert.kind === "saving" ? <p className={styles.hint}>Saving the advert.</p> : null}
        {advert.kind === "refused" ? (
          <p className={styles.alert} ref={advertErrorRef} role="alert" tabIndex={-1}>
            {advert.message}
          </p>
        ) : null}
        {advert.kind === "saved" || advert.kind === "analysing" ? (
          analysedView === null ? (
            <div className={styles.notice}>
              <p>
                {durableWorking
                  ? "The advert is saved. The server is analysing it, and this goal has no employer " +
                    "requirement behind any target until that analysis commits one."
                  : analysisInHand
                    ? "The advert is saved. The analysis has not committed any requirements yet, so " +
                      "this goal has no employer requirement behind any target."
                    : "The advert is saved. Its requirements have not been analysed yet, so this goal " +
                      "has no employer requirement behind any target."}
              </p>
              {advertDraftPending ? (
                <p className={styles.hint}>
                  This advert has changed since it was saved. Save it to this journey before
                  analysing it: the analysis reads the saved copy, so saving is what makes that copy
                  this text, and nothing is analysed from an unsaved draft.
                </p>
              ) : (
                <button
                  className={styles.secondaryButton}
                  disabled={analysisInHand}
                  onClick={() => {
                    analyseAdvert(advert.sourceId, advert.title);
                  }}
                  type="button"
                >
                  Analyse this advert
                </button>
              )}
            </div>
          ) : null
        ) : null}
        {showProgress ? (
          <div className={styles.notice}>
            {progressState.kind === "starting" ? (
              <p className={styles.hint} role="status">
                Starting the analysis of the advert.
              </p>
            ) : null}
            {progressState.kind === "running" ? (
              <AnalysisProgress summary={progressState.summary} />
            ) : null}
            {progressState.kind === "retryable" ? (
              <>
                <AnalysisProgress onRetry={retryProgress} summary={progressState.summary} />
                <p className={styles.hint}>
                  The advert is still saved and every target below stays readable. Trying again asks
                  the server for one new attempt of the same analysis; it never starts a second one by
                  itself.
                </p>
              </>
            ) : null}
            {progressState.kind === "timeout" ? (
              <>
                <AnalysisProgress summary={progressState.summary} />
                <p className={styles.hint}>
                  The analysis is still running on the server, and its progress could not be read for
                  a while. Reading the status again asks for one fresh check and starts nothing.
                </p>
                <div className={styles.actions}>
                  <button
                    className={styles.secondaryButton}
                    onClick={rereadProgress}
                    type="button"
                  >
                    Read the status again
                  </button>
                </div>
              </>
            ) : null}
          </div>
        ) : null}
        {existingInHand ? (
          <p className={styles.hint} role="status">
            Reading the advert. This waits a bounded number of times and then reports what it knows.
          </p>
        ) : null}
        {progressState.kind === "failed" &&
        (advert.kind === "saved" || advert.kind === "analysing") ? (
          <p className={styles.alert} role="alert">
            {progressState.code === null
              ? "The advert analysis did not finish, and the page could not read a reason."
              : `The advert analysis did not finish; the server reported ${progressState.code}.`}{" "}
            The advert is still saved, and this goal is unchanged.
          </p>
        ) : null}
        {advert.kind === "unfinished" ? (
          <div className={styles.notice}>
            <p>
              The advert is saved, but the analysis did not finish ({advert.reason}). Until it does,
              this goal has no employer requirement: every target below is inferred preparation advice
              from a reviewed {roleLabel.toLowerCase()} template, and the requirement basis is absent.
            </p>
            <button
              className={styles.secondaryButton}
              onClick={() => {
                retryExistingAnalysis(advert.sourceId, advert.title);
              }}
              type="button"
            >
              Try the analysis again
            </button>
          </div>
        ) : null}
        {analysedView === null ? null : (
          <div className={styles.notice}>
            <h3 className={styles.subheading}>What the advert requires</h3>
            <p>
              The analysis committed{" "}
              {analysedView.requirements.length === 1
                ? "one statement"
                : `${String(analysedView.requirements.length)} statements`}
              . Saving the goal reads these records and pins each mapped requirement as an employer
              requirement; nothing is mapped here.
            </p>
            <ul className={styles.list}>
              {analysedView.requirements.map((requirement) => (
                <li className={styles.row} key={requirement.logical_key}>
                  <p className={styles.rowTitle}>{requirement.text}</p>
                  <p className={styles.rowFact}>
                    <span className={styles.badge}>{requirement.priority}</span>
                    {requirement.basis === "explicit"
                      ? "The advert states this."
                      : "Inferred from the advert, not stated outright."}
                  </p>
                  {requirement.spans.map((span) => (
                    <p className={styles.rowFact} key={`${span.snapshot_id}-${String(span.start)}`}>
                      “{span.excerpt}”
                    </p>
                  ))}
                </li>
              ))}
            </ul>
            {analysedView.unknowns.length === 0 ? null : (
              <p className={styles.hint}>
                The analysis left {analysedView.unknowns.length} point
                {analysedView.unknowns.length === 1 ? "" : "s"} open:{" "}
                {analysedView.unknowns.join(" ")}
              </p>
            )}
          </div>
        )}
      </div>

      <div className={styles.field}>
        <h3 className={styles.subheading}>Your CV or experience text</h3>
        <p className={styles.hint} id={experienceHintId}>
          Paste your own experience in your words. It is saved to this journey as the text the review
          page reads for your claims; it is never treated as a requirement of the advert.
        </p>
        <label className={styles.label} htmlFor={experienceFieldId}>
          CV or experience text
        </label>
        <textarea
          aria-describedby={experienceHintId}
          className={styles.textarea}
          disabled={busy || experience.kind === "saving"}
          id={experienceFieldId}
          onChange={(event) => {
            setExperienceText(event.target.value);
          }}
          rows={6}
          value={experienceText}
        />
        <div className={styles.actions}>
          <button
            className={styles.secondaryButton}
            disabled={
              csrfToken === null ||
              experienceText.trim() === "" ||
              experience.kind === "saving"
            }
            onClick={() => {
              void saveExperience();
            }}
            type="button"
          >
            Save your experience to this journey
          </button>
        </div>
        {experience.kind === "saving" ? <p className={styles.hint}>Saving your experience.</p> : null}
        {experience.kind === "saved" ? (
          <p className={styles.hint} role="status" id={`${fallbackId}-experience-saved`}>
            Saved as {experience.title}.
          </p>
        ) : null}
        {experience.kind === "refused" ? (
          <p className={styles.alert} role="alert">
            {experience.message}
          </p>
        ) : null}
      </div>

      {!inferredTargetsVisible || analysedView !== null || templateTargets.length === 0 ? null : (
        <div className={styles.field}>
          <h3 className={styles.subheading}>
            Inferred targets from a reviewed role template, without a requirement basis
          </h3>
          <p className={styles.hint}>
            These come from reviewed preparation material: they are not employer requirements and not
            something an employer asked for. They are shown so the preparation is aimed at something,
            and they stay labelled inferred until the analysis of an advert gives this goal its own
            requirements.
          </p>
          <ul className={styles.list}>
            {templateTargets.map(({ template, target }) => (
              <li className={styles.row} key={`${template.slug}-${target.skill_id}`}>
                <p className={styles.rowTitle}>{target.skill_id}</p>
                <p className={styles.rowFact}>
                  <span className={styles.badge}>Inferred, {template.title}</span>
                  {target.priority}, at the depth {target.depth}. {target.rationale}
                </p>
              </li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}
