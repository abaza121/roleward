/**
 * The one passage read behind the source inspector.
 *
 * Opening a citation starts a scoped `GET` for that citation's own `span_id`; the hook holds the
 * pending read, the stored excerpt the server returned, or the refusal it reported. Nothing here
 * selects a citation or substitutes one passage for another: a new open aborts the previous read
 * and starts its own, and a failure keeps the citation that was asked for so the inspector can name
 * its span, its validation state and the typed code.
 *
 * The hook is the page's, not a marker's, because the inspector is one region: activating a second
 * marker replaces what the inspector shows rather than opening a second record beside the first.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { readJourneyPassage } from "../../api/sessions";
import type { LessonCitation, PassageExcerpt } from "../../api/sessions";
import { toFailureInfo } from "./notebookFailure";
import type { FailureInfo } from "./useNotebookSources";

/** One state of the source inspector: closed, reading, stored or refused. */
export type InspectorState =
  | {
      /** Nothing has been opened since the page mounted. */
      readonly kind: "idle";
    }
  | {
      /** The passage read is in flight for this citation. */
      readonly kind: "reading";
      /** The citation whose own span is being read. */
      readonly citation: LessonCitation;
    }
  | {
      /** The server returned the stored excerpt for this citation's span. */
      readonly kind: "resolved";
      /** The citation the excerpt belongs to. */
      readonly citation: LessonCitation;
      /** The stored passage, exactly as the index holds it. */
      readonly passage: PassageExcerpt;
    }
  | {
      /** The read was refused; the citation and its span stay named in the inspector. */
      readonly kind: "unavailable";
      /** The citation the read was for. */
      readonly citation: LessonCitation;
      /** What the refusal reported. */
      readonly failure: FailureInfo;
    };

/** The inspector state and the two actions the page offers. */
export type SourceInspectorModel = {
  /** One state the inspector renders. */
  readonly state: InspectorState;
  /** Reads the stored passage for one citation's own span. */
  readonly open: (citation: LessonCitation) => void;
  /** Returns the inspector to its idle state. */
  readonly close: () => void;
};

/** Fixed sentence a failed passage read shows before the server's own message. */
const PASSAGE_FALLBACK = "The stored passage could not be read.";

/** Options of the inspector hook. */
export type UseSourceInspectorOptions = {
  /** Journey the passage read is scoped to, from the caller's authorised read. */
  readonly journeyId: string;
};

/**
 * Holds the passage read and the citation it belongs to.
 * @param options Journey the read is scoped to.
 * @returns The inspector state and its open and close actions.
 */
export function useSourceInspector(options: UseSourceInspectorOptions): SourceInspectorModel {
  const [state, setState] = useState<InspectorState>({ kind: "idle" });
  const controller = useRef<AbortController | null>(null);
  const sequence = useRef(0);

  // A read that outlives the page must not resolve into state nobody can see, and aborting the
  // request is what releases it rather than leaving it to finish unobserved.
  useEffect(() => {
    return () => {
      controller.current?.abort();
    };
  }, []);

  const open = useCallback(
    (citation: LessonCitation): void => {
      controller.current?.abort();
      const next = new AbortController();
      controller.current = next;
      const turn = (sequence.current += 1);
      setState({ kind: "reading", citation });
      readJourneyPassage({
        journeyId: options.journeyId,
        spanId: citation.span_id,
        signal: next.signal,
      }).then(
        (passage) => {
          // An aborted read and a superseded read both settle after their state is obsolete.
          if (next.signal.aborted || sequence.current !== turn) {
            return;
          }
          setState({ kind: "resolved", citation, passage });
        },
        (error: unknown) => {
          if (next.signal.aborted || sequence.current !== turn) {
            return;
          }
          // The citation that was asked for is kept, so a refusal names the span it belongs to.
          setState({ kind: "unavailable", citation, failure: toFailureInfo(error, PASSAGE_FALLBACK) });
        },
      );
    },
    [options.journeyId],
  );

  const close = useCallback((): void => {
    controller.current?.abort();
    controller.current = null;
    sequence.current += 1;
    setState({ kind: "idle" });
  }, []);

  return { state, open, close };
}
