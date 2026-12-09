import { Fragment, useId, useState } from "react";
import type { JSX } from "react";
import type { ApiErrorCode } from "../../api/client";
import { EmptyState } from "../../components/EmptyState";
import { LoadingState } from "../../components/LoadingState";

/**
 * What one candidate mapping actually rests on, copied from the gap result (`GapBasis`).
 *
 * The four members are the plan §5 candidate-evidence bases, and each is a label a reader can read
 * in words. The panel displays this value and never derives it: a mapping whose rationale mentions
 * a CV is displayed as documented only when the analysis said so, and a mapping with no claim stays
 * unknown rather than being labelled as a gap by the client (IDD §5.1, T04).
 */
export type GapBasis = "documented" | "inferred_transfer" | "self_reported" | "unknown";

/**
 * How far the recorded experience covers one requirement, copied from the gap result
 * (`GapClassification`).
 *
 * All six IDD §5.2 classes are carried: the supported and partially supported match, an unvalidated
 * transfer, a confirmed gap, an unknown case and a suspected one. `suspected` asserts nothing about
 * coverage and asks for a check, so it is displayed as a verification request rather than as a
 * finding. The panel does not translate a class into a proficiency, a readiness state or a
 * probability: no member is one, and `transferable_needs_validation` is displayed as an unvalidated
 * hypothesis.
 */
export type GapClassification =
  | "supported"
  | "transferable_needs_validation"
  | "partially_supported"
  | "confirmed_learning_gap"
  | "unknown"
  | "suspected";

/** Priority the requirement carries, copied from the job analysis result. */
export type RequirementPriority = "essential" | "desirable" | "uncertain";

/** What the finding recommends next: a diagnostic step or a learning objective (IDD §7.1). */
export type RecommendationKind = "diagnostic" | "objective";

/**
 * One authorised source passage behind a mapping, as the gap result reports a span.
 *
 * `start` is an inclusive and `end` an exclusive zero-based code-point offset into the stored text,
 * the repository's one offset convention. `excerpt` is that text's own slice; a blank one is shown
 * as unavailable rather than as an empty quotation.
 */
export type CandidateSourceSpan = {
  /** Snapshot the passage belongs to, shown with the quote as its provenance. */
  readonly snapshotId: string;
  /** Inclusive start offset of the passage. */
  readonly start: number;
  /** Exclusive end offset of the passage. */
  readonly end: number;
  /** The exact authorised text of `stored_text[start:end]`. */
  readonly excerpt: string;
};

/**
 * One competency claim a mapping rests on, with the skill it is about and the version it pins.
 *
 * A claim is not an assessment (IDD §3.3). Displaying the claim and its version is what makes a
 * documented or self-reported basis checkable without presenting it as verified competence.
 */
export type MappedClaimRef = {
  /** `claim:<uuid7>` identifier the analysis pinned. */
  readonly claimId: string;
  /** Record version of that claim, pinned by the analysis rather than looked up as "latest". */
  readonly version: number;
  /** Canonical skill the claim is about: the analysed skill, or the related ability of a transfer. */
  readonly skillId: string;
};

/** One candidate source snapshot a mapping rests on, pinned to the version it was analysed at. */
export type MappedSourceRef = {
  /** `source:<uuid7>` identifier of the captured snapshot. */
  readonly sourceId: string;
  /** Source version the snapshot carries; never a "latest" lookup (LKRES §3). */
  readonly version: number;
};

/**
 * The exact IDD §3.3 edge that produced a mapping.
 *
 * A relation has no identifier of its own, so the three parts are displayed together: a
 * `MAPS_TO_SKILL` row runs requirement to skill, and a `TRANSFERABLE_TO` row runs from the related
 * ability to the analysed skill.
 */
export type GapMappingEdge = {
  /** Closed relation type that produced the finding. */
  readonly relationType: string;
  /** Identifier of the edge's from-end. */
  readonly fromId: string;
  /** Identifier of the edge's to-end, which is the analysed skill. */
  readonly toId: string;
};

/** The next useful step for one mapping, as the gap result recommends it. */
export type GapRecommendation = {
  /** Whether the recommendation asks a diagnostic question or names a learning objective. */
  readonly kind: RecommendationKind;
  /** The recommendation itself, in the analysis's own words. */
  readonly text: string;
};

