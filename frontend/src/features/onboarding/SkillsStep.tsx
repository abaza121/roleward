import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import type { JSX, KeyboardEvent, RefObject } from "react";
import { ApiError } from "../../api/client";
import { getSkillProfile, saveSkillProfile } from "../../api/skillProfile";
import type { SkillCatalogEntry } from "../../api/skillProfile";
import { LoadingState } from "../../components/LoadingState";
import { useSession } from "../auth/sessionContext";
import { StepErrorSummary } from "./StepErrorSummary";
import type { DraftSkill } from "./onboardingDraft";
import {
  boundedReferenceList,
  REFERENCE_MAX,
  SELF_REPORTED_LEVELS,
} from "./onboardingDraft";
import { createFieldAccess } from "./onboardingFields";
import { LEVEL_LABELS } from "./onboardingLabels";
import { profileSkillsOf } from "./onboardingProfile";
import { validateSkillsStep } from "./onboardingValidation";
import styles from "./OnboardingRail.module.css";

/**
 * Sentence that labels the level choice under every skill, in the same words for all of them.
 *
 * It says what the value is — the learner's own answer about how they have used the skill — and what
 * it is not. No member of the closed vocabulary is a score, an assessment or a claim about the
 * learner that anyone else has checked, and this sentence never suggests otherwise.
 */
const LEVEL_NOTE =
  "Every level here is self-reported: it is your own answer about how you have used the skill. " +
  "It is not a score, not an assessment and not a competence, and it is not checked by anyone.";

/**
 * Why the optional experience notes stay on this device, in the words the step shows beside them.
 *
 * The profile contract holds canonical `experience:<uuid7>` references to experience records that
 * already exist, and no record exists before the journey does. So the notes are not sent, and the
 * step says where they go instead: they travel with the draft to the goal page.
 */
const REFERENCE_NOTE =
  `One optional note of up to ${String(REFERENCE_MAX)} characters. It stays on this device with ` +
  "your draft and is not sent with your profile, because the profile can only point at experience " +
  "you have already saved and nothing is saved before your journey exists. Your note travels with " +
  "the draft to the goal page, where that journey can use it.";

/** How many catalogue entries the search result list offers at once. */
const RESULTS_MAX = 12;

/** What the profile half of this step is currently doing. */
type ProfileStage =
  | { readonly kind: "idle" }
  | { readonly kind: "saving" }
  | { readonly kind: "conflict"; readonly message: string }
  | { readonly kind: "failed"; readonly message: string };

/** What the last profile read reported, so a commit can explain why it is blocked. */
type ProfileReadFailure =
  | { readonly kind: "unknown" }
  | { readonly kind: "failed"; readonly message: string };

/** What the profile read found, before the step may commit. */
type ProfileVersion =
  | { readonly kind: "unknown" }
  | { readonly kind: "none" }
  | { readonly kind: "at"; readonly version: number };

/**
 * Reports whether one reviewed entry matches a search term.
 *
 * The term is already trimmed and lower-cased by the caller, and the label and the definition are
 * lower-cased here, so a search is case-insensitive on both. The definition is searched as well as
 * the name because a learner recognises a skill by what the reviewed entry says it is, not only by
 * the word the catalogue gave it.
 * @param entry One reviewed catalogue entry.
 * @param term Trimmed, lower-cased query; the empty string matches everything.
 * @returns True when the entry should appear in the result list.
 */
function matchesTerm(entry: SkillCatalogEntry, term: string): boolean {
  return (
    entry.label.toLowerCase().includes(term) || entry.definition.toLowerCase().includes(term)
  );
}

/**
 * Reads the sentence a screen reader announces after a search change.
 *
 * The count is the polite announcement the combobox cannot make on its own: it says how many
 * reviewed entries the query found, or that it found none, so the list is never silently empty.
 * @param count Number of result options the list offers.
 * @param term Trimmed query the learner typed, or the empty string.
 * @returns One sentence describing the result list.
 */
