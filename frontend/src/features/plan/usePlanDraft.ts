/**
 * The reads behind the plan page: the account's journey, its plan versions, and the document of the
 * version the learner opened.
 *
 * **The journey comes from the server, never from the address.** The hook reads the account's own
 * journey list — a route that filters inside the session's scope — and builds every later path from
 * the identifier that answer carries. There is no journey or version parameter in the browser
 * address, so a visitor cannot point this page at a journey or a version the server has not already
 * proved they can see.
 *
 * **A version is addressed by lineage and version.** The collection may hold more than one plan
 * lineage, so a choice names the plan identifier and the record version. The default choice is the
 * newest draft, because a draft is what a learner reviews and approves; when the journey holds no
 * draft, the newest version is shown. A selection the collection no longer holds falls back to the
 * default instead of addressing a version the server stopped listing.
 *
 * **Solutions are states, not booleans.** Each read resolves to a discriminated state — loading,
 * failed with a typed reason, absent, empty, ready — so the page renders a distinct state for each
 * instead of guessing from a truthy value, and the compiler proves every branch is handled.
 *
 * **Reload is explicit.** `reloadStored` re-reads the collection and `reloadJourney` re-reads the
 * journey list. Nothing re-reads on its own, a timer or a focus change, so a version that moved on
 * is never replaced underneath the learner while they are reading it.
 */
import { useQuery } from "@tanstack/react-query";
import { useCallback, useMemo, useState } from "react";
import { listJourneys } from "../../api/client";
import { listJourneyPlans, readJourneyPlanVersion } from "../../api/plans";
import type { PlanVersionRead, PlanVersionSummary } from "../../api/plans";
import { privateQueryKey } from "../../api/queryKeys";
import { defaultChoice, choiceExists, summaryOf } from "./planDocument";
import type { PlanVersionChoice } from "./planDocument";
import { failureInfo, isSessionExpiry } from "./planFailure";
import type { FailureInfo } from "./planFailure";

/** Sentence shown when the account's journey list could not be read. */
const JOURNEY_READ_FAILURE = "Your journeys could not be read.";

/** Sentence shown when one journey's plan versions could not be read. */
const COLLECTION_READ_FAILURE = "The plan versions of this journey could not be read.";

/** Sentence shown when the document filed under one version could not be read. */
const DOCUMENT_READ_FAILURE = "The document filed for this plan version could not be read.";

/** The collection a query holds before it has data, so a render never indexes `undefined`. */
const NO_VERSIONS: readonly PlanVersionSummary[] = [];

/** State of the account's journey read, which decides whether a plan can be read at all. */
export type JourneyState =
  | { readonly kind: "loading" }
  | { readonly kind: "failed"; readonly failure: FailureInfo }
  | { readonly kind: "absent" }
  | { readonly kind: "ready" };

/** State of one journey's plan collection. */
export type PlanCollectionState =
  | { readonly kind: "loading" }
  | { readonly kind: "failed"; readonly failure: FailureInfo }
  | { readonly kind: "empty" }
  | { readonly kind: "ready"; readonly versions: readonly PlanVersionSummary[] };

/** State of the document read for the displayed version. */
export type PlanDocumentState =
  | { readonly kind: "loading" }
  | { readonly kind: "failed"; readonly failure: FailureInfo }
  | { readonly kind: "ready"; readonly read: PlanVersionRead };

/** Everything the plan page needs from its reads, and the actions it may take on them. */
export type PlanDraftController = {
  /** The journey the collection belongs to, or null before the list answered. */
  readonly journeyId: string | null;
  /**
   * The version of the journey this read returned, or null before the list answered.
   *
   * A generation states this version, so the plan is planned from the constraints the page read
   * rather than from a value the page derives or remembers.
   */
  readonly journeyVersion: number | null;
  /** The account's journey read. */
  readonly journey: JourneyState;
  /** The displayed journey's plan collection. */
  readonly collection: PlanCollectionState;
  /** The version the page displays, or null when the journey holds no plan version. */
  readonly choice: PlanVersionChoice | null;
  /** The summary of the displayed version, or null when it is not in the collection. */
  readonly summary: PlanVersionSummary | null;
  /** The document read of the displayed version. */
  readonly document: PlanDocumentState;
  /** Reports whether a read failed because the session ended, so the shell can be told. */
  readonly sessionExpired: boolean;
  /** Opens one version the collection published; the choice is kept until the collection drops it. */
  selectVersion(choice: PlanVersionChoice): void;
  /** Repeats the journey read, which is what a failed journey panel's retry does. */
  retryJourneys(): void;
  /** Repeats the collection read, which is what a failed plan list's retry does. */
  retryCollection(): void;
  /** Repeats the document read of the displayed version. */
  retryDocument(): void;
  /**
   * Re-reads the collection and lets the default choice apply, which is what an explicit reload
   * after a conflict does.
   * @returns The summaries the server now reports, or null when the re-read failed.
   */
  reloadStored(): Promise<readonly PlanVersionSummary[] | null>;
  /**
   * Re-reads the journey list, which is what an explicit reload after a stale generation does.
   * @returns The journey version the server now reports, or null when the re-read failed or the
   * account holds no journey.
   */
  reloadJourney(): Promise<number | null>;
};

