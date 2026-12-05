import { Fragment, useId, useState } from "react";
import type { JSX } from "react";
import type { ApiErrorCode } from "../../api/client";
import { EmptyState } from "../../components/EmptyState";
import { LoadingState } from "../../components/LoadingState";

/**
 * Priority of one requirement, copied from the analysis result (I1.11 `RequirementPriority`).
 *
 * The panel displays this value and never reads a priority out of the wording. PRD US-02 requires
 * the extraction to separate must-have claims, nice-to-have claims and claims whose strength the
 * posting does not establish, so a renderer that promoted "required" in the sentence to a must-have
 * would replace the analysis's judgement with a guess and could show a requirement as harder than
 * the posting makes it.
 */
export type RequirementPriority = "essential" | "desirable" | "uncertain";

/**
 * Where one requirement's wording comes from, copied from the analysis result (`RequirementBasis`).
 *
 * `explicit` means the posting states it and the record quotes the passage; `inferred` means the
 * engine inferred a preparation topic the posting does not state (PRD US-05), which is why an
 * inferred requirement carries no passage at all.
 */
export type RequirementBasis = "explicit" | "inferred";

/**
 * One authorised source passage behind a requirement, as the I1.25 result document reports a span.
 *
 * `start` is an inclusive and `end` an exclusive zero-based code-point offset into the stored
 * posting text, the repository's one offset convention. `excerpt` is that text's own slice; it is
 * `null` when no authorised excerpt may be shown, and the panel then states that the excerpt is
 * unavailable instead of rendering an empty quotation.
 */
export type RequirementSourceSpan = {
  /** Snapshot the passage belongs to, shown with the quote as its provenance. */
  readonly snapshotId: string;
  /** Inclusive start offset of the passage. */
  readonly start: number;
  /** Exclusive end offset of the passage. */
  readonly end: number;
  /** The exact authorised text, or `null` when no excerpt can be shown. */
  readonly excerpt: string | null;
};

/**
 * One reviewable requirement, as the analysis returned it (`JobRequirementDocument`).
 *
 * The members mirror that document so I1.33 can map a generated requirement onto this type field by
 * field: `logical_key` becomes `requirementKey`, `basis_note` becomes `basisNote`, and every span
 * keeps its snapshot identifier, its offsets and its excerpt. Nothing is recalculated, and a
 * requirement that arrives without a passage is displayed as one without a quotation rather than
 * being given a citation by the client.
 */
export type ReviewableRequirement = {
  /** Stable logical key of the finding, used as the list identity and nothing else. */
  readonly requirementKey: string;
  /** The requirement's wording: the posting's words, or the reviewer's for an inferred topic. */
  readonly text: string;
  /** Reported priority; displayed as given. */
  readonly priority: RequirementPriority;
  /** Reported basis; displayed as given, with an inference label when it is not a quotation. */
  readonly basis: RequirementBasis;
  /** The labelled inference basis, when the analysis recorded one. */
  readonly basisNote: string | null;
  /** What the posting leaves unestablished, when the analysis stated anything. */
  readonly uncertainty: string | null;
  /** Every passage supporting the requirement, in the analysis's order; empty when inferred. */
  readonly spans: readonly RequirementSourceSpan[];
};

/**
 * One state of the requirements read this panel renders.
 *
 * The union is the panel's whole input. A failure member carries its own `onRetry`, so the panel
 * cannot show an error with no way to ask again; the `ready` member states the analysis status, so
 * a partial run can never be presented as a complete extraction. There is deliberately no `empty`
 * member: an empty result is a `ready` state with no requirement, so the panel cannot claim that
 * nothing was extracted while displaying a list.
 */
export type RequirementsPanelState =
  | {
      /** The caller's read is still pending. */
      readonly kind: "loading";
      /** What is loading, in sentence case; the panel announces it as a status. */
      readonly label: string;
    }
  | {
      /** The caller's read failed with a typed error. */
      readonly kind: "failed";
      /** Explanation the caller wrote from its own error, never text taken from a response body. */
      readonly message: string;
      /** Closed error code the failure reported, or `null` when the caller had none. */
      readonly code: ApiErrorCode | null;
      /** Asks the caller to read again; the only way out of this state. */
      readonly onRetry: () => void;
    }
  | {
      /** The caller's read finished and returned this list. */
      readonly kind: "ready";
      /**
       * Status of the analysis that produced the list. `partial` means the run delivered a result
       * with gaps (Engine Spec §4.1), so the list may not cover the posting.
       */
      readonly analysisStatus: "complete" | "partial";
      /** Requirements in the analysis's own order, with all of their supporting passages. */
      readonly requirements: readonly ReviewableRequirement[];
    };