/**
 * One analysed requirement-to-skill mapping, as the gap result returned it (`GapFindingDocument`).
 *
 * The members mirror that document so I1.33 can map a generated finding onto this type field by
 * field: `requirement.id` becomes `requirementKey`, `claim_refs` becomes `claimRefs`, and every
 * span keeps its snapshot identifier, its offsets and its excerpt. Nothing is recalculated. The
 * document carries no requirement wording, so `requirementText` is `null` when the caller has not
 * combined the requirements result with the gap result yet; the panel then identifies the mapping
 * by the analysed skill instead of inventing a sentence for it.
 */
export type CandidateMapping = {
  /** `requirement:<uuid7>` identity of the requirement this mapping is about. */
  readonly requirementKey: string;
  /** Requirement record version the analysis pinned. */
  readonly requirementVersion: number;
  /** The requirement's wording when the caller supplied it from the requirements result, else null. */
  readonly requirementText: string | null;
  /** Canonical skill the requirement maps to, and the target of the mapping edge. */
  readonly skillId: string;
  /** Priority the requirement carries; displayed as given. */
  readonly priority: RequirementPriority;
  /** Expected depth the requirement states, or null when it states none. */
  readonly depth: string | null;
  /** How far the recorded experience covers the requirement. */
  readonly classification: GapClassification;
  /** What that classification rests on; independent of the classification and never derived. */
  readonly basis: GapBasis;
  /** Why this classification and basis hold, in the analysis's own words. */
  readonly rationale: string;
  /** What the analysis still cannot establish, in its own words. */
  readonly uncertainty: string;
  /** Conditions at which a transfer hypothesis holds; present only on the transfer basis. */
  readonly transferScope: string | null;
  /** The exact edge that produced the finding. */
  readonly mapping: GapMappingEdge;
  /** Claims the finding rests on, each once, with its pinned version. */
  readonly claimRefs: readonly MappedClaimRef[];
  /** Source snapshots the finding pins, each once. Empty for every basis but documented. */
  readonly sourceRefs: readonly MappedSourceRef[];
  /** Accepted evidence used only as additional documentation, each once. */
  readonly evidenceRefs: readonly string[];
  /** Verified passages behind the finding; empty for an unknown basis. */
  readonly spans: readonly CandidateSourceSpan[];
  /** The diagnostic or learning objective the analysis recommends next. */
  readonly recommendation: GapRecommendation;
};

/**
 * One entry of a reviewed resolver decision's shortlist, as the review result reports it.
 *
 * The panel needs only what lets a learner recognise the candidates the decision could not choose
 * between, so it shows the entry's identifier and published label; a candidate with no label is not
 * rendered with invented text.
 */
export type ResolutionCandidate = {
  /** Stable identifier of the entry that claims the mention. */
  readonly canonicalId: string;
  /** The entry's published label. */
  readonly label: string;
};

/**
 * Why one requirement has no mapping decision yet, and what the reviewed decision left open.
 *
 * The gap policy analyses a requirement only when the reviewed resolver decision reuses one
 * existing entry, so a mention whose decision is not a reuse produces no finding at all. Hiding
 * such a requirement would present an incomplete analysis as a complete one, so it stays visible
 * here as unresolved, with the decided outcome, the reason and the shortlist the decision came with
 * when the caller supplied them.
 */
export type UnresolvedMapping = {
  /** `requirement:<uuid7>` identity of the requirement that has no mapping. */
  readonly requirementKey: string;
  /** Requirement record version the reviewed decision was made at. */
  readonly requirementVersion: number;
  /** The requirement's wording when the caller supplied it, else null. */
  readonly requirementText: string | null;
  /** The mention whose reviewed decision was not a single reuse, for example `DI`. */
  readonly mention: string;
  /** The closed resolver outcome the reviewed decision recorded. */
  readonly outcome: "new" | "ambiguous" | "split";
  /** Reason recorded with the decision, or null when the decision came with none. */
  readonly rationale: string | null;
  /** Every candidate the mention matched, in the decision's own order; empty when none was kept. */
  readonly shortlist: readonly ResolutionCandidate[];
};

/**
 * One row of the candidate mapping view: an analysed mapping, or a requirement still unresolved.
 *
 * The union is what keeps the two apart. An unresolved requirement has no classification and no
 * basis, so it cannot be rendered as a classification the analysis never made.
 */
