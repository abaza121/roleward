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
 * **The analysis is bounded and never repeated by itself.** One attempt starts one run, waits a fixed
 * number of status reads and stops. A second attempt is the learner activating the control, so a
 * failure to finish never costs a second analysis behind their back.
 *
 * Nothing here keeps the advert or the experience text: both live in this component's state only as
 * long as the field holds them, they are sent and forgotten, and a refusal clears no field.
 */
import { useCallback, useId, useRef, useState } from "react";
import type { JSX } from "react";
import { ApiError } from "../../api/client";
import { saveCandidateText, saveJobText } from "../../api/i1Inputs";
import { GOAL_TYPE_LABELS } from "./goalView";
import type { GoalTemplate } from "../../api/goal";
import { awaitJobRequirements, startJobAnalysis } from "./roleAnalysis";
import type { RequirementStatement } from "./roleAnalysis";
import styles from "./GoalPage.module.css";

/** What the advert half is currently doing. */
type AdvertStage =
  | { readonly kind: "empty" }
  | { readonly kind: "saving" }
  | { readonly kind: "saved"; readonly sourceId: string; readonly title: string }
  | { readonly kind: "analysing"; readonly sourceId: string; readonly title: string }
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
   * Saves the advert through the journey's own intake route.
   *
   * A commit is reported to the page so the goal can name the snapshot it derives requirements from;
   * the saved text is cleared from the field, because the server now holds the authoritative copy.
   */
  const saveAdvert = useCallback(async (): Promise<void> => {
    if (csrfToken === null) {
      setAdvert({ kind: "refused", message: "Sign in again to save the advert." });
      return;
    }
    const text = advertText;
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
      setAdvert({ kind: "refused", message: refusalText(error) });
    }
  }, [advertText, csrfToken, journeyId, keyFor, onAdvertSaved]);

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
   * Starts one bounded job analysis over the saved advert and reads what it committed.
   *
   * The run identifier is the only thing carried between the start and the reads, and a run that does
   * not finish leaves the page stating the honest intermediate state rather than a target it invented.
   */
  const analyseAdvert = useCallback(
    async (sourceId: string, title: string): Promise<void> => {
      if (csrfToken === null) {
        setAdvert({ kind: "refused", message: "Sign in again to analyse the advert." });
        return;
      }
      setAdvert({ kind: "analysing", sourceId, title });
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
          the saved copy so the goal pins exactly the version it read.
        </p>
        <label className={styles.label} htmlFor={advertFieldId}>
          Job advert text
        </label>
        <textarea
          aria-describedby={advertHintId}
          className={styles.textarea}
          disabled={busy || advert.kind === "saving" || advert.kind === "analysing"}
          id={advertFieldId}
          onChange={(event) => {
            setAdvertText(event.target.value);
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
              advert.kind === "analysing"
            }
            onClick={() => {
              void saveAdvert();
            }}
            type="button"
          >
            Save the advert to this journey
          </button>
        </div>
        {advert.kind === "saving" ? <p className={styles.hint}>Saving the advert.</p> : null}
        {advert.kind === "refused" ? (
          <p className={styles.alert} role="alert">
            {advert.message}
          </p>
        ) : null}
        {advert.kind === "saved" || advert.kind === "analysing" ? (
          <div className={styles.notice}>
            <p>
              The advert is saved. Its requirements have not been analysed yet, so this goal has no
              employer requirement behind any target.
            </p>
            <button
              className={styles.secondaryButton}
              disabled={advert.kind === "analysing"}
              onClick={() => {
                void analyseAdvert(advert.sourceId, advert.title);
              }}
              type="button"
            >
              Analyse this advert
            </button>
          </div>
        ) : null}
        {advert.kind === "analysing" ? (
          <p className={styles.hint} role="status">
            Reading the advert. This waits a bounded number of times and then reports what it knows.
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
                void analyseAdvert(advert.sourceId, advert.title);
              }}
              type="button"
            >
              Try the analysis again
            </button>
          </div>
        ) : null}
        {advert.kind === "analysed" ? (
          <div className={styles.notice}>
            <h3 className={styles.subheading}>What the advert requires</h3>
            <p>
              The analysis committed {advert.requirements.length === 1 ? "one statement" : `${String(
                advert.requirements.length,
              )} statements`}. Saving the goal reads these records and pins each mapped requirement
              as an employer requirement; nothing is mapped here.
            </p>
            <ul className={styles.list}>
              {advert.requirements.map((requirement) => (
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
            {advert.unknowns.length === 0 ? null : (
              <p className={styles.hint}>
                The analysis left {advert.unknowns.length} point
                {advert.unknowns.length === 1 ? "" : "s"} open: {advert.unknowns.join(" ")}
              </p>
            )}
          </div>
        ) : null}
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

      {!inferredTargetsVisible || advert.kind === "analysed" || templateTargets.length === 0 ? null : (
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