/** Props of the requirements panel. */
export type RequirementsPanelProps = {
  /** The one state to render; the panel reads nothing else, fetches nothing and stores nothing. */
  readonly state: RequirementsPanelState;
};

/** The finished-read member of the panel state union. */
type ReadyState = Extract<RequirementsPanelState, { readonly kind: "ready" }>;

/** The failed-read member of the panel state union. */
type FailedState = Extract<RequirementsPanelState, { readonly kind: "failed" }>;

/** Priority wording a reader sees. Every member is a label, never a re-derived classification. */
const PRIORITY_LABELS: Readonly<Record<RequirementPriority, string>> = {
  essential: "Must-have",
  desirable: "Nice-to-have",
  uncertain: "Unclear priority",
};

/** Basis wording a reader sees; an inferred requirement is always labelled as one. */
const BASIS_LABELS: Readonly<Record<RequirementBasis, string>> = {
  explicit: "Quoted from the posting",
  inferred: "Inferred, not a direct quote",
};

/**
 * The disclosure state every source passage in one panel instance shares.
 *
 * One object keeps the identifier prefix, the open controls and the toggle together, so a passage
 * control never needs the whole panel state to render.
 */
type Disclosure = {
  /** Prefix of every `id` this panel renders, unique to this panel instance. */
  readonly idPrefix: string;
  /** Passages that are currently open, keyed as `requirementKey#spanIndex`. */
  readonly openControls: readonly string[];
  /** Opens or closes one passage by its state key. */
  readonly onToggle: (stateKey: string) => void;
};

/** Props of the panel body for the current state. */
type PanelContentProps = {
  /** State to render; exactly one member of the union. */
  readonly state: RequirementsPanelState;
  /** Disclosure state of the passage controls, used by the ready state only. */
  readonly disclosure: Disclosure;
};

/** Props of the requirement list. */
type RequirementListProps = {
  /** Requirements to render, in the analysis's order. */
  readonly requirements: readonly ReviewableRequirement[];
  /** Disclosure state every passage control shares. */
  readonly disclosure: Disclosure;
};

/** Props of one requirement. */
type RequirementItemProps = {
  /** The requirement to render. */
  readonly requirement: ReviewableRequirement;
  /** One-based position of the requirement in the panel, used to name its passage controls. */
  readonly ordinal: number;
  /** Disclosure state every passage control shares. */
  readonly disclosure: Disclosure;
};

/** Props of one requirement's evidence. */
type RequirementEvidenceProps = {
  /** The requirement whose passages are rendered. */
  readonly requirement: ReviewableRequirement;
  /** One-based position of the requirement in the panel. */
  readonly ordinal: number;
  /** Disclosure state every passage control shares. */
  readonly disclosure: Disclosure;
};

/** Props of one source passage. */
type SourcePassageProps = {
  /** The passage to render. */
  readonly span: RequirementSourceSpan;
  /** Stable key of the requirement it supports; identifies the passage's disclosure state. */
  readonly requirementKey: string;
  /** Wording of the requirement it supports, used to identify the control. */
  readonly requirementText: string;
  /** One-based position of the requirement in the panel. */
  readonly ordinal: number;
  /** Zero-based position of the passage within the requirement's spans. */
  readonly spanIndex: number;
  /** How many passages the requirement has, so the control can say "1 of 2". */
  readonly spanCount: number;
  /** Disclosure state every passage control shares. */
  readonly disclosure: Disclosure;
};

/**
 * Reports whether a passage carries text that may be displayed.
 *
 * A blank excerpt is treated as unavailable rather than as a very short quote: an empty quotation
 * would look like a posting that said nothing, when the honest statement is that no authorised text
 * is available to show.
 * @param span Passage the analysis returned.
 * @returns True when the passage has authorised text to display.
 */
function hasExcerpt(
  span: RequirementSourceSpan,
): span is RequirementSourceSpan & { readonly excerpt: string } {
  return span.excerpt !== null && span.excerpt.trim() !== "";
}

