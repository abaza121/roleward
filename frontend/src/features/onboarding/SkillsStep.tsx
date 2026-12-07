import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import type { JSX, RefObject } from "react";
import { ApiError } from "../../api/client";
import { getSkillProfile, saveSkillProfile } from "../../api/skillProfile";
import type { SkillCatalogEntry } from "../../api/skillProfile";
import { LoadingState } from "../../components/LoadingState";
import { useSession } from "../auth/sessionContext";
import { StepErrorSummary } from "./StepErrorSummary";
import type { DraftSkill } from "./onboardingDraft";
import { SELF_REPORTED_LEVELS } from "./onboardingDraft";
import { createFieldAccess } from "./onboardingFields";
import { LEVEL_LABELS } from "./onboardingLabels";
import { profileSkillsOf } from "./onboardingProfile";
import { validateSkillsStep } from "./onboardingValidation";
import styles from "./OnboardingRail.module.css";

/** Sentence that labels the level choice under every skill, in the same words for all of them. */
const LEVEL_NOTE =
  "Every level here is self-reported: it is your own answer, never an assessment, evidence or a " +
  "demonstrated competency.";

/** How many catalogue entries the search result list offers at once. */
const RESULTS_MAX = 12;

/** What the profile half of this step is currently doing. */
type ProfileStage =
  | { readonly kind: "idle" }
  | { readonly kind: "saving" }
  | { readonly kind: "conflict"; readonly message: string }
  | { readonly kind: "failed"; readonly message: string };

/** What the profile read found, before the step may commit. */
type ProfileVersion =
  | { readonly kind: "unknown" }
  | { readonly kind: "none" }
  | { readonly kind: "at"; readonly version: number };

/** Props of the skills step. */
export type SkillsStepProps = {
  /** Identifier prefix that keeps this rail's controls apart from any other on the page. */
  prefix: string;
  /** The selected skills currently held by the device draft. */
  skills: readonly DraftSkill[];
  /** The reviewed catalogue the rail read, or `null` while it is still arriving. */
  catalog: readonly SkillCatalogEntry[] | null;
  /** The sentence explaining a failed catalogue read, or `null` when it succeeded. */
  catalogFailure: string | null;
  /** Repeats the catalogue read after a failure. */
  onRetryCatalog(): void;
  /** Whether the step has already refused to advance, which makes its messages visible. */
  showErrors: boolean;
  /** Ref the rail focuses when this step refuses to advance. */
  summaryRef: RefObject<HTMLDivElement | null>;
  /** Applies one change to the selected skills. */
  onChange(skills: readonly DraftSkill[]): void;
  /**
   * Receives the commit operation, or `null` while the step cannot commit.
   *
   * The rail's Continue calls it, because the profile is committed by the same action that leaves the
   * step: the rail has no Save control (ADR-015 §1).
   */
  commitRef: RefObject<(() => void) | null>;
  /** Reports that the profile version was committed, so the rail may advance. */
  onCommitted(): void;
  /** Reports that the commit was refused, so the rail may stop waiting for it. */
  onRefused(): void;
};

/**
 * Reports whether a catalogue entry may be chosen.
 *
 * Only reviewed `accepted` content is pickable, which is the contract's own rule for a target or a
 * self-report: an unreviewed entry would let the rail mint canonical knowledge.
 * @param entry One catalogue entry.
 * @returns True when the entry may be selected.
 */
function isSelectable(entry: SkillCatalogEntry): boolean {
  return entry.status === "accepted";
}

/**
 * Reads the label of one canonical skill identifier from a catalogue.
 *
 * A skill the catalogue no longer publishes is named by its identifier instead of being hidden, so a
 * restored draft never loses an answer silently.
 * @param catalog Every entry the read returned.
 * @param skillId Canonical identifier to name.
 * @returns The published label, or the identifier itself.
 */
function labelOf(catalog: readonly SkillCatalogEntry[], skillId: string): string {
  return catalog.find((entry) => entry.id === skillId)?.label ?? skillId;
}

/**
 * Turns a canonical skill identifier into a fragment-safe identifier segment.
 * @param skillId Canonical `skill:<slug>` identifier.
 * @returns The identifier with every non-alphanumeric run replaced by one dash.
 */
function fieldOf(skillId: string): string {
  return skillId.replace(/[^A-Za-z0-9]+/g, "-");
}

