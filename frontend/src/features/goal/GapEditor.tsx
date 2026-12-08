/**
 * The gap editor: add a canonical skill to the goal's targets, or drop a target, one revision at a
 * time.
 *
 * **One change, one revision.** The learner stages exactly one change — a reviewed skill chosen from
 * the catalogue, or one target of the goal marked for removal — and states it with one control. That
 * control sends one `editGoalTargets` call carrying the goal version the page last read, and nothing
 * is sent while a change is only staged, so a learner never writes a revision they did not ask for.
 * The revision is atomic on the server and the page renders the version it returned.
 *
 * **The consequence of a removal comes from the target's `basis`.** Only `job_requirement` is an
 * employer's own ask (D-27), so the copy is written per basis by `removalConsequence`: an employer
 * target states which requirement stays stored and is now uncovered, and a template or learner-added
 * target says what it was instead. A single generic warning would assert an employer requirement
 * behind every target, which is exactly the provenance claim this page may not make.
 *
 * **A target edit never touches evidence.** Adding or removing a target changes which skills the goal
 * asks for. It creates, changes and deletes no evidence record, and it removes no requirement, so the
 * result statement says both where they apply and no count, percentage or mastery claim appears
 * anywhere in it.
 *
 * **A stale refusal keeps the staged change.** A `409 STALE_VERSION` never clears the search, the
 * chosen skill or the marked target. The editor says which version the server holds, keeps the
 * change, and offers one explicit control that states the same change against that version; the page
 * re-reads the goal and the gap so both are known before the learner acts. Nothing is replayed or
 * merged automatically.
 *
 * **Announcements go through the page's one live region.** The page owns the polite status element,
 * so the editor reports through `onAnnounce` rather than rendering a second one: two live regions on
 * one page would make a screen reader read a refusal twice. A failure additionally moves focus to the
 * editor's own error summary, whose entry links to the control the change was made on.
 *
 * **The add path is one labelled disclosure.** The search and its result list fold behind "Add a
 * skill from the reviewed catalogue", so the removal list — the part that states what each removal
 * costs — stays in the open. The disclosure is a native `<details>`/`<summary>`: Enter and Space
 * toggle it without script, folding it takes the field out of the tab order, and opening it moves no
 * focus. It starts expanded, because adding is the editor's other half and a learner who came here to
 * add a target should not have to open a second control first; one press folds it away.
 *
 * The search is a combobox over the reviewed catalogue, following the control the skill profile step
 * publishes: only `accepted` entries are offered, the count is a live region, the active option is
 * named by `aria-activedescendant` so focus stays in the field, and Enter chooses. The catalogue is
 * read through the seam's `listSkills`, because the profile step's control is not exported as a
 * component and this feature may not edit that feature's files.
 */
import { useEffect, useRef, useState } from "react";
import type { JSX, KeyboardEvent } from "react";
import { editGoalTargets } from "../../api/goal";
import type { Goal, GoalRead, GoalTarget } from "../../api/goal";
import type { SkillCatalogEntry } from "../../api/skillProfile";
import { useSession } from "../auth/sessionContext";
import { BASIS_LABELS, targetBasisGroups } from "./goalView";
import {
  isAlreadyTargeted,
  pendingLabel,
  removalConsequence,
  revisionStatement,
} from "./gapEdit";
import type { PendingEdit } from "./gapEdit";
import { failureFacts, isStale } from "./goalFailure";
import type { ReadFailure } from "./goalFailure";
import { useSkillCatalogue } from "./useSkillCatalogue";
import styles from "./GoalPage.module.css";

/** How many reviewed catalogue entries the search offers at once. */
const RESULTS_MAX = 12;