/**
 * Renders one passage's characters, keeping its line breaks without a stylesheet.
 *
 * The text stays a text node; the only markup added is a `<br>` where the passage itself breaks a
 * line. Splitting immutable text by index is safe, because the lines never reorder.
 * @param props Passage text exactly as the analysis returned it.
 * @returns The passage as escaped text with its line structure.
 */
function ExcerptLines({ text }: { readonly text: string }): JSX.Element {
  return (
    <>
      {text.split("\n").map((line, index) => (
        <Fragment key={index}>
          {index === 0 ? null : <br />}
          {line}
        </Fragment>
      ))}
    </>
  );
}

/**
 * Renders the requirement text as the panel heading.
 *
 * The wording is the requirement's own label, so it is the heading a reader navigates by; React
 * escapes it as text, and no Markdown renderer sees it.
 * @param props Requirement whose wording is shown.
 * @returns The requirement's heading.
 */
function RequirementHeading({
  requirement,
}: {
  readonly requirement: ReviewableRequirement;
}): JSX.Element {
  return <h3>{requirement.text}</h3>;
}

/**
 * Renders the reported priority, basis and uncertainty of one requirement.
 *
 * Every value comes from the analysis and is shown unchanged. An absent uncertainty is omitted
 * rather than replaced with a guess, because "the posting establishes this" is not something the
 * panel can decide.
 * @param props Requirement whose facts are shown.
 * @returns The definition list of reported facts.
 */
function RequirementFacts({
  requirement,
}: {
  readonly requirement: ReviewableRequirement;
}): JSX.Element {
  return (
    <dl>
      <dt>Priority</dt>
      <dd>{PRIORITY_LABELS[requirement.priority]}</dd>
      <dt>Basis</dt>
      <dd>{BASIS_LABELS[requirement.basis]}</dd>
      {requirement.uncertainty === null ? null : (
        <>
          <dt>Uncertainty</dt>
          <dd>{requirement.uncertainty}</dd>
        </>
      )}
    </dl>
  );
}

/**
 * Explains a requirement that has no source passage.
 *
 * An inferred requirement has none by contract, so its state is normal and the panel says why. An
 * explicit requirement with no passage is a gap in the returned record: the panel reports that no
 * authorised passage came with it instead of inventing a quotation for it.
 * @param props Basis the requirement reported.
 * @returns The matching explanation.
 */
function AbsentEvidence({ basis }: { readonly basis: RequirementBasis }): JSX.Element {
  if (basis === "inferred") {
    return (
      <p>Inferred topic: the posting does not state this, so there is no passage to quote.</p>
    );
  }
  return (
    <p>
      This requirement is marked as quoted from the posting, but no authorised source passage
      came with it, so no quote is shown.
    </p>
  );
}

/**
 * Renders one source passage with its disclosure control and exact excerpt.
 *
 * The control is an ordinary button, so it is reachable with Tab, takes focus and is activated by
 * Enter or Space; `aria-expanded` states whether the excerpt is showing and `aria-controls` names
 * the region it reveals. The region exists whether or not it is open — `hidden` removes it from
 * presentation and from assistive technology — so `aria-controls` always answers. The excerpt is
 * escaped text: no Markdown pipeline and no raw HTML run here.
 * @param props Passage, its position, the requirement it supports and the disclosure state.
 * @returns The passage's control and its excerpt region, or its unavailable state.
 */