export type CandidateMappingEntry =
  | {
      /** The analysis returned a finding for this requirement and skill. */
      readonly kind: "mapped";
      /** The finding, as the gap result reported it. */
      readonly mapping: CandidateMapping;
    }
  | {
      /** The reviewed decision did not produce a mapping, so the requirement stays open. */
      readonly kind: "unresolved";
      /** What the decision recorded about the requirement that has no mapping. */
      readonly unresolved: UnresolvedMapping;
    };

/**
 * One state of the gap result this panel renders.
 *
 * A failure member carries its own `onRetry`, so the panel cannot show an error with no way to ask
 * again. The `ready` member states the analysis status, so a partial run can never be presented as
 * a complete mapping of the candidate. There is deliberately no `empty` member: an empty result is
 * a `ready` state with no entry.
 */
export type GapMappingsState =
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
      /** Closed error code the failure reported, or null when the caller had none. */
      readonly code: ApiErrorCode | null;
      /** Asks the caller to read again; the only way out of this state. */
      readonly onRetry: () => void;
    }
  | {
      /** The caller's read finished and returned these entries. */
      readonly kind: "ready";
      /**
       * Status of the analysis that produced the entries. `partial` means the run delivered a
       * result with gaps (Engine Spec §4.1), so the entries may not cover the whole posting.
       */
      readonly analysisStatus: "complete" | "partial";
      /** Entries in the analysis's own order. */
      readonly entries: readonly CandidateMappingEntry[];
    };

/** Props of the candidate mapping view. */
export type GapMappingsProps = {
  /** The one state to render; the panel reads nothing else, fetches nothing and stores nothing. */
  readonly state: GapMappingsState;
};

/** The finished-read member of the panel state union. */
type ReadyState = Extract<GapMappingsState, { readonly kind: "ready" }>;

/** The failed-read member of the panel state union. */
type FailedState = Extract<GapMappingsState, { readonly kind: "failed" }>;

/** Basis wording a reader sees. Every member is a label; none is re-derived from the evidence. */
const BASIS_LABELS: Readonly<Record<GapBasis, string>> = {
  documented: "Documented experience",
  inferred_transfer: "Possible transfer (hypothesis)",
  self_reported: "Self-reported",
  unknown: "Unknown",
};

/**
 * What each basis means, stated once rather than left to the reader.
 *
 * Each sentence repeats the contract's own qualification — documentation is not independent
 * verification, a transfer is not proof, a self-report does not establish competence, and a missing
 * mention is unknown — so no label can be read as an assessment result.
 */
const BASIS_EXPLANATIONS: Readonly<Record<GapBasis, string>> = {
  documented:
    "A stored source in this journey states this experience. Documentation is not independent verification, and it is not an assessment result.",
  inferred_transfer:
    "The analysis inferred a possible transfer from a related ability. It is a hypothesis: it needs validation, and it is not proof of competence.",
  self_reported:
    "Only the learner's own statement records this experience. A self-report does not establish competence, and no stored source is attached to it.",
  unknown:
    "No claim and no stored source mentions this skill. A missing mention is unknown: it is not a confirmed gap and not a judgement about the learner's ability.",
};

/**
 * Classification wording a reader sees, including the unvalidated transfer and the open case.
 *
 * The unknown classification is worded apart from the unknown basis, so a reader can tell "nothing
 * establishes this" from "the basis is that nothing was found"; both are shown, and neither is a
 * failure verdict about the learner. The suspected classification is worded as a request to check,
 * because the analysis asserts nothing about coverage there and a reader must not read a verdict —
 * least of all a gap — into it.
 */
const CLASSIFICATION_LABELS: Readonly<Record<GapClassification, string>> = {
  supported: "Supported by the recorded experience",
  partially_supported: "Partially supported by the recorded experience",
  transferable_needs_validation: "Transferable, needs validation",
  confirmed_learning_gap: "Confirmed learning gap",
  unknown: "Nothing established",
  suspected: "Worth a check, not a finding",
};

/** Priority wording a reader sees, matching the requirements panel's vocabulary. */
const PRIORITY_LABELS: Readonly<Record<RequirementPriority, string>> = {
  essential: "Must-have",
  desirable: "Nice-to-have",
  uncertain: "Unclear priority",
};

/** Recommendation wording: the kind says whether the next step asks or plans (IDD §7.1). */
const RECOMMENDATION_LABELS: Readonly<Record<RecommendationKind, string>> = {
  diagnostic: "Diagnostic step",
  objective: "Learning objective",
};

