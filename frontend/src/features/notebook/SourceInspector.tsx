import { useId } from "react";
import type { JSX } from "react";
import type { LessonCitation } from "../../api/sessions";
import type { CitedSource } from "./citationSource";
import { UNPUBLISHED_METADATA } from "./citationSource";
import { describeAccess, describeReuse, describeVisibility } from "./sourceVocabulary";
import type { InspectorState } from "./useSourceInspector";
import styles from "./NotebookPage.module.css";

/** Props of the source inspector. */
export type SourceInspectorProps = {
  /** The one state the inspector renders. */
  readonly state: InspectorState;
  /** The lookup that names the citation's source from the two published records. */
  readonly sourceOf: (snapshotId: string) => CitedSource;
  /** Returns the inspector to its idle state. */
  readonly onClose: () => void;
};

/** Sentence the inspector shows when a passage was requested for an unlisted snapshot. */
const NOT_FOUND_NOTE =
  "The passage read refused this span. NOT_FOUND is the documented answer for an unknown span, " +
  "another journey's span and another owner's span alike, so no other passage is shown in its place.";

/**
 * Renders the exact stored passage one citation quotes, and the source it belongs to.
 *
 * The excerpt is the stored row's own text and it appears here and nowhere else: the transcript and
 * the lesson body never carry passage text, so there is no second copy of it on the page. Alongside
 * the excerpt the inspector names the passage's locator, span, snapshot, source version, content
 * hash and row creation instant, the source's publisher, retrieval date, access state, reuse policy
 * and scope, and the citation's own validation and support states — every value copied from the
 * server's records.
 *
 * A refused read is an announced state that keeps the citation's own span identifier and validation
 * state on screen. It never substitutes a neighbouring passage and never invents text, and the
 * citation marked unavailable by the answer itself is reported without a read at all.
 * @param props The inspector state, the source lookup and the close action.
 * @returns The inspector region in whichever state it holds.
 */
export function SourceInspector({
  state,
  sourceOf,
  onClose,
}: SourceInspectorProps): JSX.Element {
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const heading = (
    <div className={styles.regionHeader}>
      <h2 className={styles.regionTitle} id={titleId}>
        Source inspector
      </h2>
      <p className={styles.regionLede}>
        One marker reads its own stored passage. The excerpt below is the only copy of a quoted
        passage on this page, and it is exactly the row the citation names.
      </p>
    </div>
  );

  return (
    <section className={styles.region} aria-labelledby={titleId}>
      {heading}
      {/* Idle: the inspector explains how a passage is opened and shows no excerpt. */}
      {state.kind === "idle" ? (
        <p className={styles.notice} aria-live="polite">
          No citation has been opened yet. Activate a numbered marker beside a lesson or an answer
          to read the stored passage it quotes.
        </p>
      ) : null}
      {/* Reading: the span the read is for is named before any text arrives. */}
      {state.kind === "reading" ? (
        <p className={styles.notice} role="status">
          Reading the stored passage for <span className={styles.mono}>{state.citation.span_id}</span>
          .
        </p>
      ) : null}
      {/* Resolved: the stored excerpt and its facts, from this span only. */}
      {state.kind === "resolved" ? (
        <ResolvedPassage
          source={sourceOf(state.passage.snapshot_id)}
          state={state}
          onClose={onClose}
        />
      ) : null}
      {/* Unavailable: the citation's own span and state, with no substitute text. */}
      {state.kind === "unavailable" ? (
        <UnavailablePassage
          citation={state.citation}
          failureCode={state.failure.code}
          failureMessage={state.failure.message}
          onClose={onClose}
        />
      ) : null}
    </section>
  );
}

/** Props of the resolved passage region. */
type ResolvedProps = {
 /** The resolved state, whose citation and passage supply the facts. */
 readonly state: Extract<InspectorState, { kind: "resolved" }>;
 /** The source description the lookup built. */
 readonly source: CitedSource;
 /** Returns the inspector to its idle state. */
 readonly onClose: () => void;
};

/**
 * Renders one stored excerpt with the passage and source facts the records published.
 * @param props The resolved state, the cited source and the close action.
 * @returns The excerpt and its fact list.
 */