function SourcePassage(props: SourcePassageProps): JSX.Element {
  const { span, requirementKey, spanIndex, ordinal, spanCount, disclosure } = props;
  const position = spanIndex + 1;

  // A withheld excerpt has no control: a button that expands nothing would look like evidence.
  if (!hasExcerpt(span)) {
    return (
      <li>
        <p>
          Source passage {position} of {spanCount}: no authorised excerpt is available, so no quote
          is shown.
        </p>
      </li>
    );
  }

  // The control identifier is built from this panel's generated prefix and the positions, never
  // from a requirement key, so no key can break the `aria-controls` token it would appear in. The
  // disclosure state is keyed by the requirement's own key instead, so a re-read that reorders the
  // list keeps each passage open under the requirement it belongs to.
  const controlId =
    `${disclosure.idPrefix}-requirement-${String(ordinal)}-passage-${String(spanIndex)}`;
  const excerptId = `${controlId}-excerpt`;
  const stateKey = `${requirementKey}#${String(spanIndex)}`;
  const open = disclosure.openControls.includes(stateKey);

  return (
    <li>
      <p>
        <button
          aria-controls={excerptId}
          aria-expanded={open}
          aria-label={`${open ? "Hide" : "Show"} source passage ${position} of ${spanCount} for requirement ${ordinal}: ${props.requirementText}`}
          onClick={() => disclosure.onToggle(stateKey)}
          type="button"
        >
          Source passage {position} of {spanCount}
        </button>
      </p>
      <div hidden={!open} id={excerptId}>
        <p>
          Exact excerpt from snapshot <code>{span.snapshotId}</code>, offsets {span.start} to{" "}
          {span.end}, end excluded:
        </p>
        <p>
          <ExcerptLines text={span.excerpt} />
        </p>
      </div>
    </li>
  );
}

/**
 * Renders one requirement's evidence: every passage it has, or why it has none.
 * @param props Requirement, its position and the disclosure state.
 * @returns The passage list or the absent-evidence explanation.
 */
function RequirementEvidence({
  requirement,
  ordinal,
  disclosure,
}: RequirementEvidenceProps): JSX.Element {
  if (requirement.spans.length === 0) {
    return <AbsentEvidence basis={requirement.basis} />;
  }
  return (
    <ul>
      {requirement.spans.map((span, spanIndex) => (
        <SourcePassage
          key={`${String(spanIndex)}:${span.snapshotId}:${String(span.start)}`}
          span={span}
          requirementKey={requirement.requirementKey}
          requirementText={requirement.text}
          ordinal={ordinal}
          spanIndex={spanIndex}
          spanCount={requirement.spans.length}
          disclosure={disclosure}
        />
      ))}
    </ul>
  );
}

/**
 * Renders one requirement with its reported facts and all of its evidence.
 * @param props Requirement, its position and the disclosure state.
 * @returns The requirement as a list item.
 */
function RequirementItem({
  requirement,
  ordinal,
  disclosure,
}: RequirementItemProps): JSX.Element {
  return (
    <li>
      <RequirementHeading requirement={requirement} />
      <RequirementFacts requirement={requirement} />
      {requirement.basisNote === null ? null : <p>Inference basis: {requirement.basisNote}</p>}
      <RequirementEvidence requirement={requirement} ordinal={ordinal} disclosure={disclosure} />
    </li>
  );
}

/**
 * Renders every requirement the analysis returned.
 * @param props Requirements and the disclosure state.
 * @returns The ordered requirement list.
 */
function RequirementList({ requirements, disclosure }: RequirementListProps): JSX.Element {
  return (
    <ul>
      {requirements.map((requirement, index) => (
        <RequirementItem
          key={requirement.requirementKey}
          requirement={requirement}
          ordinal={index + 1}
          disclosure={disclosure}
        />
      ))}
    </ul>
  );
}

/**
 * Announces that the analysis delivered a result with gaps.
 *
 * The notice is a polite live region so the state is announced when it appears, and it claims only
 * what a partial result supports: the list below is what the run returned, not what the posting
 * contains.
 * @returns The partial-analysis notice.
 */
function PartialNotice(): JSX.Element {
  return (
    <p role="status">
      This analysis is partial. Only the requirements it returned are shown, and nothing is
      supplied for the parts it did not reach.
    </p>
  );
}

/**
 * Explains a finished read that returned no requirement.
 *
 * The two explanations are deliberately different. A completed analysis may say that extraction
 * found nothing; a partial one may only say that it returned nothing so far, because claiming the
 * posting has no requirements would state a result the run never reached.
 * @param props Whether the analysis that returned nothing was partial.
 * @returns The matching empty state.
 */
function EmptyExplanation({ partial }: { readonly partial: boolean }): JSX.Element {
  if (partial) {
    return (
      <EmptyState title="No requirements could be shown">
        <p>
          The partial analysis returned no requirement, which does not mean the posting has none.
          Nothing is supplied here to fill the gap.
        </p>
      </EmptyState>
    );
  }
  return (
    <EmptyState title="No requirements were extracted">
      <p>
        The analysis returned no requirement for this posting. This panel shows only what the
        analysis returned and adds nothing of its own.
      </p>
    </EmptyState>
  );
}

