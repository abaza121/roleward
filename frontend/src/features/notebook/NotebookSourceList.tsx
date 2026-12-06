import { useId } from "react";
import type { JSX } from "react";
import type { NotebookSource, PackPreparation } from "../../api/notebook";
import type { SelectionChoice, SelectionSummary } from "./notebookSelection";
import { describeAccess, describeAuthority, describeDecision, describeVisibility, provenanceOf } from "./sourceVocabulary";
import styles from "./SourcesPanel.module.css";

/** Props of the notebook's own source list. */
export type NotebookSourceListProps = {
  /** Every source the notebook read returned, in its selected-then-excluded order. */
  readonly sources: readonly NotebookSource[];
  /** The selection this draft would commit, which supplies each source's effective choice. */
  readonly summary: SelectionSummary;
  /** The preparation whose assessed sources supply an authority and a research origin, if any. */
  readonly preparation: PackPreparation | null;
  /** True while a request is in flight, which disables every control in the list. */
  readonly disabled: boolean;
  /** Records the learner's choice for one listed snapshot. */
  readonly onPick: (snapshotId: string, choice: SelectionChoice) => void;
};

/**
 * Renders every source the notebook lists, its published state, and the control that changes it.
 *
 * Each source is one labelled group: its title is the group's legend, so a screen reader announces
 * which source the two radios belong to, and both radios are native controls reachable with Tab and
 * operable with the arrow keys. The stored state (`selected`, `excluded` and `available`) is shown
 * as text and as a badge, never by colour alone, and it is kept separate from the radio's checked
 * state: one is what the record holds and the other is what the learner has just chosen.
 * @param props The listed sources, the draft summary, the preparation and the two callbacks.
 * @returns The list, or a sentence stating that the notebook lists no source.
 */