/**
 * Meaning of each closed resolver outcome a requirement can arrive with, taken from the resolver's
 * own vocabulary (`new`, `ambiguous`, `split`) rather than guessed from the mention.
 */
const OUTCOME_LABELS: Readonly<Record<UnresolvedMapping["outcome"], string>> = {
  new: "No existing entry was reused; the decision proposed a new one",
  ambiguous: "The decision matched more than one existing entry",
  split: "The decision split the mention across entries",
};

/**
 * The disclosure state every evidence control in one panel instance shares.
 *
 * One object keeps the identifier prefix, the open controls and the toggle together, so a control
 * never needs the whole panel state to render.
 */
type Disclosure = {
  /** Prefix of every `id` this panel renders, unique to this panel instance. */
  readonly idPrefix: string;
  /** Controls that are currently open, keyed by `entryKey#control`. */
  readonly openControls: readonly string[];
  /** Opens or closes one control by its state key. */
  readonly onToggle: (stateKey: string) => void;
};

/** Props of the panel body for the current state. */
type PanelContentProps = {
  /** State to render; exactly one member of the union. */
  readonly state: GapMappingsState;
  /** Disclosure state of the evidence controls, used by the ready state only. */
  readonly disclosure: Disclosure;
};

/** Props of the mapping list. */
type MappingListProps = {
  /** Entries to render, in the analysis's order. */
  readonly entries: readonly CandidateMappingEntry[];
  /** Disclosure state every evidence control shares. */
  readonly disclosure: Disclosure;
};

/** Props of one list row, which is either a mapping or an unresolved requirement. */
type EntryItemProps = {
  /** The row to render. */
  readonly entry: CandidateMappingEntry;
  /** One-based position of the row in the panel, used to name its controls. */
  readonly ordinal: number;
  /** Disclosure state every evidence control shares. */
  readonly disclosure: Disclosure;
};

/** Props of one analysed mapping. */
type MappedItemProps = {
  /** The finding to render. */
  readonly mapping: CandidateMapping;
  /** One-based position of the row in the panel. */
  readonly ordinal: number;
  /** Disclosure state every evidence control shares. */
  readonly disclosure: Disclosure;
};

/** Props of one requirement whose reviewed decision produced no mapping. */
type UnresolvedItemProps = {
  /** What the decision recorded about the requirement. */
  readonly unresolved: UnresolvedMapping;
};

/** Props of one mapping's evidence, which the lineage control reveals. */
type MappingEvidenceProps = {
  /** The mapping whose lineage is rendered. */
  readonly mapping: CandidateMapping;
  /** One-based position of the row in the panel. */
  readonly ordinal: number;
  /** Heading text of the mapping, used to identify the control. */
  readonly heading: string;
  /** Disclosure state every evidence control shares. */
  readonly disclosure: Disclosure;
};

/** Props of one source passage. */
type SourcePassageProps = {
  /** The passage to render. */
  readonly span: CandidateSourceSpan;
  /** Stable key of the entry the passage supports; identifies its disclosure state. */
  readonly entryKey: string;
  /** Heading text of the mapping, used to identify the control. */
  readonly heading: string;
  /** One-based position of the row in the panel. */
  readonly ordinal: number;
  /** Zero-based position of the passage within the mapping's spans. */
  readonly spanIndex: number;
  /** How many passages the mapping has, so the control can say "1 of 2". */
  readonly spanCount: number;
  /** Disclosure state every evidence control shares. */
  readonly disclosure: Disclosure;
};

/**
 * Reports whether a passage carries text that may be displayed.
 *
 * A blank excerpt is treated as unavailable rather than as a very short quote: an empty quotation
 * would look like a source that said nothing, when the honest statement is that no authorised text
 * is available to show.
 * @param span Passage the gap result returned.
 * @returns True when the passage has text to display.
 */