/**
 * Renders the finished-read states of the panel.
 *
 * An empty list is rendered as its own explanation rather than as an empty `<ul>`; a partial run is
 * announced before the list so the reader knows the list may be incomplete before reading it.
 * @param props Finished state and the disclosure state every passage control shares.
 * @returns The partial notice, the list or the matching empty state.
 */
function ReadyContent({
  state,
  disclosure,
}: {
  readonly state: ReadyState;
  readonly disclosure: Disclosure;
}): JSX.Element {
  const partial = state.analysisStatus === "partial";
  const empty = state.requirements.length === 0;

  return (
    <>
      {partial ? <PartialNotice /> : null}
      {empty ? <EmptyExplanation partial={partial} /> : null}
      {empty ? null : (
        <RequirementList requirements={state.requirements} disclosure={disclosure} />
      )}
    </>
  );
}

/**
 * Renders a failed read with its typed code and the retry control.
 *
 * The region is an alert, so the failure is announced when it replaces the pending state. Only the
 * caller's own message is rendered: a response body is untrusted text, so it never reaches this
 * panel as markup or even as a quote.
 * @param props Failed state, which carries the retry action.
 * @returns The failure region.
 */
function FailurePanel({ state }: { readonly state: FailedState }): JSX.Element {
  return (
    <div role="alert">
      <p>{state.message}</p>
      {state.code === null ? null : (
        <p>
          Reported error code: <code>{state.code}</code>
        </p>
      )}
      <button onClick={state.onRetry} type="button">
        Try again
      </button>
    </div>
  );
}

/**
 * Renders the panel body for exactly one derived state.
 * @param props State to render and the disclosure state of the passage controls.
 * @returns The panel content for that state.
 */
function panelContent({ state, disclosure }: PanelContentProps): JSX.Element {
  switch (state.kind) {
    case "loading":
      return <LoadingState label={state.label} />;
    case "failed":
      return <FailurePanel state={state} />;
    case "ready":
      return <ReadyContent state={state} disclosure={disclosure} />;
  }
}

/**
 * Requirements review panel: what the analysis extracted, with its evidence.
 *
 * The panel renders one typed view model and nothing else. It fetches no data, reads no storage and
 * recalculates no rule: the priority, the basis, the uncertainty and every passage are the values
 * the I1.25 analysis returned, so a requirement is never shown as more certain, more required or
 * better supported than the record says. Requirement text and excerpts are escaped text; there is
 * no `dangerouslySetInnerHTML` and no Markdown pipeline in this file, so a posting that contains a
 * script tag shows the characters instead of running them.
 *
 * Loading, failure, empty and partial are visible states rather than a blank panel, and a source
 * passage is available through a labelled disclosure control instead of being printed always. A
 * passage with no authorised excerpt is stated as unavailable, never rendered as an empty quote.
 * @param props The state the caller's read produced.
 * @returns The panel region.
 */
export function RequirementsPanel({ state }: RequirementsPanelProps): JSX.Element {
  const titleId = useId();
  // The identifier prefix comes from React rather than from a requirement key, so every `id` and
  // `aria-controls` token stays a single token even when a key contains a space or a quote; the
  // requirement's position and the passage index complete each identifier.
  const idPrefix = useId();
  const [openControls, setOpenControls] = useState<readonly string[]>([]);

  /**
   * Opens or closes one source passage, leaving every other passage as it is.
   * @param stateKey State key of the passage that was activated.
   * @returns Nothing; the new disclosure state is rendered on the next pass.
   */
  const toggle = (stateKey: string): void => {
    setOpenControls((open) =>
      open.includes(stateKey)
        ? open.filter((openKey) => openKey !== stateKey)
        : [...open, stateKey],
    );
  };

  return (
    <section aria-labelledby={titleId}>
      <h2 id={titleId}>Requirements</h2>
      <p>
        Priority and basis are shown as the analysis reported them; this panel does not re-read the
        posting to change either. A source control opens the authorised excerpt with the snapshot it
        came from and the offsets it occupies in the stored text, which are zero-based code-point
        indices with the start included and the end excluded.
      </p>
      {panelContent({ state, disclosure: { idPrefix, openControls, onToggle: toggle } })}
    </section>
  );
}
