/**
 * The published vocabularies of a source pack, rendered without deciding anything.
 *
 * Every function here reads a closed enum the contract publishes and returns the token together
 * with a short explanation. None of them decides a state, chooses a source, ranks evidence or
 * claims a cause: a pack's status, a facet's coverage, a card's origin, a run's error state and a
 * budget are all supplied by the server, and a value this module does not recognise is rendered as
 * its own text rather than mapped onto a guess. Those functions are also the only place a closed
 * vocabulary is turned into prose, so one wording change reaches every region of the panel.
 *
 * Provenance is the one derivation here, and it uses published fields only: `card`, `visibility`,
 * `kind` and `search_mode`. The contract publishes a card only for a source a preparation
 * assessed, so a source the notebook read lists without a pack is described by its visibility
 * alone and no research origin is asserted for it.
 */
import type {
  CoverageReport,
  CoverageState,
  NotebookMaterial,
  PackSearchMode,
  PackStatus,
  ResearchErrorState,
  SourceAccessState,
  SourceAuthorityTier,
  SourceCardState,
  SourceDecision,
  SourceSnapshot,
  SourceVisibility,
} from "../../api/notebook";

/** One closed token with the words the panel shows beside it. */
export type VocabularyEntry<TToken extends string> = {
  /** The token exactly as the server published it; never re-spelled here. */
  readonly token: TToken;
  /** The panel's short explanation of that token, in sentence case. */
  readonly gloss: string;
};

/**
 * Renders one pack status as the published token and the one sentence that distinguishes it.
 *
 * The three states must never collapse into one another: a learner has to be able to tell that a
 * `limited` pack was delivered with stated gaps while a `blocked` pack was refused outright, so
 * each status carries its own sentence beside the token the server published. The token is the
 * badge's whole text; its capitalisation is presentational and changes no value.
 * @param status Closed status the prepared pack published.
 * @returns The token and the sentence the status region shows.
 */
export function describePackStatus(status: PackStatus): {
  readonly token: PackStatus;
  readonly sentence: string;
} {
  switch (status) {
    case "ready":
      return {
        token: status,
        sentence:
          "The runtime reported this pack ready: the mandatory coverage was adequate, so it may " +
          "carry a lesson.",
      };
    case "limited":
      return {
        token: status,
        sentence:
          "The runtime reported this pack limited: the lesson can be delivered only with the " +
          "facets it lists as unresolved.",
      };
    case "blocked":
      return {
        token: status,
        sentence:
          "The runtime reported this pack blocked and refused to serve the lesson from the " +
          "material it assessed.",
      };
  }
}

/** The four facet states of a coverage report, with what each one asserts. */
const COVERAGE_STATES: Readonly<Record<CoverageState, string>> = {
  covered: "a matching passage was found for this facet",
  partial: "the selected passages cover this facet only in part",
  missing: "no evidence for this facet was found in the selected material",
  conflicting: "the selected sources disagree about this facet",
};

/**
 * Renders one facet's coverage state.
 * @param state Closed state the pack's report assigned.
 * @returns The token and the sentence explaining what it asserts.
 */
export function describeCoverageState(state: CoverageState): VocabularyEntry<CoverageState> {
  return { token: state, gloss: COVERAGE_STATES[state] };
}

/** The four card states of an assessed source, with what each one establishes. */
const CARD_STATES: Readonly<Record<SourceCardState, string>> = {
  live: "discovered by this preparation's search run and selected from indexed evidence",
  selected: "a captured library source the pack selected, not discovered by this run",
  discovered: "discovered by search but contributing no coverage, so it is offered and not selected",
  limited: "discovered and evaluated as metadata only, so it cites no excerpt",
};

/**
 * Renders one card state.
 * @param card Closed card state the preparation assigned.
 * @returns The token and the sentence explaining what it establishes.
 */
export function describeCard(card: SourceCardState): VocabularyEntry<SourceCardState> {
  return { token: card, gloss: CARD_STATES[card] };
}

/** The three intake paths one preview document names. */
const MATERIALS: Readonly<Record<NotebookMaterial, string>> = {
  text: "text the learner pasted, normalised by the input-text rule",
  pdf: "text extracted from an uploaded PDF behind the upload gates",
  url: "text the acquisition port resolved from one public locator",
};

/**
 * Renders which intake path produced one preview.
 *
 * The preview carries its material so a reader can tell an edited note from a fetched page without
 * inferring it from the shape of the value; this function is the only place that token becomes
 * prose.
 * @param material Closed material the preview published.
 * @returns The token and the sentence explaining what produced the text.
 */