function ResolvedPassage(props: ResolvedProps): JSX.Element {
  const citation = props.state.citation;
  const passage = props.state.passage;
  const access = props.source.accessState;
  const reuse = props.source.reusePolicy;
  const visibility = props.source.visibility;
  const selection = props.source.selection;
  // Each closed vocabulary is turned into prose once, so a token and its gloss cannot drift apart.
  const accessText =
    access === null
      ? `${UNPUBLISHED_METADATA} for the access state`
      : `${describeAccess(access).token}: ${describeAccess(access).gloss}`;
  const reuseText =
    reuse === null
      ? `${UNPUBLISHED_METADATA} for the reuse policy`
      : `${describeReuse(reuse).token}: ${describeReuse(reuse).gloss}`;
  const visibilityText =
    visibility === null
      ? `${UNPUBLISHED_METADATA} for the scope`
      : `${describeVisibility(visibility).token}: ${describeVisibility(visibility).gloss}`;
  return (
    <div className={styles.inspectorBody}>
      <blockquote className={styles.excerpt}>
        <p className={styles.excerptText}>{passage.text}</p>
      </blockquote>
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Passage locator</dt>
          <dd className={styles.factValue}>{passage.locator}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Span identifier</dt>
          <dd className={`${styles.factValue} ${styles.mono}`}>{passage.span_id}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Snapshot version</dt>
          <dd className={styles.factValue}>
            <span className={styles.mono}>{passage.snapshot_id}</span> at version{" "}
            {String(passage.source_version)}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Passage content hash</dt>
          <dd className={`${styles.factValue} ${styles.mono}`}>{passage.content_hash}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Passage stored at</dt>
          <dd className={styles.factValue}>{passage.created_at}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Source</dt>
          <dd className={styles.factValue}>{props.source.title}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Publisher</dt>
          <dd className={styles.factValue}>
            {props.source.publisher ?? `${UNPUBLISHED_METADATA} for the publisher`}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Source version</dt>
          <dd className={styles.factValue}>
            {props.source.sourceVersion === null
              ? `${UNPUBLISHED_METADATA} for the source version`
              : String(props.source.sourceVersion)}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Retrieval date</dt>
          <dd className={styles.factValue}>
            {props.source.fetchedAt ?? `${UNPUBLISHED_METADATA} for the retrieval date`}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Access state</dt>
          <dd className={styles.factValue}>{accessText}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Rights</dt>
          <dd className={styles.factValue}>{reuseText}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Scope</dt>
          <dd className={styles.factValue}>{visibilityText}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Notebook selection</dt>
          <dd className={styles.factValue}>
            {selection === null
              ? "the notebook read does not list this snapshot, so no stored selection is shown"
              : `the stored notebook records this source as ${selection}`}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Citation validation</dt>
          <dd className={styles.factValue}>
            <span className={styles.badge}>{citation.validation}</span>{" "}
            {citation.support === null || citation.support === undefined
              ? "no semantic support judgement was published for this citation"
              : `semantic support: ${citation.support}`}
          </dd>
        </div>
      </dl>
      <div className={styles.actions}>
        <button className={styles.button} onClick={props.onClose} type="button">
          Close the source inspector
        </button>
      </div>
    </div>
  );
}

/** Props of the unavailable passage region. */
type UnavailableProps = {
 /** The citation whose passage could not be read. */
 readonly citation: LessonCitation;
 /** Typed code the read reported, or null when the request never reached the server. */
 readonly failureCode: string | null;
 /** The server's safe message, or the sentence this page wrote. */
 readonly failureMessage: string;
 /** Returns the inspector to its idle state. */
 readonly onClose: () => void;
};

/**
 * Renders the refusal that kept a citation's passage off the page.
 * @param props The citation, the typed failure and the close action.
 * @returns An announced refusal naming the citation's own span.
 */
function UnavailablePassage(props: UnavailableProps): JSX.Element {
  return (
    <div className={styles.unavailable} role="alert">
      <p className={styles.statusLine}>
        The stored passage for this citation could not be read.{" "}
        {props.failureCode === null ? null : (
          <>
            The server answered <span className={styles.mono}>{props.failureCode}</span>.{" "}
          </>
        )}
        {props.failureMessage}
      </p>
      <p className={styles.statusLine}>
        Span identifier: <span className={styles.mono}>{props.citation.span_id}</span>
      </p>
      <p className={styles.statusLine}>
        Citation validation: <span className={styles.badge}>{props.citation.validation}</span>{" "}
        {props.citation.support === null || props.citation.support === undefined
          ? "no semantic support judgement was published for this citation"
          : `semantic support: ${props.citation.support}`}
      </p>
      {props.failureCode === "NOT_FOUND" ? (
        <p className={styles.statusLine}>{NOT_FOUND_NOTE}</p>
      ) : null}
      <button className={styles.button} onClick={props.onClose} type="button">
        Close the source inspector
      </button>
    </div>
  );
}