/** What the editor's last revision is doing, or what it reported. */
type RevisionStage =
  | { readonly kind: "idle" }
  | { readonly kind: "sending" }
  | {
      /** The server refused the revision because the goal moved on. */
      readonly kind: "stale";
      /** Version the refused revision asserted, or null when the refusal published none. */
      readonly expectedVersion: number | null;
      /** Version the server holds, or null when the refusal published none. */
      readonly actualVersion: number | null;
    }
  | {
      /** The revision did not commit, either before it was sent or as a typed refusal. */
      readonly kind: "refused";
      /** This page's own sentence about what did not happen, naming a code only when one arrived. */
      readonly text: string;
      /** What a refused request reported, or null when nothing was sent at all. */
      readonly failure: ReadFailure | null;
    };

/** One focus request, counted so a second refusal still moves focus after its own render. */
type FocusRequest = {
  /** Which element receives focus: the failure summary or the revision statement. */
  readonly target: "summary" | "result";
  /** How many requests have been made, so a repeated outcome is a new request. */
  readonly count: number;
};

/** No focus has been requested yet. */
const NO_FOCUS: FocusRequest = { target: "summary", count: 0 };

/**
 * Reports whether one reviewed entry matches a search term.
 *
 * The label and the definition are searched, both case-insensitively, because a learner recognises a
 * skill by what the reviewed entry says it is and not only by the word the catalogue gave it. The
 * identifier is not searched: it is an internal canonical name, not the catalogue's published words.
 * @param entry One reviewed catalogue entry.
 * @param term Trimmed, lower-cased query; the empty string matches everything.
 * @returns True when the entry belongs in the result list.
 */
function matchesTerm(entry: SkillCatalogEntry, term: string): boolean {
  return entry.label.toLowerCase().includes(term) || entry.definition.toLowerCase().includes(term);
}

/**
 * Reads the sentence that describes the search's result list.
 *
 * The count is what the combobox cannot say on its own, and the empty answer says that nothing was
 * added or invented for the query, so an unmatched search never reads as a missing catalogue.
 * @param count Number of options the list offers.
 * @param term Trimmed query the learner typed, or the empty string.
 * @returns One sentence describing the list.
 */
function describeResults(count: number, term: string): string {
  if (count === 0) {
    return term === ""
      ? "No reviewed skill is available to add to this goal."
      : `No reviewed skill matches “${term}”. Nothing was added or invented for this search.`;
  }
  const subject = count === 1 ? "1 reviewed skill matches" : `${String(count)} reviewed skills match`;
  return (
    `${subject}${term === "" ? "" : ` “${term}”`}. ` +
    "Use the arrow keys to move through the list, then press Enter to stage one."
  );
}

/**
 * Writes the sentence a stale refusal announces.
 *
 * An unpublished version is stated as unpublished rather than guessed, and both cases say the change
 * is still on screen and nothing was written, because that is what the refusal established.
 * @param expectedVersion Version the refused revision asserted, or null when none was published.
 * @param actualVersion Version the server holds, or null when none was published.
 * @returns The sentence the page announces.
 */
function staleSentence(expectedVersion: number | null, actualVersion: number | null): string {
  if (expectedVersion === null || actualVersion === null) {
    return (
      "The server holds a different version of this goal. Nothing was written, and the change you " +
      "chose is still here."
    );
  }
  return (
    `You read version ${String(expectedVersion)} and the server now holds version ` +
    `${String(actualVersion)}. Nothing was written, and the change you chose is still here.`
  );
}

/**
 * Turns a canonical skill identifier into a fragment-safe identifier segment.
 * @param skillId Canonical `skill:<slug>` identifier.
 * @returns The identifier with every non-alphanumeric run replaced by one dash.
 */
function fieldSegmentOf(skillId: string): string {
  return skillId.replace(/[^A-Za-z0-9]+/gu, "-");
}

/** Props of the gap editor. */
export type GapEditorProps = {
  /** Journey whose goal is revised, from the caller's authorised read. */
  readonly journeyId: string;
  /** Identifier prefix that keeps these controls apart from the rest of the page. */
  readonly prefix: string;
  /** The goal version the page is showing; its version is the one a revision asserts. */
  readonly goal: Goal;
  /** Session token the revision requires, or null while the session is not known yet. */
  readonly csrfToken: string | null;
  /** Publishes one sentence to the page's single polite live region. */
  readonly onAnnounce: (text: string) => void;
  /** Reports the revision the server answered, so the page renders that version and its gap. */
  readonly onCommitted: (read: GoalRead, edit: PendingEdit) => void;
  /** Reports a stale refusal, so the page re-reads the goal and the gap. */
  readonly onStale: () => void;
};