export function describeMaterial(material: NotebookMaterial): VocabularyEntry<NotebookMaterial> {
  return { token: material, gloss: MATERIALS[material] };
}

/** The two source scopes, with what each one allows. */
const VISIBILITIES: Readonly<Record<SourceVisibility, string>> = {
  shared: "a public document record that may be shared with other learners",
  journey_private: "a source only this journey may read",
};

/**
 * Renders one source scope.
 * @param visibility Closed visibility the snapshot published.
 * @returns The token and the sentence explaining what it allows.
 */
export function describeVisibility(
  visibility: SourceVisibility,
): VocabularyEntry<SourceVisibility> {
  return { token: visibility, gloss: VISIBILITIES[visibility] };
}

/** The two research seams, with what each one contacted. */
const SEARCH_MODES: Readonly<Record<PackSearchMode, string>> = {
  fixture: "the committed fixture corpus, which makes no network call",
  live: "the configured live search provider, within the run's budget",
};

/**
 * Renders the research seam one preparation used.
 * @param mode Closed search mode the preparation published.
 * @returns The token and the sentence explaining what it contacted.
 */
export function describeSearchMode(mode: PackSearchMode): VocabularyEntry<PackSearchMode> {
  return { token: mode, gloss: SEARCH_MODES[mode] };
}

/** The five recoverable states a bounded research run may end in. */
const RESEARCH_STATES: Readonly<Record<ResearchErrorState, string>> = {
  limited: "the run produced partial coverage and names the facets it did not reach",
  needs_input: "the run stopped for a learner decision, such as a source selection",
  budget_exhausted: "a query, fetch or cost budget was spent before coverage was reached",
  provider_unavailable: "a search, extraction or index provider failed",
  blocked: "research cannot deliver a responsible pack for this objective",
};

/**
 * Renders one recoverable state the run ended in.
 *
 * The panel shows these as the runtime's own reasons for a pack that is short of evidence, and
 * adds no cause of its own: the state, the coverage difference and the pack's reasons are the
 * whole published account of why the pack reads as it does.
 * @param state Closed error state the run published.
 * @returns The token and the sentence explaining what it reports.
 */
export function describeResearchState(
  state: ResearchErrorState,
): VocabularyEntry<ResearchErrorState> {
  return { token: state, gloss: RESEARCH_STATES[state] };
}

/** The four reviewed decisions about a source. */
const DECISIONS: Readonly<Record<SourceDecision, string>> = {
  accepted: "usable as evidence within its reuse policy",
  limited: "usable only with the stated limitation",
  rejected: "not usable, with the reason recorded on the evaluation",
  pending_review: "decided by nobody yet, so it may not be used as evidence",
};

/**
 * Renders one reviewed decision.
 * @param decision Closed decision the evaluation published.
 * @returns The token and the sentence explaining what it allows.
 */
export function describeDecision(decision: SourceDecision): VocabularyEntry<SourceDecision> {
  return { token: decision, gloss: DECISIONS[decision] };
}

/** The two authority tiers, as a ranking input rather than a validity claim. */
const AUTHORITIES: Readonly<Record<SourceAuthorityTier, string>> = {
  primary: "primary official documentation, a standard or original research",
  secondary: "a reputable secondary source that supplements rather than overrides",
};

/**
 * Renders one authority tier.
 * @param authority Closed tier the evaluation published.
 * @returns The token and the sentence explaining what it ranks.
 */
export function describeAuthority(
  authority: SourceAuthorityTier,
): VocabularyEntry<SourceAuthorityTier> {
  return { token: authority, gloss: AUTHORITIES[authority] };
}

/** The two access states a snapshot may carry. */
const ACCESS_STATES: Readonly<Record<SourceAccessState, string>> = {
  available: "the content was retrieved and may be used within its reuse policy",
  unavailable: "the content could not be read, so no excerpt and no coverage can be claimed",
};

/**
 * Renders one access state.
 * @param access Closed state the snapshot published.
 * @returns The token and the sentence explaining what it allows.
 */
export function describeAccess(access: SourceAccessState): VocabularyEntry<SourceAccessState> {
  return { token: access, gloss: ACCESS_STATES[access] };
}