function describeResults(count: number, term: string): string {
  if (count === 0) {
    return term === ""
      ? "No reviewed skill is available to add."
      : `No reviewed skill matches “${term}”. Nothing was added or invented for this search.`;
  }
  const subject = count === 1 ? "1 reviewed skill matches" : `${String(count)} reviewed skills match`;
  return (
    `${subject}${term === "" ? "" : ` “${term}”`}. ` +
    "Use the arrow keys to move through the list, then press Enter to add one."
  );
}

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
 *
 * It is the same encoding `onboardingFields` applies to an answer name, so an option identifier and
 * the field identifier of the same skill cannot disagree.
 * @param skillId Canonical `skill:<slug>` identifier.
 * @returns The identifier with every non-alphanumeric run replaced by one dash.
 */
function fieldSegmentOf(skillId: string): string {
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
  // The active option is held by identifier rather than by position, so a list that changes under a
  // key press cannot leave the highlight on — and Enter picking — an entry the query did not show.
  const [activeId, setActiveId] = useState<string | null>(null);
  // The list can be closed without clearing the query, which is what Escape does: the reader keeps
  // the words they typed and can bring the matches back with an arrow key or another character.
  const [listOpen, setListOpen] = useState(true);
  const [selectionNotice, setSelectionNotice] = useState<string | null>(null);
  const [stage, setStage] = useState<ProfileStage>({ kind: "idle" });
  const [readAttempt, setReadAttempt] = useState(0);
  const [readFailure, setReadFailure] = useState<ProfileReadFailure>({ kind: "unknown" });
  const inFlight = useRef(false);

  const csrfToken = session?.csrf_token ?? null;

  // The version a save asserts is the version the owner's profile is at. An owner with no profile yet
  // is the documented `NOT_FOUND`, which is not a failure here: it means the first save asserts no
  // version at all. Any other failure leaves the version unknown, so Continue then refuses to guess
  // and the step offers the same read again instead of a save that could overwrite a newer version.
  useEffect(() => {
    const controller = new AbortController();
    getSkillProfile({ signal: controller.signal }).then(
      (profile) => {
        if (!controller.signal.aborted) {
          setProfileVersion({ kind: "at", version: profile.version });
          setReadFailure({ kind: "unknown" });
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
        // A first save is the only case in which "no version" is right, and it is the documented
        // absence. Everything else is a failure the learner can retry, never an empty profile.
        if (error instanceof ApiError && error.code === "NOT_FOUND") {
          setProfileVersion({ kind: "none" });
          setReadFailure({ kind: "unknown" });
          return;
        }
        setProfileVersion({ kind: "unknown" });
        setReadFailure({
          kind: "failed",
          message:
            error instanceof ApiError
              ? error.message
              : "The saved skill profile could not be read. Check your connection and try again.",
        });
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

  // The search matches a label and a definition, case-insensitively and after trimming, because a
  // learner looks for a skill by its name and recognises it by what the entry says it is. The
  // identifier is deliberately not searched: it is an internal canonical name, not the words the
  // catalogue publishes. The list is capped so a large catalogue still renders one readable list.
  const term = search.trim().toLowerCase();
  const results = useMemo(
    () =>
      (catalog ?? [])
        .filter((entry) => isSelectable(entry) && !selectedIds.has(entry.id))
        .filter((entry) => matchesTerm(entry, term))
        .slice(0, RESULTS_MAX),
    [catalog, selectedIds, term],
  );

  // A query that names a skill already on the list finds nothing to offer, so the step says why
  // instead of leaving the reader to conclude the reviewed catalogue lost the entry.
  const alreadySelected = useMemo(
    () =>
      (catalog ?? []).filter(
        (entry) => isSelectable(entry) && selectedIds.has(entry.id) && matchesTerm(entry, term),
      ),
    [catalog, selectedIds, term],
  );
  const activeIndex = results.findIndex((entry) => entry.id === activeId);
  const showList = listOpen && results.length > 0;

  /**
   * Reads the selected skills as one sentence for the announcement beside the picker.
   *
   * The labels come from the reviewed catalogue, so the sentence repeats what the catalogue publishes
   * rather than an identifier, and it is the step's own statement of what is currently chosen.
   */
  const selectedLabels = useMemo(
    () => skills.map((skill) => labelOf(catalog ?? [], skill.skillId)).join(", "),
    [catalog, skills],
  );
  const listId = `${prefix}-skill-search-results`;
  const countId = `${prefix}-skill-search-count`;
  // The search field is the control the `skills.selection` answer is edited in, so it carries that
  // answer's own identifier: the empty-list message is about this field, and the summary entry that
  // links to it has to reach a control the reader can type in.
  const selectionFieldId = access.id("skills.selection");
  const searchValue = search.trim();

  /**
   * Reads the sentence the picker's live region announces.
   *
   * A statement about what just happened — a skill added, or a refusal to add one twice — is the
   * most specific thing to say, so it wins; otherwise the count describes the list, and a query that
   * matched nothing argues that no entry was invented for it.
   */
  const resultNotice = (): string => {
    if (results.length === 0 && alreadySelected.length > 0) {
      // Nothing is offered because the query only reached skills that are already chosen; that is a
      // different sentence from "the catalogue has nothing", and it is the true one.
      const labels = alreadySelected.map((entry) => entry.label).join(", ");
      const verb = alreadySelected.length === 1 ? "is" : "are";
      return (
        `${labels} ${verb} already on your list, so ${alreadySelected.length === 1 ? "it is" : "they are"} ` +
        "not offered again. Each skill appears once."
      );
    }
    if (selectionNotice !== null) {
      return selectionNotice;
    }
    return describeResults(results.length, searchValue);
  };

  /**
   * Moves through the result list from the search field.
   *
   * Focus never leaves the field: the active option is named by `aria-activedescendant`, which is
   * the combobox pattern, so a learner can type, arrow through the matches and press Enter without
   * the caret moving. Escape closes the list and keeps the query; a second Escape, with the list
   * already closed, clears it, so the whole reviewed list is one keystroke away.
   * @param event Key press on the search field.
   */
  const onSearchKeyDown = (event: KeyboardEvent<HTMLInputElement>): void => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      if (results.length === 0) {
        return;
      }
      event.preventDefault();
      setListOpen(true);
      const next =
        event.key === "ArrowDown"
          ? (activeIndex + 1) % results.length
          : activeIndex <= 0
            ? results.length - 1
            : activeIndex - 1;
      setActiveId(results[next]?.id ?? null);
      return;
    }
    if (event.key === "Enter") {
      const active = results[activeIndex];
      if (active === undefined || !showList) {
        return;
      }
      event.preventDefault();
      addSkill(active);
      return;
    }
    if (event.key === "Escape") {
      // One Escape closes the list; a second, with nothing left to close, clears the query. Neither
      // removes a chosen skill, so Escape can never lose an answer.
      event.preventDefault();
      if (!listOpen && search !== "") {
        setSearch("");
        return;
      }
      if (!listOpen) {
        return;
      }
      setActiveId(null);
      setListOpen(false);
    }
  };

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
   *
   * A canonical skill appears once in a profile version, so a second attempt is refused in words
   * rather than appended: a draft holding the same skill twice could never be saved.
   * @param entry The reviewed entry the learner picked.
   */
  const addSkill = useCallback(
    (entry: SkillCatalogEntry): void => {
      if (selectedIds.has(entry.id)) {
        setSelectionNotice(`${entry.label} is already on your list, so it was not added again.`);
        return;
      }
      setSelectionNotice(
        `${entry.label} was added to your list. Say how you have used it, then continue.`,
      );
      setActiveId(null);
      setListOpen(true);
      setSearch("");
      onChange([...skills, { skillId: entry.id, level: null, references: [] }]);
    },
    [onChange, selectedIds, skills],
  );

  /**
   * Removes one selected skill.
   * @param skillId Canonical identifier of the skill to remove.
   */
  const removeSkill = useCallback(
    (skillId: string): void => {
      setSelectionNotice(null);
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
    // An unreadable profile version blocks the commit even when nothing about it is on screen: a
    // save that asserted a guessed version could overwrite a version this device has never seen.
    if (profileVersion.kind === "unknown") {
      const reading = readFailure.kind === "failed";
      setStage({
        kind: "failed",
        message: reading
          ? "The saved skill profile could not be read, so this save would not know which version " +
            "it is replacing. Nothing you chose has been lost; read the saved version and try again."
          : "The saved skill profile is still being read. Nothing has been sent yet; try again in a " +
            "moment, or read the saved version first.",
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
  }, [csrfToken, expireSession, onCommitted, onRefused, profileVersion, readFailure.kind, skills]);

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
    setReadFailure({ kind: "unknown" });
    setReadAttempt((previous) => previous + 1);
  }, []);

  /**
   * Renders the panel explaining a save that did not commit.
   *
   * Neither panel carries a save action: Continue is the rail's only commit, so the recovery offered
   * here is the re-read that makes the next Continue correct. A second Save button would be a second
   * way to write the profile, which ADR-015 §1 rules out.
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
            saved version to learn where it is now, then press Continue to send these same answers
            again.
          </p>
          <div className={styles.actions}>
            <button className={styles.secondaryButton} onClick={rereadProfile} type="button">
              Re-read the saved version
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
   * Renders what the profile read reported, before anything is saved.
   *
   * Three states, three sentences: an owner with no profile yet is told this first save creates one,
   * a reader that has not answered yet is told to wait, and a real failure is explained with the same
   * read offered again. Only the failure is an alert, because only the failure is an error.
   * @returns The notice, the pending statement or the failure alert.
   */
  const readPanel = (): JSX.Element | null => {
    if (readFailure.kind === "failed") {
      return (
        <div className={styles.alert} role="alert">
          <p className={styles.alertTitle}>The saved skill profile could not be read</p>
          <p>{readFailure.message}</p>
          <p>
            Nothing has been sent, so no version was replaced. Until the saved version is known this
            step will not save, because a save has to say which version it replaces.
          </p>
          <div className={styles.actions}>
            <button className={styles.secondaryButton} onClick={rereadProfile} type="button">
              Read the saved version again
            </button>
          </div>
        </div>
      );
    }
    if (profileVersion.kind === "none") {
      return (
        <p className={styles.notice}>
          No skill profile is saved for your account yet, so this step will create the first one
          when you continue. Nothing from an earlier account is shown here.
        </p>
      );
    }
    if (profileVersion.kind === "unknown") {
      return (
        <p className={styles.stepState} role="status">
          Reading the skill profile you have saved…
        </p>
      );
    }
    return null;
  };

  /**
   * Renders the picker: the search control and the reviewed entries that may still be added.
   *
   * The control is a combobox over the list of matches, because the list is not a menu and the focus
   * stays in the field: `aria-controls` names the listbox, `aria-activedescendant` names the option
   * arrow keys moved to, and the count is a polite live region of its own. Every result says what
   * the entry is, so the choice is made from reviewed content rather than from a name alone.
   * @returns The picker field and its result list.
   */
  const pickerPanel = (): JSX.Element => (
    <div className={styles.field}>
      <label className={styles.label} htmlFor={selectionFieldId}>
        Find a skill to add
      </label>
      <input
        aria-activedescendant={
          showList && activeIndex >= 0 && results[activeIndex] !== undefined
            ? `${listId}-option-${fieldSegmentOf(results[activeIndex].id)}`
            : undefined
        }
        aria-autocomplete="list"
        aria-controls={showList ? listId : undefined}
        aria-describedby={access.describedBy("skills.selection", [
          `${prefix}-skill-search-hint`,
          countId,
        ])}
        aria-expanded={showList}
        aria-invalid={access.invalid("skills.selection")}
        autoComplete="off"
        className={styles.input}
        id={selectionFieldId}
        name="skill-search"
        onChange={(event) => {
          // A new query is a new question: it reopens the list, drops the previous answer's
          // sentence, and the count then describes the list this query produced.
          setSelectionNotice(null);
          setListOpen(true);
          setSearch(event.target.value);
        }}
        onKeyDown={onSearchKeyDown}
        role="combobox"
        type="search"
        value={search}
      />
      <p className={styles.hint} id={`${prefix}-skill-search-hint`}>
        Only reviewed skills are offered. Your search is matched, on this device, against the name
        and the definition the reviewed entry publishes.
      </p>
      {access.error("skills.selection") === undefined ? null : (
        <p className={styles.error} id={`${access.id("skills.selection")}-error`}>
          {access.error("skills.selection")}
        </p>
      )}
      <p aria-live="polite" className={styles.hint} id={countId} role="status">
        {resultNotice()}
      </p>
      {showList ? (
        <ul
          aria-label="Reviewed skills to add"
          className={styles.searchResults}
          id={listId}
          role="listbox"
        >
          {results.map((entry, index) => {
            const optionId = `${listId}-option-${fieldSegmentOf(entry.id)}`;
            return (
              <li
                aria-selected={index === activeIndex}
                className={styles.searchResult}
                id={optionId}
                key={entry.id}
                role="option"
                // A click anywhere on the option adds the entry, so the row is one target rather
                // than a button beside text nothing can be done with.
                onClick={() => {
                  addSkill(entry);
                }}
                onMouseDown={(event) => {
                  // The press must not take focus off the field, or the list would close under it.
                  event.preventDefault();
                }}
              >
                <span className={styles.searchResultLabel}>{entry.label}</span>
                <span className={styles.hint}>{entry.definition}</span>
              </li>
            );
          })}
        </ul>
      ) : null}
      {results.length < RESULTS_MAX ? null : (
        <p className={styles.hint}>
          Only the first {String(RESULTS_MAX)} matches are listed. Type more of the name to narrow the
          list; nothing is added on your behalf.
        </p>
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
        {/* The skill name is the third level of the rail's outline: the step's own `h2` is the
            second, so an `h4` here would skip a level and axe reports `heading-order`. The text and
            the position are unchanged, and the level control below keeps its own `<legend>`. */}
        <h3 className={styles.skillTitle}>{label}</h3>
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
          <label
            className={styles.label}
            htmlFor={`${prefix}-skill-${fieldSegmentOf(skill.skillId)}-refs`}
          >
            Experience you would cite for {label} (optional)
          </label>
          <input
            className={styles.input}
            id={`${prefix}-skill-${fieldSegmentOf(skill.skillId)}-refs`}
            maxLength={REFERENCE_MAX}
            name={`references-${skill.skillId}`}
            onChange={(event) => {
              // The note is split into the draft's bounded reference list, so the stored draft and
              // this control hold the same bounded value. It stays on this device: the profile
              // commit carries canonical experience identifiers, and none exists before the journey.
              changeSkill(skill.skillId, {
                references: boundedReferenceList(event.target.value),
              });
            }}
            type="text"
            value={skill.references.join(", ")}
          />
          <p className={styles.hint}>{REFERENCE_NOTE}</p>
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
        Levels are self-reported answers about your own use of a skill: never a score, never an
        assessment and never proof that a skill is held. Continuing saves the profile and leaves this
        step, so this is the only action that writes it.
      </p>
      {readPanel()}
      <p className={styles.stepState}>
        {skills.length === 0
          ? "No skill is on your list yet. Search the reviewed list and add one."
          : `On your list: ${selectedLabels}.`}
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