/**
 * The gap editor: the canonical-skill search, the pending change and one control per target.
 * @param props Journey, the goal version on screen, the session token and the page's callbacks.
 * @returns The editor's labelled region.
 */
export function GapEditor({
  journeyId,
  prefix,
  goal,
  csrfToken,
  onAnnounce,
  onCommitted,
  onStale,
}: GapEditorProps): JSX.Element {
  const { expireSession } = useSession();
  const catalogue = useSkillCatalogue();
  const [pending, setPending] = useState<PendingEdit | null>(null);
  const [search, setSearch] = useState("");
  // The active option is held by identifier rather than by position, so a list that changes under a
  // key press cannot leave Enter staging an entry the query no longer shows.
  const [activeId, setActiveId] = useState<string | null>(null);
  const [listOpen, setListOpen] = useState(true);
  const [stage, setStage] = useState<RevisionStage>({ kind: "idle" });
  const [result, setResult] = useState<string | null>(null);
  const [focusRequest, setFocusRequest] = useState<FocusRequest>(NO_FOCUS);
  const summaryRef = useRef<HTMLDivElement>(null);
  const resultRef = useRef<HTMLParagraphElement>(null);

  const titleId = `${prefix}-gap-editor-title`;
  const searchId = `${prefix}-gap-editor-search`;
  const listId = `${prefix}-gap-editor-results`;
  const countId = `${prefix}-gap-editor-count`;
  const term = search.trim().toLowerCase();
  const offered = catalogue.addable.filter((entry) => !isAlreadyTargeted(goal, entry.id));
  const results = offered.filter((entry) => matchesTerm(entry, term)).slice(0, RESULTS_MAX);
  const already = catalogue.addable.filter(
    (entry) => isAlreadyTargeted(goal, entry.id) && matchesTerm(entry, term),
  );
  const activeIndex = results.findIndex((entry) => entry.id === activeId);
  const showList = listOpen && results.length > 0;
  const busy = stage.kind === "sending";

  // Focus moves after the render that inserted its target, so the summary or the revision statement
  // exists when it is focused; otherwise an outcome would leave focus on a spent control with no
  // explanation nearby.
  useEffect(() => {
    if (focusRequest.count === 0) {
      return;
    }
    if (focusRequest.target === "result") {
      resultRef.current?.focus();
      return;
    }
    summaryRef.current?.focus();
  }, [focusRequest]);

  /** Publishes the sentence that describes the list, unless a staged change has its own news. */
  const countSentence = (): string => {
    if (results.length === 0 && already.length > 0) {
      const labels = already.map((entry) => entry.label).join(", ");
      return (
        `${labels} ${already.length === 1 ? "is" : "are"} already a target of this goal, so ` +
        `${already.length === 1 ? "it is" : "they are"} not offered again. Each skill is a target once.`
      );
    }
    return describeResults(results.length, term);
  };

  /**
   * Stages one reviewed catalogue entry as the change to send.
   *
   * A skill the goal already targets is refused here rather than sent and refused by the server: one
   * goal version carries each skill once, so a second attempt could never commit. Nothing is sent
   * while staging.
   * @param entry The reviewed entry the learner picked.
   */
  const chooseEntry = (entry: SkillCatalogEntry): void => {
    if (isAlreadyTargeted(goal, entry.id)) {
      onAnnounce(`${entry.label} is already a target of this goal, so it was not staged again.`);
      setSearch("");
      setActiveId(null);
      return;
    }
    setPending({ kind: "add", entry });
    setStage({ kind: "idle" });
    setResult(null);
    setSearch("");
    setActiveId(null);
    setListOpen(true);
    onAnnounce(
      `${entry.label} is staged to be added to this goal. Nothing has been sent yet; use “Send this ` +
        "revision” to state it.",
    );
  };

  /**
   * Stages one of the goal's own targets for removal.
   * @param target The target exactly as the goal version on screen published it.
   */
  const chooseRemoval = (target: GoalTarget): void => {
    setPending({ kind: "remove", target });
    setStage({ kind: "idle" });
    setResult(null);
    setSearch("");
    setActiveId(null);
    onAnnounce(
      `${target.skill_id} is staged for removal. Nothing has been sent yet; use “Send this revision” ` +
        "to state it.",
    );
  };

  /**
   * States the staged change as one revision at the goal version the page last read.
   *
   * The version is always carried, so a goal that moved on is the server's stale refusal rather than
   * a silent overwrite. A stale refusal keeps the staged change and reports the versions; any other
   * refusal keeps it too and focuses the summary. Nothing is retried here.
   * @param edit The staged change.
   */
  const send = async (edit: PendingEdit): Promise<void> => {
    if (csrfToken === null) {
      expireSession();
      return;
    }
    // An addition is only ever a skill the reviewed catalogue publishes, so a staged entry the
    // catalogue no longer offers is refused here rather than sent to be refused as unknown.
    if (edit.kind === "add" && !catalogue.addable.some((entry) => entry.id === edit.entry.id)) {
      const text = `${edit.entry.id} is not in the reviewed catalogue this page read, so nothing was sent.`;
      setStage({ kind: "refused", text, failure: null });
      onAnnounce(text);
      setFocusRequest((previous) => ({ target: "summary", count: previous.count + 1 }));
      return;
    }
    setStage({ kind: "sending" });
    onAnnounce("Sending one revision of this goal's targets.");
    try {
      const read = await editGoalTargets({
        journeyId,
        add: edit.kind === "add" ? [{ skillId: edit.entry.id, learnerAction: null }] : [],
        remove: edit.kind === "remove" ? [edit.target.skill_id] : [],
        expectedVersion: goal.version,
        csrfToken,
      });
      setStage({ kind: "idle" });
      setPending(null);
      setSearch("");
      setActiveId(null);
      if (read.kind === "not_covered") {
        setResult(null);
        onAnnounce(
          "The revision was saved, and the reviewed catalogue cannot cover this goal's targets. " +
            "Nothing was invented to stand in for them.",
        );
        onCommitted(read, edit);
        return;
      }
      const statement = revisionStatement(edit, read.goal);
      setResult(statement);
      // The announcement is its own shorter sentence and the statement is rendered where the reader
      // looks next, so one outcome is not read out twice in the same words.
      onAnnounce(
        `Your goal was saved as version ${String(read.goal.version)}. ` +
          "No evidence was added, changed or deleted.",
      );
      setFocusRequest((previous) => ({ target: "result", count: previous.count + 1 }));
      onCommitted(read, edit);
    } catch (error: unknown) {
      if (isStale(error)) {
        const facts = failureFacts(error);
        setStage({
          kind: "stale",
          expectedVersion: facts.expectedVersion,
          actualVersion: facts.actualVersion,
        });
        onAnnounce(staleSentence(facts.expectedVersion, facts.actualVersion));
        onStale();
        return;
      }
      const facts = failureFacts(error);
      setStage({
        kind: "refused",
        text:
          facts.code === null
            ? "The request did not reach the server, so nothing is known about this revision."
            : `The server answered ${facts.code}.`,
        failure: facts,
      });
      setResult(null);
      onAnnounce(
        "Your revision was not saved. The change you chose is still here and nothing was written.",
      );
      setFocusRequest((previous) => ({ target: "summary", count: previous.count + 1 }));
      if (facts.status === 401) {
        expireSession();
      }
    }
  };

  /**
   * Moves through the result list from the search field.
   *
   * Focus never leaves the field: the active option is named by `aria-activedescendant`, which is the
   * combobox pattern, so a learner can type, arrow through the matches and press Enter without the
   * caret moving. Escape closes the list and keeps the query; a second Escape clears it.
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
      chooseEntry(active);
      return;
    }
    if (event.key === "Escape") {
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

  /** Works out which control the failure summary links to, for the change that was staged. */
  const problemAnchor = (): string =>
    pending === null
      ? searchId
      : pending.kind === "add"
        ? searchId
        : `${prefix}-gap-editor-target-${fieldSegmentOf(pending.target.skill_id)}`;

  const stale = stage.kind === "stale" ? stage : null;
  const refused = stage.kind === "refused" ? stage : null;

  return (
    <section aria-labelledby={titleId} className={styles.panel}>
      <h2 className={styles.panelTitle} id={titleId}>
        Change what this goal asks for
      </h2>
      <p className={styles.body}>
        Add a skill from the reviewed catalogue, or drop a target this goal no longer needs. One
        change is sent as one revision, at the version this page read: the server appends a new goal
        version and the earlier ones stay readable. A target edit is about what the goal asks for; it
        never adds, changes or deletes an evidence record.
      </p>

      {refused === null ? null : (
        <div className={styles.summary} ref={summaryRef} role="alert" tabIndex={-1}>
          <p className={styles.summaryTitle}>
            Your revision was not saved
          </p>
          <ul className={styles.summaryList}>
            <li>
              <a
                className={styles.summaryLink}
                href={`#${problemAnchor()}`}
                onClick={(event) => {
                  event.preventDefault();
                  document.getElementById(problemAnchor())?.focus();
                }}
              >
                {refused.text} The change you chose is still here.
              </a>
            </li>
          </ul>
        </div>
      )}

      {stale === null ? null : (
        <div className={styles.alert}>
          <p className={styles.alertTitle}>This goal moved on while you were editing it</p>
          <p>{staleSentence(stale.expectedVersion, stale.actualVersion)}</p>
          {stale.actualVersion === null ? (
            <p>
              The server did not publish the version it holds, so this page cannot state the change
              against it. The goal and the gap have been read again below.
            </p>
          ) : (
            <div className={styles.actions}>
              <button
                className={styles.secondaryButton}
                disabled={pending === null || busy}
                onClick={() => {
                  if (pending !== null) {
                    void send(pending);
                  }
                }}
                type="button"
              >
                State this change against version {stale.actualVersion}
              </button>
            </div>
          )}
        </div>
      )}

      {/* The add path folds behind this summary; the removal list below it stays in the open. */}
      <details className={styles.disclosure} open>
        <summary className={styles.disclosureSummary}>
          Add a skill from the reviewed catalogue
        </summary>
        <div className={styles.disclosureBody}>
          <div className={styles.field}>
            <label className={styles.label} htmlFor={searchId}>
              Find a reviewed skill to add
            </label>
            <input
              aria-activedescendant={
                showList && activeIndex >= 0 && results[activeIndex] !== undefined
                  ? `${listId}-option-${fieldSegmentOf(results[activeIndex].id)}`
                  : undefined
              }
              aria-autocomplete="list"
              aria-controls={showList ? listId : undefined}
              aria-describedby={`${searchId}-hint ${countId}`}
              aria-expanded={showList}
              autoComplete="off"
              className={styles.input}
              disabled={busy}
              id={searchId}
              name="gap-editor-skill-search"
              onChange={(event) => {
                setListOpen(true);
                setSearch(event.target.value);
              }}
              onKeyDown={onSearchKeyDown}
              role="combobox"
              type="search"
              value={search}
            />
            <p className={styles.hint} id={`${searchId}-hint`}>
              Only reviewed skills are offered, and each skill can be a target once. The search matches
              a name and its definition on this device; nothing is invented for a query that finds
              none.
            </p>
            <p aria-live="polite" className={styles.hint} id={countId}>
              {countSentence()}
            </p>
            {catalogue.state.kind === "failed" ? (
              <div className={styles.notice}>
                <p>
                  The reviewed skill catalogue could not be read, so no skill can be added here.
                  Removing a target still works, and nothing was changed.
                </p>
                <div className={styles.actions}>
                  <button className={styles.secondaryButton} onClick={catalogue.retry} type="button">
                    Try reading the catalogue again
                  </button>
                </div>
              </div>
            ) : null}
            {showList ? (
              <ul
                aria-label="Reviewed skills this goal may ask for"
                className={styles.searchResults}
                id={listId}
                role="listbox"
              >
                {results.map((entry, index) => (
                  <li
                    aria-selected={index === activeIndex}
                    className={styles.searchResult}
                    id={`${listId}-option-${fieldSegmentOf(entry.id)}`}
                    key={entry.id}
                    onClick={() => {
                      chooseEntry(entry);
                    }}
                    onMouseDown={(event) => {
                      // The press must not take focus off the field, or the list would close under it.
                      event.preventDefault();
                    }}
                    role="option"
                  >
                    <span className={styles.searchResultLabel}>{entry.label}</span>
                    <span className={styles.hint}>{entry.definition}</span>
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        </div>
      </details>

      {pending === null ? null : (
        <div className={styles.notice}>
          <h3 className={styles.subheading}>The change waiting to be sent</h3>
          <p className={styles.rowTitle}>{pendingLabel(pending)}</p>
          <p className={styles.rowFact}>
            {pending.kind === "add"
              ? "It would be added as your own target from the reviewed catalogue, not as an employer requirement, and it adds no evidence."
              : removalConsequence(pending.target)}
          </p>
          <div className={styles.actions}>
            <button
              className={styles.secondaryButton}
              disabled={busy || csrfToken === null}
              onClick={() => {
                void send(pending);
              }}
              type="button"
            >
              Send this revision
            </button>
            <button
              className={styles.secondaryButton}
              disabled={busy}
              onClick={() => {
                setPending(null);
                setStage({ kind: "idle" });
                onAnnounce("The staged change was discarded. Nothing was sent.");
              }}
              type="button"
            >
              Discard this change
            </button>
          </div>
        </div>
      )}

      {busy ? (
        <p className={styles.hint}>Sending one revision of this goal&apos;s targets.</p>
      ) : null}

      {result === null ? null : (
        <p className={styles.notice} ref={resultRef} tabIndex={-1}>
          <span className={styles.rowTitle}>What this revision did. </span>
          {result}
        </p>
      )}

      <h3 className={styles.subheading}>Remove a target this version carries</h3>
      <p className={styles.hint}>
        The same targets as above, each with one removal control and the consequence of removing it.
        Nothing is removed until you send the revision.
      </p>
      {goal.targets.length === 0 ? (
        <p className={styles.hint}>
          This version carries no target, so there is nothing to remove. Add a reviewed skill above to
          give the goal one.
        </p>
      ) : (
        targetBasisGroups(goal.targets).map((group) => (
          <div className={styles.stateGroup} key={group.basis}>
            <h4 className={styles.stateTitle}>{BASIS_LABELS[group.basis]}</h4>
            <ul className={styles.list}>
              {group.targets.map((target) => (
                <li
                  className={styles.row}
                  id={`${prefix}-gap-editor-target-${fieldSegmentOf(target.skill_id)}`}
                  key={target.skill_id}
                >
                  <p className={styles.rowTitle}>{target.skill_id}</p>
                  <p className={styles.rowFact}>{removalConsequence(target)}</p>
                  <div className={styles.actions}>
                    <button
                      className={styles.secondaryButton}
                      disabled={busy || csrfToken === null}
                      onClick={() => {
                        chooseRemoval(target);
                      }}
                      type="button"
                    >
                      Remove this target
                    </button>
                    {pending !== null &&
                    pending.kind === "remove" &&
                    pending.target.skill_id === target.skill_id ? (
                      <span className={styles.badge}>Staged for removal, not sent yet</span>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          </div>
        ))
      )}
    </section>
  );
}