/** The two reuse policies a snapshot may carry, with what each one allows. */
const REUSE_POLICIES: Readonly<Record<SourceSnapshot["reuse_policy"], string>> = {
  permitted: "the content may be stored and its passages quoted within the recorded licence",
  metadata_only: "only metadata may be kept, so no excerpt and no quoted passage is shown",
};

/**
 * Renders one reuse policy, the source's rights over its stored content.
 * @param policy Closed policy the snapshot published.
 * @returns The token and the sentence explaining what it allows.
 */
export function describeReuse(
  policy: SourceSnapshot["reuse_policy"],
): VocabularyEntry<SourceSnapshot["reuse_policy"]> {
  return { token: policy, gloss: REUSE_POLICIES[policy] };
}

/** Which of the three origins the published fields establish for one source. */
export type SourceOrigin = "corpus" | "private" | "research";

/** One source's origin, as the published fields establish it. */
export type SourceProvenance = {
  /** The origin the panel names: the frozen corpus, a journey-private source or a research run. */
  readonly origin: SourceOrigin;
  /** The sentence the panel shows beside the source, phrased from the published fields only. */
  readonly sentence: string;
};

/**
 * Reports whether a card state is one the preparation's search run produced.
 * @param card Card state, or null when no preparation assessed this source.
 * @returns True for the three states a discovered source can carry.
 */
function isResearchCard(card: SourceCardState | null): boolean {
  return card === "live" || card === "discovered" || card === "limited";
}

/**
 * Names one source's origin from the published card, visibility and search mode.
 *
 * The mapping is the contract's own vocabulary, not this panel's inference: a research card exists
 * only because the run discovered the source, and `search_mode` states whether that run contacted
 * the network or read the committed corpus. A source with no card was not assessed by a
 * preparation, so its scope is the whole statement and no research origin is claimed.
 * @param source The snapshot metadata the source carries; only `visibility` is read here.
 * @param card Card state the preparation assigned, or null when none did.
 * @param searchMode Which seam the preparation used, or null when no preparation ran.
 * @returns The origin and the sentence the panel shows.
 */
export function provenanceOf(
  source: { readonly visibility: SourceVisibility },
  card: SourceCardState | null,
  searchMode: PackSearchMode | null,
): SourceProvenance {
  if (isResearchCard(card)) {
    const live = searchMode === "live";
    return {
      origin: "research",
      sentence: live
        ? "Found by this preparation's live search run."
        : "Found by this preparation's search run over the committed corpus, which made no " +
          "network call.",
    };
  }
  if (source.visibility === "journey_private") {
    return {
      origin: "private",
      sentence:
        card === null
          ? "A journey-private source that only this journey can read."
          : "A journey-private source the pack selected; this run did not discover it.",
    };
  }
  return {
    origin: "corpus",
    sentence:
      card === null
        ? "A shared source record in the captured library."
        : "A captured shared-library source the pack selected; this run did not discover it.",
  };
}

/** One facet whose state differs between the run's two coverage reports. */
export type FacetChange = {
  /** The facet label the reports share. */
  readonly facet: string;
  /** State before the run, or null when that report does not name the facet. */
  readonly before: CoverageState | null;
  /** State after the run, or null when that report does not name the facet. */
  readonly after: CoverageState | null;
};

/**
 * Lists the facets the run's before and after reports do not agree on.
 *
 * This is a comparison of two published reports, not an explanation: the panel shows which facets
 * changed and by how much, and the runtime's own `error_states` and the pack's `reasons` remain the
 * only account of why. A report the run did not publish contributes no change, because an absent
 * report is not an empty one.
 * @param before Coverage the run reported before it searched, or null when it reported none.
 * @param after Coverage the run reported afterwards, or null when it reported none.
 * @returns One entry per differing facet, in the order the after report lists them.
 */
export function coverageChanges(
  before: CoverageReport | null | undefined,
  after: CoverageReport | null | undefined,
): readonly FacetChange[] {
  if (before === null || before === undefined || after === null || after === undefined) {
    return [];
  }
  const beforeStates = new Map(before.facets.map((facet) => [facet.facet, facet.status]));
  const afterStates = new Map(after.facets.map((facet) => [facet.facet, facet.status]));
  const labels = [...new Set([...beforeStates.keys(), ...afterStates.keys()])];
  return labels
    .filter((label) => beforeStates.get(label) !== afterStates.get(label))
    .map((label) => ({
      facet: label,
      before: beforeStates.get(label) ?? null,
      after: afterStates.get(label) ?? null,
    }));
}
