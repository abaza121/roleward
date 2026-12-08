/**
 * The reviewed skill catalogue the gap editor's search reads, reduced to the states it renders.
 *
 * The goal page's own hook module reads the goal, the templates and the gap; this one reads the
 * catalogue a target may be added from, because that is a different question with a different
 * failure: a goal the page cannot read leaves nothing to edit, while an unreadable catalogue leaves
 * the removals usable and only the search unavailable.
 *
 * **Only accepted entries are offered.** The catalogue's `status` is the contract's review
 * lifecycle, and ADR-014 §9 lets a learner add only a canonical skill the reviewed catalogue already
 * holds. The hook therefore publishes exactly the `accepted` entries, so no control downstream can
 * offer an entry that would be refused, and nothing here invents an entry to fill an empty list.
 *
 * **Nothing is retried automatically.** The read starts once for the mount, is aborted on unmount,
 * and a retry is the reader activating the editor's own control. A failure keeps the typed query on
 * screen because the query is the editor's state, not this hook's.
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { listSkills } from "../../api/skillProfile";
import type { SkillCatalogEntry } from "../../api/skillProfile";
import { failureFacts } from "./goalFailure";
import type { ReadFailure } from "./goalFailure";

/** The states the reviewed skill read can put the editor's search in. */
export type SkillCatalogueState =
  | { readonly kind: "loading" }
  | { readonly kind: "ready"; readonly entries: readonly SkillCatalogEntry[] }
  | { readonly kind: "failed"; readonly failure: ReadFailure };

/** One settled catalogue read, remembered with the attempt it answered. */
type SettledCatalogue = {
  /** Identity of the attempt this answer belongs to. */
  readonly key: string;
  /** The state that answer produced. */
  readonly entries: SkillCatalogueState;
};

/** What one catalogue read returns: the state and the explicit way to read again. */
export type SkillCatalogueResult = {
  /** The state to render; exactly one member of the union. */
  readonly state: SkillCatalogueState;
  /** The entries a target may be added from: the accepted ones, or none while unreadable. */
  readonly addable: readonly SkillCatalogEntry[];
  /** Starts a fresh read, used by the editor's own retry control. */
  readonly retry: () => void;
};

/**
 * Reads the reviewed skill catalogue and publishes the entries a target may be added from.
 *
 * The accepted entries are derived per render from the settled answer rather than remembered in a
 * second piece of state, so a retry cannot leave the picker offering a list from the previous
 * attempt while the state says it is still loading.
 * @returns The current state, the addable entries and the retry action.
 */
export function useSkillCatalogue(): SkillCatalogueResult {
  const [settled, setSettled] = useState<SettledCatalogue | null>(null);
  const [attempt, setAttempt] = useState(0);
  const key = JSON.stringify(["skill-catalogue", attempt]);
  const state: SkillCatalogueState = settled?.key === key ? settled.entries : { kind: "loading" };

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;

    void listSkills({ signal: controller.signal })
      .then((catalog) => {
        if (cancelled) {
          return;
        }
        setSettled({ key, entries: { kind: "ready", entries: catalog.entries } });
      })
      .catch((error: unknown) => {
        if (cancelled) {
          return;
        }
        setSettled({ key, entries: { kind: "failed", failure: failureFacts(error) } });
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [key]);

  /**
   * Starts one fresh read of the catalogue.
   * @returns Nothing; the attempt counter moves and the effect reads again.
   */
  const retry = useCallback((): void => {
    setAttempt((previous) => previous + 1);
  }, []);

  // Only reviewed, accepted content may become a target, so the review state decides what the
  // search may offer rather than a downstream filter that could be forgotten. The memo reads the
  // settled answer and its key rather than the derived state, so it changes only when a new answer
  // arrives.
  const addable = useMemo(
    () =>
      settled === null || settled.key !== key || settled.entries.kind !== "ready"
        ? []
        : settled.entries.entries.filter((entry) => entry.status === "accepted"),
    [settled, key],
  );

  return { state, addable, retry };
}