/**
 * Reads the plan state one signed-in owner may see, and reports it as renderable states.
 * @param ownerId The server-issued owner identifier, or null while no session is held.
 * @returns The journey, collection, displayed version, its document and the read actions.
 */
export function usePlanDraft(ownerId: string | null): PlanDraftController {
  const [selection, setSelection] = useState<PlanVersionChoice | null>(null);

  const journeysKey = useMemo(() => [...privateQueryKey(ownerId), "journeys"], [ownerId]);
  const journeys = useQuery({
    queryKey: journeysKey,
    queryFn: listJourneys,
    enabled: ownerId !== null,
  });
  const journeyId = journeys.data?.[0]?.journey_id ?? null;
  const journeyVersion = journeys.data?.[0]?.version ?? null;

  const collectionKey = useMemo(
    () => [...journeysKey, "plans", journeyId],
    [journeyId, journeysKey],
  );
  const collection = useQuery({
    queryKey: collectionKey,
    queryFn: async (): Promise<readonly PlanVersionSummary[]> =>
      journeyId === null ? NO_VERSIONS : listJourneyPlans(journeyId),
    enabled: ownerId !== null && journeyId !== null,
  });
  const versions = collection.data ?? NO_VERSIONS;

  // The learner's own selection wins while the collection still holds it; everything else falls
  // back to the newest draft, so one state always opens one version.
  const keptSelection =
    selection !== null && choiceExists(versions, selection) ? selection : null;
  const choice = keptSelection ?? defaultChoice(versions);
  const summary = summaryOf(versions, choice);

  const documentKey = useMemo(
    () => [
      ...collectionKey,
      "version",
      choice?.planId ?? null,
      choice?.version ?? null,
    ],
    [collectionKey, choice],
  );
  const document = useQuery({
    queryKey: documentKey,
    queryFn: async (): Promise<PlanVersionRead | null> =>
      journeyId === null || choice === null
        ? null
        : readJourneyPlanVersion({ journeyId, planVersion: choice.version }),
    enabled: ownerId !== null && journeyId !== null && choice !== null,
  });

  const journeyFailure = journeys.error;
  const collectionFailure = collection.error;
  const documentFailure = document.error;

  const journeyState: JourneyState = (() => {
    if (journeys.status === "pending") {
      return { kind: "loading" };
    }
    if (journeys.status === "error") {
      return {
        kind: "failed",
        failure: failureInfo(journeys.error, JOURNEY_READ_FAILURE),
      };
    }
    return journeyId === null ? { kind: "absent" } : { kind: "ready" };
  })();

  const collectionState: PlanCollectionState = (() => {
    if (collection.status === "pending") {
      return { kind: "loading" };
    }
    if (collection.status === "error") {
      return {
        kind: "failed",
        failure: failureInfo(collection.error, COLLECTION_READ_FAILURE),
      };
    }
    return versions.length === 0
      ? { kind: "empty" }
      : { kind: "ready", versions };
  })();

  const documentState: PlanDocumentState = (() => {
    if (document.status === "pending") {
      return { kind: "loading" };
    }
    if (document.status === "error") {
      return {
        kind: "failed",
        failure: failureInfo(document.error, DOCUMENT_READ_FAILURE),
      };
    }
    const read = document.data ?? null;
    // A ready query with no payload can only happen before the first fetch of a disabled key, and
    // the page never reaches this branch while it is disabled.
    return read === null ? { kind: "loading" } : { kind: "ready", read };
  })();

  const sessionExpired =
    isSessionExpiry(journeyFailure) ||
    isSessionExpiry(collectionFailure) ||
    isSessionExpiry(documentFailure);

  const selectVersion = useCallback((next: PlanVersionChoice): void => {
    setSelection(next);
  }, []);

  // Destructured so the callbacks depend on the stable refetch functions rather than on a result
  // object React Query re-creates on every render.
  const { refetch: refetchJourneys } = journeys;
  const { refetch: refetchCollection } = collection;
  const { refetch: refetchDocument } = document;

  const retryJourneys = useCallback((): void => {
    void refetchJourneys();
  }, [refetchJourneys]);

  const retryCollection = useCallback((): void => {
    void refetchCollection();
  }, [refetchCollection]);

  const retryDocument = useCallback((): void => {
    void refetchDocument();
  }, [refetchDocument]);

  const reloadStored = useCallback(async (): Promise<readonly PlanVersionSummary[] | null> => {
    // Clearing the selection first means the default choice of the *fresh* collection applies, so
    // the version the page shows after a reload is the one the server now holds as the draft.
    setSelection(null);
    const result = await refetchCollection();
    if (result.error !== null) {
      return null;
    }
    return result.data ?? NO_VERSIONS;
  }, [refetchCollection]);

  const reloadJourney = useCallback(async (): Promise<number | null> => {
    const result = await refetchJourneys();
    if (result.error !== null) {
      return null;
    }
    // The list's own first entry is the journey this page reads, so the version reported here is
    // the version a later generation would state rather than a value this hook remembered.
    return result.data?.[0]?.version ?? null;
  }, [refetchJourneys]);

  return {
    journeyId,
    journeyVersion,
    journey: journeyState,
    collection: collectionState,
    choice,
    summary,
    document: documentState,
    sessionExpired,
    selectVersion,
    retryJourneys,
    retryCollection,
    retryDocument,
    reloadStored,
    reloadJourney,
  };
}