export function NotebookSourceList({
  sources,
  summary,
  preparation,
  disabled,
  onPick,
}: NotebookSourceListProps): JSX.Element {
  const prefix = useId();

  // An empty notebook is a state, not a missing list: it says the selection holds nothing.
  if (sources.length === 0) {
    return (
      <p className={styles.notice}>
        The notebook lists no source yet, so nothing is selected and nothing is excluded.
      </p>
    );
  }

  const chosen = new Map(summary.entries.map((entry) => [entry.snapshotId, entry.choice]));
  const searchMode = preparation?.search_mode ?? null;

  return (
    <ul className={styles.sourceList}>
      {sources.map((source) => {
        const snapshot = source.snapshot;
        // The same snapshot identifier appears in the pack when a preparation assessed this source;
        // only then are an authority, a decision and a research card published for it.
        const assessed =
          preparation?.sources.find((entry) => entry.snapshot.id === snapshot.id) ?? null;
        const provenance = provenanceOf(snapshot, assessed?.card ?? null, searchMode);
        const choice = chosen.get(snapshot.id) ?? null;
        const groupName = `${prefix}-${snapshot.id}`;
        const access = describeAccess(snapshot.access_state);
        const visibility = describeVisibility(snapshot.visibility);
        return (
          <li className={styles.source} key={snapshot.id}>
            <fieldset className={styles.fieldset} disabled={disabled}>
              <legend className={styles.legend}>{snapshot.title}</legend>
              <dl className={styles.facts}>
                <div className={styles.fact}>
                  <dt className={styles.factTerm}>Publisher</dt>
                  <dd className={styles.factValue}>
                    {snapshot.publisher === null ? "no publisher was published" : snapshot.publisher}
                  </dd>
                </div>
                <div className={styles.fact}>
                  <dt className={styles.factTerm}>Snapshot kind</dt>
                  <dd className={`${styles.factValue} ${styles.mono}`}>{snapshot.kind}</dd>
                </div>
                <div className={styles.fact}>
                  <dt className={styles.factTerm}>Scope</dt>
                  <dd className={styles.factValue}>
                    <span className={styles.badge} data-state={snapshot.visibility}>
                      {visibility.token}
                    </span>{" "}
                    {visibility.gloss}
                  </dd>
                </div>
                <div className={styles.fact}>
                  <dt className={styles.factTerm}>Retrieved</dt>
                  <dd className={`${styles.factValue} ${styles.mono}`}>{snapshot.fetched_at}</dd>
                </div>
                <div className={styles.fact}>
                  <dt className={styles.factTerm}>Content</dt>
                  <dd className={styles.factValue}>
                    <span className={styles.badge} data-state={snapshot.access_state}>
                      {source.available ? "available" : "unavailable"}
                    </span>{" "}
                    {source.available
                      ? "at least one passage of this source is still readable"
                      : "no passage of this source is still readable"}
                  </dd>
                </div>
                <div className={styles.fact}>
                  <dt className={styles.factTerm}>Stored selection</dt>
                  <dd className={styles.factValue}>
                    <span
                      className={styles.badge}
                      data-state={source.selected ? "selected" : "excluded"}
                    >
                      {source.selected ? "selected" : "excluded"}
                    </span>{" "}
                    {source.selected
                      ? "the notebook selected this source for teaching"
                      : "the notebook excluded this source, and it stays excluded until it is named selected again"}
                  </dd>
                </div>
              </dl>
              <p className={styles.statusLine}>{provenance.sentence}</p>
              {assessed === null ? (
                <p className={styles.statusLine}>
                  Neither an authority nor a research origin is published for this source here: the
                  notebook read carries no evaluation, and the pack this view returned did not
                  assess it.
                </p>
              ) : (
                <>
                  <p className={styles.statusLine}>
                    Card{" "}
                    <span className={styles.badge} data-state={assessed.card}>
                      {assessed.card}
                    </span>{" "}
                    — authority{" "}
                    <span className={styles.badge} data-state={assessed.evaluation.authority}>
                      {describeAuthority(assessed.evaluation.authority).token}
                    </span>
                    , which ranks {describeAuthority(assessed.evaluation.authority).gloss}.
                  </p>
                  <p className={styles.statusLine}>
                    The review decision is{" "}
                    <span className={styles.badge} data-state={assessed.evaluation.decision}>
                      {describeDecision(assessed.evaluation.decision).token}
                    </span>{" "}
                    — {describeDecision(assessed.evaluation.decision).gloss}.
                  </p>
                  <p className={styles.statusLine}>{assessed.evaluation.relevance}</p>
                  <ul className={styles.list}>
                    {assessed.evaluation.reasons.map((reason) => (
                      <li key={reason}>{reason}</li>
                    ))}
                  </ul>
                </>
              )}
              {access.token === "available" ? null : (
                <p className={styles.statusLine}>
                  The snapshot reports access {access.token}: {access.gloss}.
                </p>
              )}
              {/* The two radios are the whole choice a listed snapshot has; the record stores one. */}
              <div className={styles.control}>
                <input
                  checked={choice === "selected"}
                  disabled={disabled}
                  id={`${groupName}-selected`}
                  name={groupName}
                  onChange={() => onPick(snapshot.id, "selected")}
                  type="radio"
                />
                <label htmlFor={`${groupName}-selected`}>Included in the selection</label>
              </div>
              <div className={styles.control}>
                <input
                  checked={choice === "excluded"}
                  disabled={disabled}
                  id={`${groupName}-excluded`}
                  name={groupName}
                  onChange={() => onPick(snapshot.id, "excluded")}
                  type="radio"
                />
                <label htmlFor={`${groupName}-excluded`}>Excluded from the selection</label>
              </div>
              {choice === null ? (
                <p className={styles.statusLine}>
                  The stored notebook records this source in neither list, so it is in no revision
                  until this control is answered.
                </p>
              ) : null}
            </fieldset>
          </li>
        );
      })}
    </ul>
  );
}