function hasExcerpt(span: CandidateSourceSpan): boolean {
  return span.excerpt.trim() !== "";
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
 * Names one row: the requirement's wording when the caller supplied it, else the mapped skill.
 *
 * The fallback is an identifier the analysis returned, not a sentence this panel made up, so a row
 * can never be headed by invented requirement text.
 * @param text The requirement's wording, or null when the caller supplied none.
 * @param fallback Identifier the analysis returned for this row.
 * @returns The heading text.
 */
function headingFor(text: string | null, fallback: string): string {
  return text === null ? fallback : text;
}

/**
 * Renders the reported facts of one mapping: basis, classification, requirement pin and depth.
 *
 * Every value comes from the analysis and is shown unchanged. An absent depth is omitted rather
 * than replaced with a guess, because "this requirement states no depth" is not something the panel
 * can decide.
 * @param props The mapping whose facts are shown.
 * @returns The definition list of reported facts.
 */
function MappingFacts({ mapping }: { readonly mapping: CandidateMapping }): JSX.Element {
  return (
    <dl>
      <dt>Basis</dt>
      <dd>{BASIS_LABELS[mapping.basis]}</dd>
      <dt>Classification</dt>
      <dd>{CLASSIFICATION_LABELS[mapping.classification]}</dd>
      <dt>Priority</dt>
      <dd>{PRIORITY_LABELS[mapping.priority]}</dd>
      {mapping.depth === null ? null : (
        <>
          <dt>Expected depth</dt>
          <dd>{mapping.depth}</dd>
        </>
      )}
      <dt>Requirement</dt>
      <dd>
        <code>{mapping.requirementKey}</code> at version {mapping.requirementVersion}
      </dd>
      <dt>Skill</dt>
      <dd>
        <code>{mapping.skillId}</code>
      </dd>
      {mapping.transferScope === null ? null : (
        <>
          <dt>Transfer scope</dt>
          <dd>{mapping.transferScope}</dd>
        </>
      )}
    </dl>
  );
}

/**
 * States what one basis means, so the label is never the only thing a reader has to interpret.
 * @param props Basis the mapping reported.
 * @returns The explanation of that basis.
 */
function BasisExplanation({ basis }: { readonly basis: GapBasis }): JSX.Element {
  return <p>{BASIS_EXPLANATIONS[basis]}</p>;
}

/**
 * Renders the recommended next step, which a diagnostic asks a question and an objective plans one.
 *
 * The recommendation is shown for every basis, including unknown, so an open skill comes with the
 * step the analysis suggests rather than with a verdict about the learner.
 * @param props The recommendation the finding carries.
 * @returns The recommendation as a labelled paragraph.
 */
function RecommendationNote({
  recommendation,
}: {
  readonly recommendation: GapRecommendation;
}): JSX.Element {
  return (
    <p>
      Recommended {RECOMMENDATION_LABELS[recommendation.kind].toLowerCase()}:{" "}
      {recommendation.text}
    </p>
  );
}

/**
 * Lists the claim references, source pins and accepted evidence behind one mapping.
 *
 * Every reference is displayed with the version the analysis pinned, and an empty list says so.
 * Nothing here can be read as an assessment: a claim is a claim, a source is a document and
 * accepted evidence is additional documentation (IDD §5.1).
 * @param props The mapping whose references are listed.
 * @returns The reference lists and the mapping edge.
 */
function LineageReferences({ mapping }: { readonly mapping: CandidateMapping }): JSX.Element {
  return (
    <>
      <p>
        Mapping edge <code>{mapping.mapping.relationType}</code> from{" "}
        <code>{mapping.mapping.fromId}</code> to <code>{mapping.mapping.toId}</code>.
      </p>
      <h4>Competency claims</h4>
      {mapping.claimRefs.length === 0 ? (
        <p>No competency claim is recorded for this mapping.</p>
      ) : (
        <ul>
          {mapping.claimRefs.map((claim) => (
            <li key={claim.claimId}>
              <code>{claim.claimId}</code> at version {claim.version}, about{" "}
              <code>{claim.skillId}</code>
            </li>
          ))}
        </ul>
      )}
      <h4>Source snapshots</h4>
      {mapping.sourceRefs.length === 0 ? (
        <p>No source snapshot is pinned by this mapping.</p>
      ) : (
        <ul>
          {mapping.sourceRefs.map((source) => (
            <li key={source.sourceId}>
              <code>{source.sourceId}</code> at version {source.version}
            </li>
          ))}
        </ul>
      )}
      <h4>Accepted evidence</h4>
      {mapping.evidenceRefs.length === 0 ? (
        <p>No accepted evidence is recorded for this mapping.</p>
      ) : (
        <ul>
          {mapping.evidenceRefs.map((evidenceId) => (
            <li key={evidenceId}>
              <code>{evidenceId}</code>
            </li>
          ))}
        </ul>
      )}
    </>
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
 * @param props Passage, its position, the mapping it supports and the disclosure state.
 * @returns The passage's control and its excerpt region, or its unavailable state.
 */
function SourcePassage(props: SourcePassageProps): JSX.Element {
  const { span, entryKey, heading, ordinal, spanIndex, spanCount, disclosure } = props;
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

  // Identifiers come from this panel's generated prefix and the positions, never from a requirement
  // key, so a key containing a space or a quote cannot break the `aria-controls` token. The
  // disclosure state is keyed by the entry's own identity, so a re-read keeps each passage open
  // under the entry it belongs to.
  const controlId = `${disclosure.idPrefix}-entry-${String(ordinal)}-passage-${String(spanIndex)}`;
  const excerptId = `${controlId}-excerpt`;
  const stateKey = `${entryKey}#passage:${String(spanIndex)}`;
  const open = disclosure.openControls.includes(stateKey);

  return (
    <li>
      <p>
        <button
          aria-controls={excerptId}
          aria-expanded={open}
          aria-label={`${open ? "Hide" : "Show"} source passage ${position} of ${spanCount} for mapping ${ordinal}: ${heading}`}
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
 * Renders one mapping's source passages, or states that it has none.
 *
 * An unknown mapping carries no passage by contract, so its absence is normal and stated as such
 * rather than presented as missing evidence (T04).
 * @param props The mapping whose passages are rendered and the disclosure state.
 * @returns The passage list or the absent-evidence explanation.
 */
function MappingPassages({
  mapping,
  ordinal,
  heading,
  disclosure,
}: MappingEvidenceProps): JSX.Element {
  if (mapping.spans.length === 0) {
    return (
      <p>
        No source passage is attached to this mapping, so no quote is shown. An unknown basis
        carries no passage by contract.
      </p>
    );
  }
  return (
    <ul>
      {mapping.spans.map((span, spanIndex) => (
        <SourcePassage
          key={`${String(spanIndex)}:${span.snapshotId}:${String(span.start)}`}
          span={span}
          entryKey={`${mapping.requirementKey}#${mapping.skillId}`}
          heading={heading}
          ordinal={ordinal}
          spanIndex={spanIndex}
          spanCount={mapping.spans.length}
          disclosure={disclosure}
        />
      ))}
    </ul>
  );
}

/**
 * Renders one mapping's lineage behind a labelled disclosure control.
 *
 * The control follows the same contract as a passage control: a native button with `aria-expanded`
 * and `aria-controls` naming a region that always exists. That is what keeps the claim, source and
 * evidence references available to a screen-reader user on demand instead of printing a wall of
 * identifiers before the reader has decided to check the lineage. Its accessible name begins with
 * the visible label and adds the row and its heading, so two rows stay distinguishable by name while
 * a speech-input user can still say what the control displays.
 * @param props The mapping, its position and heading, and the disclosure state.
 * @returns The lineage control with its reference region.
 */
function LineageDisclosure(props: MappingEvidenceProps): JSX.Element {
  const { mapping, ordinal, heading, disclosure } = props;
  // Identifiers use the generated prefix and the row's position, so no requirement key can break
  // the `aria-controls` token; the state key uses the entry's identity so a re-read keeps an open
  // lineage under the entry it belongs to.
  const controlId = `${disclosure.idPrefix}-entry-${String(ordinal)}-lineage`;
  const regionId = `${controlId}-references`;
  const stateKey = `${mapping.requirementKey}#${mapping.skillId}#lineage`;
  const open = disclosure.openControls.includes(stateKey);

  return (
    <div>
      <p>
        <button
          aria-controls={regionId}
          aria-expanded={open}
          // The name starts with the visible label, so speech input can say what the control shows
          // and axe's label-content-name-mismatch rule cannot fire. The suffix keeps two rows apart.
          aria-label={`${open ? "Hide" : "Show"} evidence references for mapping ${ordinal}: ${heading}`}
          onClick={() => disclosure.onToggle(stateKey)}
          type="button"
        >
          {open ? "Hide" : "Show"} evidence references
        </button>
      </p>
      <div hidden={!open} id={regionId}>
        <LineageReferences mapping={mapping} />
      </div>
    </div>
  );
}

/**
 * Renders one analysed mapping: its heading, reported facts, reasoning and evidence.
 *
 * The rationale and the uncertainty are both always printed, because they are what makes the
 * classification reviewable; a reader must not have to open a disclosure to learn what the analysis
 * could not establish.
 * @param props The mapping, its position and the disclosure state.
 * @returns The mapping as a list item.
 */
function MappedItem({ mapping, ordinal, disclosure }: MappedItemProps): JSX.Element {
  const heading = headingFor(mapping.requirementText, mapping.skillId);

  // The facts come first, then the reasoning that makes them reviewable, then the recommended
  // step, and only then the evidence: a reader can judge the label without opening anything, and
  // the identifiers stay behind the lineage control.
  return (
    <li>
      <h3>{heading}</h3>
      <MappingFacts mapping={mapping} />
      <BasisExplanation basis={mapping.basis} />
      <p>Why this classification holds: {mapping.rationale}</p>
      <p>What remains uncertain: {mapping.uncertainty}</p>
      <RecommendationNote recommendation={mapping.recommendation} />
      <LineageDisclosure
        mapping={mapping}
        ordinal={ordinal}
        heading={heading}
        disclosure={disclosure}
      />
      <h4>Source passages</h4>
      <MappingPassages
        mapping={mapping}
        ordinal={ordinal}
        heading={heading}
        disclosure={disclosure}
      />
    </li>
  );
}

/**
 * Renders one requirement whose reviewed decision produced no mapping.
 *
 * The row states the closed resolution outcome, the reason the decision recorded and the shortlist
 * it chose between, when the caller supplied them. It carries no classification and no basis,
 * because the analysis reached neither, and it is shown rather than hidden: an unresolved
 * requirement that disappeared would make an incomplete mapping look complete.
 * @param props The unresolved requirement as the reviewed decision reported it.
 * @returns The unresolved requirement as a list item.
 */
function UnresolvedItem({ unresolved }: UnresolvedItemProps): JSX.Element {
  const heading = headingFor(unresolved.requirementText, unresolved.mention);

  // The decision's outcome is shown before the reason and the shortlist, so the reader learns what
  // happened before reading why; a decision that came without either says so instead of rendering
  // an empty section that would look like missing data.
  return (
    <li>
      <h3>{heading}</h3>
      <dl>
        <dt>Mapping</dt>
        <dd>Unresolved: this requirement has no mapping decision yet</dd>
        <dt>Mention</dt>
        <dd>
          <code>{unresolved.mention}</code>
        </dd>
        <dt>Resolution</dt>
        <dd>{OUTCOME_LABELS[unresolved.outcome]}</dd>
        <dt>Requirement</dt>
        <dd>
          <code>{unresolved.requirementKey}</code> at version {unresolved.requirementVersion}
        </dd>
      </dl>
      <p>
        {unresolved.rationale === null
          ? "The decision came with no reason recorded."
          : `Reason recorded with the decision: ${unresolved.rationale}`}
      </p>
      <h4>Shortlist</h4>
      {unresolved.shortlist.length === 0 ? (
        <p>The decision kept no candidate for this mention.</p>
      ) : (
        <ul>
          {unresolved.shortlist.map((candidate) => (
            <li key={candidate.canonicalId}>
              {candidate.label} (<code>{candidate.canonicalId}</code>)
            </li>
          ))}
        </ul>
      )}
      <p>
        Nothing is classified here: without a reviewed mapping this view states neither a basis nor
        a classification, and it supplies none of its own.
      </p>
    </li>
  );
}

/**
 * Renders one row of the view, keeping a mapping and an unresolved requirement apart.
 * @param props The row, its position and the disclosure state.
 * @returns The mapped or unresolved list item.
 */
function EntryItem({ entry, ordinal, disclosure }: EntryItemProps): JSX.Element {
  switch (entry.kind) {
    case "mapped":
      return <MappedItem mapping={entry.mapping} ordinal={ordinal} disclosure={disclosure} />;
    case "unresolved":
      return <UnresolvedItem unresolved={entry.unresolved} />;
  }
}

/**
 * Renders every row the analysis returned.
 * @param props Entries and the disclosure state.
 * @returns The ordered mapping list.
 */
function MappingList({ entries, disclosure }: MappingListProps): JSX.Element {
  return (
    <ul>
      {entries.map((entry, index) => (
        <EntryItem
          key={
            entry.kind === "mapped"
              ? `${entry.mapping.requirementKey}#${entry.mapping.skillId}`
              : `${entry.unresolved.requirementKey}#unresolved`
          }
          entry={entry}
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
 * what a partial result supports: the list below is what the run returned, not what the candidate
 * covers.
 * @returns The partial-analysis notice.
 */
function PartialNotice(): JSX.Element {
  return (
    <p role="status">
      This analysis is partial. Only the mappings it returned are shown, and nothing is supplied for
      the requirements it did not reach.
    </p>
  );
}

/**
 * Explains a finished read that returned no row.
 *
 * The two explanations are deliberately different. A completed analysis may say that it mapped
 * nothing; a partial one may only say that it returned nothing so far, because claiming there is
 * nothing to map would state a result the run never reached.
 * @param props Whether the analysis that returned nothing was partial.
 * @returns The matching empty state.
 */
function EmptyExplanation({ partial }: { readonly partial: boolean }): JSX.Element {
  if (partial) {
    return (
      <EmptyState title="No mappings could be shown">
        <p>
          The partial analysis returned no mapping, which does not mean the candidate has none.
          Nothing is supplied here to fill the gap.
        </p>
      </EmptyState>
    );
  }
  return (
    <EmptyState title="No mappings were returned">
      <p>
        The analysis returned no candidate mapping for these requirements. This view shows only what
        the analysis returned and adds nothing of its own.
      </p>
    </EmptyState>
  );
}

/**
 * Renders the finished-read states of the view.
 *
 * An empty list is rendered as its own explanation rather than as an empty `<ul>`; a partial run is
 * announced before the list so the reader knows the list may be incomplete before reading it.
 * @param props Finished state and the disclosure state every evidence control shares.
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
  const empty = state.entries.length === 0;

  return (
    <>
      {partial ? <PartialNotice /> : null}
      {empty ? <EmptyExplanation partial={partial} /> : null}
      {empty ? null : <MappingList entries={state.entries} disclosure={disclosure} />}
    </>
  );
}

/**
 * Renders a failed read with its typed code and the retry control.
 *
 * The region is an alert, so the failure is announced when it replaces the pending state. Only the
 * caller's own message is rendered: a response body is untrusted text, so it never reaches this
 * view as markup or even as a quote.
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
 * @param props State to render and the disclosure state of the evidence controls.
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
 * Candidate mapping view: what the analysis recorded for each requirement, and what it rests on.
 *
 * The view renders one typed view model and nothing else. It fetches no data, reads no storage and
 * applies no rule: the basis, the classification, the rationale, the uncertainty, the transfer
 * scope, every reference and every passage are the values the gap result returned. In particular
 * the four basis labels are read from the data, so a documented claim is never labelled from a
 * keyword and an omitted skill is never labelled as a gap (IDD §5.1, T04).
 *
 * There is no proficiency, readiness, hiring-probability or progress value here, and none is
 * computed: the view has no field, no total and no control that could carry one, so no mapping can
 * be presented as claimed mastery. Requirement text, rationales, shortlist labels and excerpts are
 * escaped text; there is no `dangerouslySetInnerHTML` and no Markdown pipeline in this file, so a
 * source that contains a script tag shows the characters instead of running them.
 *
 * Loading, failure, empty and partial are visible states rather than a blank view, and evidence is
 * available through labelled disclosure controls instead of being printed always.
 * @param props The state the caller's read produced.
 * @returns The mapping view region.
 */
export function GapMappings({ state }: GapMappingsProps): JSX.Element {
  const titleId = useId();
  // The identifier prefix comes from React rather than from a requirement key, so every `id` and
  // `aria-controls` token stays a single token even when a key contains a space or a quote; the
  // row's position and the control's kind complete each identifier.
  const idPrefix = useId();
  const [openControls, setOpenControls] = useState<readonly string[]>([]);

  /**
   * Opens or closes one evidence control, leaving every other control as it is.
   * @param stateKey State key of the control that was activated.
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
      <h2 id={titleId}>Candidate mappings</h2>
      <p>
        Each row states the basis the analysis recorded — documented experience, a possible
        transfer, a self-report or unknown — together with its classification, its reasoning and the
        source passages behind it. The labels are the analysis's own values; this view never re-reads
        the evidence to relabel a mapping, and a requirement whose mapping is not reviewed stays
        visible as unresolved.
      </p>
      <p>
        This view reports how far the recorded evidence goes and what remains open. It is not an
        assessment: no proficiency, readiness or hiring expectation is stated or inferred here.
      </p>
      {panelContent({ state, disclosure: { idPrefix, openControls, onToggle: toggle } })}
    </section>
  );
}