/**
 * The skills and experience step: canonical skills, a self-reported level for each, optional
 * references, and the owner-scoped profile commit.
 *
 * The catalogue arrives from the rail, which reads `listSkills` once and shares it, and only its
 * reviewed `accepted` entries are pickable. The version a save asserts is the version last read: none
 * at all before the owner has ever saved, and
 * the committed version afterwards, so a second pass through this step replaces the profile at the
 * version the rail itself wrote. A `409` is the server's `STALE_VERSION` refusal, which means another
 * surface saved in between: the step keeps every edit, says so, and offers a re-read so the next
 * attempt asserts the version that is actually stored. Nothing here retries or merges on its own, and
 * a refusal never marks the step complete.
 * @param props The selected skills, the step's messages and the commit handshake with the rail.
 * @returns The skills step.
 */
export function SkillsStep({
  prefix,
  skills,
  catalog,
  catalogFailure,
  onRetryCatalog,
  showErrors,
  summaryRef,
  onChange,
  commitRef,
  onCommitted,
  onRefused,
}: SkillsStepProps): JSX.Element {
  const { expireSession, session } = useSession();
  const idPrefix = useId();
  const [profileVersion, setProfileVersion] = useState<ProfileVersion>({ kind: "unknown" });
  const [search, setSearch] = useState("");
  const [stage, setStage] = useState<ProfileStage>({ kind: "idle" });
  const [readAttempt, setReadAttempt] = useState(0);
  const inFlight = useRef(false);

  const csrfToken = session?.csrf_token ?? null;

  // The version a save asserts is the version the owner's profile is at. An owner with no profile yet
  // is the documented `NOT_FOUND`, which is not a failure here: it means the first save asserts no
  // version at all. Any other failure leaves the version unknown, and Continue then refuses to guess.
  useEffect(() => {
    const controller = new AbortController();
    getSkillProfile({ signal: controller.signal }).then(
      (profile) => {
        if (!controller.signal.aborted) {
          setProfileVersion({ kind: "at", version: profile.version });
        }
      },
      (error: unknown) => {
        if (controller.signal.aborted) {
          return;
        }
        if (error instanceof ApiError && error.status === 401) {
          expireSession();
          return;
        }
        // A first save is the only case in which "no version" is right, and it is the documented absence.
        setProfileVersion(
          error instanceof ApiError && error.code === "NOT_FOUND"
            ? { kind: "none" }
            : { kind: "unknown" },
        );
      },
    );
    return () => {
      controller.abort();
    };
  }, [expireSession, readAttempt]);

  const errors = showErrors
    ? validateSkillsStep(skills, (skillId) => labelOf(catalog ?? [], skillId))
    : [];
  const access = createFieldAccess(prefix, errors);
  const levelNotePrefix = `${idPrefix}-level-note`;

  const selectedIds = useMemo(() => new Set(skills.map((skill) => skill.skillId)), [skills]);

  const results = useMemo(() => {
    const term = search.trim().toLowerCase();
    const pool = (catalog ?? []).filter(
      (entry) => isSelectable(entry) && !selectedIds.has(entry.id),
    );
    const matching =
      term === ""
        ? pool
        : pool.filter(
            (entry) =>
              entry.label.toLowerCase().includes(term) || entry.id.toLowerCase().includes(term),
          );
    return matching.slice(0, RESULTS_MAX);
  }, [catalog, search, selectedIds]);

  /**
   * Replaces one selected skill.
   * @param skillId Canonical identifier of the skill to change.
   * @param update Members to replace on that skill.
   */
  const changeSkill = useCallback(
    (skillId: string, update: Partial<DraftSkill>): void => {
      onChange(
        skills.map((skill) => (skill.skillId === skillId ? { ...skill, ...update } : skill)),
      );
    },
    [onChange, skills],
  );

  /**
   * Adds a reviewed catalogue entry to the selection, at a level the learner has not answered yet.
   * @param entry The reviewed entry the learner picked.
   */
  const addSkill = useCallback(
    (entry: SkillCatalogEntry): void => {
      onChange([...skills, { skillId: entry.id, level: null, references: [] }]);
    },
    [onChange, skills],
  );

  /**
   * Removes one selected skill.
   * @param skillId Canonical identifier of the skill to remove.
   */
  const removeSkill = useCallback(
    (skillId: string): void => {
      onChange(skills.filter((skill) => skill.skillId !== skillId));
    },
    [onChange, skills],
  );

  /**
   * Commits the profile at the version last read.
   *
   * The rail calls it from Continue, so the commit and the step transition are one action. The guard
   * is a ref rather than the rendered stage because two clicks in the same frame both see the stage
   * the last render produced.
   */
  const commitProfile = useCallback((): void => {
    if (inFlight.current) {
      return;
    }
    if (profileVersion.kind === "unknown") {
      // Without the version the stored profile is at, a save would assert the wrong one. The step
      // says so instead of guessing, and the re-read below is the way forward.
      setStage({
        kind: "failed",
        message:
          "The saved skill profile could not be read, so this save would not know which version " +
          "it is replacing. Nothing you chose has been lost; read the saved version and try again.",
      });
      onRefused();
      return;
    }
    if (csrfToken === null) {
      onRefused();
      return;
    }
    inFlight.current = true;
    setStage({ kind: "saving" });
    saveSkillProfile({
      skills: profileSkillsOf(skills),
      expectedVersion: profileVersion.kind === "at" ? profileVersion.version : null,
      csrfToken,
    })
      .then((committed) => {
        setProfileVersion({ kind: "at", version: committed.version });
        setStage({ kind: "idle" });
        onCommitted();
      })
      .catch((error: unknown) => {
        if (error instanceof ApiError && error.status === 401) {
          expireSession();
          return;
        }
        if (error instanceof ApiError && error.code === "STALE_VERSION") {
          // The edits stay exactly as they are; only the version the next attempt asserts is stale.
          setStage({ kind: "conflict", message: error.message });
          onRefused();
          return;
        }
        setStage({
          kind: "failed",
          message:
            error instanceof ApiError
              ? error.message
              : "The profile did not reach the server. Everything you chose is still here.",
        });
        onRefused();
      })
      .finally(() => {
        inFlight.current = false;
      });
  }, [csrfToken, expireSession, onCommitted, onRefused, profileVersion, skills]);

  // The rail's Continue drives the commit, so the current operation is published to it on every render
  // that could have changed the skills, the token or the version.
  useEffect(() => {
    commitRef.current = commitProfile;
    return () => {
      commitRef.current = null;
    };
  }, [commitProfile, commitRef]);

  /**
   * Re-reads the owner's profile version after a conflict, so the next attempt asserts the stored one.
   *
   * The edits are untouched: this only refreshes the version the save will claim, which is why it
   * re-runs the version read rather than offering a second one.
   */
  const rereadProfile = useCallback((): void => {
    setStage({ kind: "idle" });
    setProfileVersion({ kind: "unknown" });
    setReadAttempt((previous) => previous + 1);
  }, []);

  /**
   * Renders the panel explaining a save that did not commit.
   * @returns The alert with its recovery action, or `null` when the last save did not fail.
   */
  const failurePanel = (): JSX.Element | null => {
    if (stage.kind === "conflict") {
      return (
        <div className={styles.alert} role="alert">
          <p className={styles.alertTitle}>Your skill profile changed elsewhere</p>
          <p>{stage.message}</p>
          <p>
            Everything you chose here is still on the screen and nothing was overwritten. Re-read the
            saved version to learn where it is now, then save these same answers again.
          </p>
          <div className={styles.actions}>
            <button className={styles.secondaryButton} onClick={rereadProfile} type="button">
              Re-read the saved version
            </button>
            <button className={styles.button} onClick={commitProfile} type="button">
              Save again
            </button>
          </div>
        </div>
      );
    }
    if (stage.kind === "failed") {
      return (
        <div className={styles.alert} role="alert">
          <p className={styles.alertTitle}>Your skill profile was not saved</p>
          <p>{stage.message}</p>
          <p>Press Continue to send the same answers again.</p>
          <div className={styles.actions}>
            <button className={styles.secondaryButton} onClick={rereadProfile} type="button">
              Read the saved version
            </button>
          </div>
        </div>
      );
    }
    return null;
  };

  /**
   * Renders the picker: the search control and the reviewed entries that may still be added.
   * @returns The picker field and its result list.
   */
  const pickerPanel = (): JSX.Element => (
    <div className={styles.field}>
      <label className={styles.label} htmlFor={`${prefix}-skill-search`}>
        Find a skill to add
      </label>
      <input
        aria-describedby={access.describedBy("skills.selection", [`${prefix}-skill-search-hint`])}
        aria-invalid={access.invalid("skills.selection")}
        className={styles.input}
        id={`${prefix}-skill-search`}
        name="skill-search"
        onChange={(event) => {
          setSearch(event.target.value);
        }}
        type="search"
        value={search}
      />
      <p className={styles.hint} id={`${prefix}-skill-search-hint`}>
        Only reviewed skills are offered. Your search is matched against their names and identifiers
        on this device.
      </p>
      {access.error("skills.selection") === undefined ? null : (
        <p className={styles.error} id={`${access.id("skills.selection")}-error`}>
          {access.error("skills.selection")}
        </p>
      )}
      {results.length === 0 ? (
        <p className={styles.hint}>No reviewed skill matches this search.</p>
      ) : (
        <ul className={styles.searchResults}>
          {results.map((entry) => (
            <li className={styles.searchResult} key={entry.id}>
              <button
                className={styles.secondaryButton}
                onClick={() => {
                  addSkill(entry);
                }}
                type="button"
              >
                Add {entry.label}
              </button>
              <p className={styles.hint}>{entry.definition}</p>
            </li>
          ))}
        </ul>
      )}
    </div>
  );

  /**
   * Renders one selected skill: its name, its level choice and its optional references.
   * @param skill One selection from the device draft.
   * @returns The list item for that skill.
   */
  const selectedSkill = (skill: DraftSkill): JSX.Element => {
    const label = labelOf(catalog ?? [], skill.skillId);
    const levelField = `skills.${skill.skillId}.level` as const;
    const noteId = `${levelNotePrefix}-${skill.skillId}`;
    return (
      <li className={styles.skillItem} key={skill.skillId}>
        <h4 className={styles.skillTitle}>{label}</h4>
        <fieldset className={styles.fieldset}>
          <legend className={styles.legend}>How have you used {label}?</legend>
          <p className={styles.hint} id={noteId}>
            {LEVEL_NOTE}
          </p>
          {SELF_REPORTED_LEVELS.map((level, index) => {
            // The first radio carries the field's own identifier, so a summary entry linked to this
            // skill's level resolves to a control the reader can answer.
            const radioId =
              index === 0 ? access.id(levelField) : `${access.id(levelField)}-${level}`;
            return (
              <div className={styles.checkboxRow} key={level}>
                <input
                  aria-describedby={access.describedBy(levelField, [noteId])}
                  aria-invalid={access.invalid(levelField)}
                  checked={skill.level === level}
                  className={styles.checkbox}
                  id={radioId}
                  name={`level-${skill.skillId}`}
                  onChange={() => {
                    changeSkill(skill.skillId, { level });
                  }}
                  type="radio"
                  value={level}
                />
                <label htmlFor={radioId}>{LEVEL_LABELS[level]}</label>
              </div>
            );
          })}
          {access.error(levelField) === undefined ? null : (
            <p className={styles.error} id={`${access.id(levelField)}-error`}>
              {access.error(levelField)}
            </p>
          )}
        </fieldset>
        <div className={styles.field}>
          <label className={styles.label} htmlFor={`${prefix}-skill-${fieldOf(skill.skillId)}-refs`}>
            Experience you would cite for {label} (optional)
          </label>
          <input
            className={styles.input}
            id={`${prefix}-skill-${fieldOf(skill.skillId)}-refs`}
            name={`references-${skill.skillId}`}
            onChange={(event) => {
              // References are separated by commas, trimmed, and kept on this device only: the profile
              // commit carries canonical experience identifiers, and none exists before the journey.
              changeSkill(skill.skillId, {
                references: event.target.value
                  .split(",")
                  .map((entry) => entry.trim())
                  .filter((entry) => entry !== ""),
              });
            }}
            type="text"
            value={skill.references.join(", ")}
          />
          <p className={styles.hint}>
            A reference is your own note about where you used the skill. It is kept on this device
            with the rest of your draft and is not sent as evidence; the profile records the level you
            chose.
          </p>
        </div>
        <div className={styles.actions}>
          <button
            className={styles.secondaryButton}
            onClick={() => {
              removeSkill(skill.skillId);
            }}
            type="button"
          >
            Remove {label}
          </button>
        </div>
      </li>
    );
  };

  return (
    <>
      <StepErrorSummary
        access={access}
        errors={errors}
        stepLabel="Skills and experience"
        summaryRef={summaryRef}
      />
      <p className={styles.instruction}>
        Choose the skills you want your preparation aimed at, and say how you have used each one.
        Levels are self-reported answers, never a score and never proof of a skill.
      </p>
      {catalogFailure === null ? null : (
        <div className={styles.alert} role="alert">
          <p className={styles.alertTitle}>The reviewed skill list could not be read</p>
          <p>{catalogFailure}</p>
          <div className={styles.actions}>
            <button className={styles.button} onClick={onRetryCatalog} type="button">
              Try again
            </button>
          </div>
        </div>
      )}
      {catalog === null && catalogFailure === null ? (
        <LoadingState label="Loading the reviewed skill list" />
      ) : null}
      {catalog === null ? null : (
        <>
          {pickerPanel()}
          {skills.length === 0 ? null : (
            <ul className={styles.skillList}>{skills.map(selectedSkill)}</ul>
          )}
          {failurePanel()}
          {stage.kind === "saving" ? (
            <p className={styles.stepState} role="status">
              Saving your skill profile…
            </p>
          ) : null}
        </>
      )}
    </>
  );
}
