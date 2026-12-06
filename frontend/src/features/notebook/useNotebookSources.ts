/**
 * The data and draft state behind `SourcesPanel`, and the four actions it offers.
 *
 * The hook owns exactly two resources: the journey's notebook read, and the pack this panel
 * prepared for its objective. It holds the learner's uncommitted draft selection beside the read,
 * so a refusal — a stale version, a missing session, a server error — never discards a choice the
 * learner made. It keeps no conversation state and touches nothing else: no other query key is
 * written, invalidated or reset, and the pack the runtime published is only ever replaced by a
 * later success, never cleared by a failure.
 *
 * **Nothing here decides a pack's state.** `PackState` stores the preparation exactly as the
 * runtime returned it; a failure is held in `prepareFailure` beside the pack that is still on
 * screen, which is what leaves the displayed pack untouched when a retry fails. The panel renders
 * the status, coverage, reasons and error states it was given.
 *
 * **One send at a time.** Both writes are guarded by a ref as well as by the `preparing` and
 * `committing` flags, because two clicks in one render tick would otherwise both pass the flag
 * check. A stale refusal additionally disables the send until the learner presses the explicit
 * reload: the version the draft was built against is no longer truthful, so re-sending it would
 * only produce the same refusal.
 */
import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  commitNotebookSelection,
  prepareSourcePack,
  readNotebook,
} from "../../api/notebook";
import type {
  NotebookDocument,
  PackPrepareBody,
  PackPreparation,
  SelectionOutcome,
} from "../../api/notebook";
import { ApiError } from "../../api/client";
import type { ApiErrorCode, SessionView } from "../../api/client";
import { privateQueryKey } from "../../api/queryKeys";
import { EMPTY_DRAFT, selectionBody, summarise, withPick, withReason } from "./notebookSelection";
import type { SelectionChoice, SelectionDraft, SelectionSummary } from "./notebookSelection";

/** What one failed request reported: its typed code, a safe sentence and whether it may pass later. */
export type FailureInfo = {
  /** Closed error code the failure reported, or null when the request never reached the server. */
  readonly code: ApiErrorCode | null;
  /** The server's own safe message, or the sentence this hook wrote for a unreachable request. */
  readonly message: string;
  /** Whether the server said the same request may succeed later. */
  readonly retryable: boolean;
};

/** One state of the notebook read this panel renders. */
export type NotebookReadState =
  | {
      /** No session was presented, so no read was attempted and the panel shows its notice. */
      readonly kind: "idle";
    }
  | {
      /** The read is in flight; nothing about the notebook is known yet. */
      readonly kind: "loading";
    }
  | {
      /** The read answered with the stored notebook, its version and its listed sources. */
      readonly kind: "ready";
      /** The notebook document exactly as the route returned it. */
      readonly document: NotebookDocument;
    }
  | {
      /** The read was refused; a retry may re-read it. */
      readonly kind: "failed";
      /** What the failure reported. */
      readonly failure: FailureInfo;
    };

/** One state of the pack this view prepared; the initial state carries no pack at all. */
export type PackState =
  | {
      /** No preparation has succeeded in this view, so no pack is displayed. */
      readonly kind: "idle";
    }
  | {
      /** The runtime returned a pack, with its sources, the research run and the search mode. */
      readonly kind: "prepared";
      /** The preparation exactly as the route returned it. */
      readonly preparation: PackPreparation;
    };

/** One state of the selection commit: nothing sent yet, a typed outcome, or a refusal. */
export type CommitState =
  | {
      /** No selection has been sent from this view yet. */
      readonly kind: "idle";
    }
  | SelectionOutcome
  | {
      /** The revision was refused for a reason other than a stale version. */
      readonly kind: "failed";
      /** What the failure reported. */
      readonly failure: FailureInfo;
    };

/** Options the panel supplies to the hook. */
export type UseNotebookSourcesOptions = {
  /** Journey the panel reads and writes; it comes from the caller's authorised scope. */
  readonly journeyId: string;
  /** Activity whose pack is prepared; it comes from the caller's authorised plan. */
  readonly activityId: string;
  /** Objective the pack is prepared for, as the plan published it. */
  readonly objectiveId: string;
  /** The in-memory session view, or null when no session is presented. */
  readonly session: SessionView | null;
};

/** Everything the panel needs to render and to act. */
export type NotebookSourcesModel = {
  /** The notebook read: idle without a session, loading, ready or refused. */
  readonly notebook: NotebookReadState;
  /** The pack this view prepared, or the idle state before the first success. */
  readonly pack: PackState;
  /** The last preparation's failure, kept beside the pack it did not replace; null when none. */
  readonly prepareFailure: FailureInfo | null;
  /** The selection commit's state. */
  readonly commit: CommitState;
  /** True while a request this panel sent is in flight. */
  readonly busy: boolean;
  /** Sentence announcing what is in flight, or null when nothing is. */
  readonly pendingNotice: string | null;
  /** The learner's uncommitted edit. */
  readonly draft: SelectionDraft;
  /** The selection a revision would now send, or null before the read succeeds. */
  readonly summary: SelectionSummary | null;
  /** Chooses one state for one listed snapshot, keeping the rest of the draft. */
  readonly pick: (snapshotId: string, choice: SelectionChoice) => void;
  /** Records the learner's own reason for the change. */
  readonly setReason: (reason: string) => void;
  /** Prepares the pack as a resume: the runtime reuses an adequate pack when it has one. */
  readonly prepare: () => void;
  /**
   * Starts a new research run for the objective, skipping the runtime's pack reuse.
   *
   * This is the panel's explicit research action; the plain `prepare` never sends the flag.
   */
  readonly researchAgain: () => void;
  /** Sends the draft selection at the version the read returned. */
  readonly commitSelection: () => void;
  /** Re-reads the notebook after a stale refusal, keeping the learner's draft. */
  readonly reloadNotebook: () => void;
  /** Re-reads the notebook after a failed read. */
  readonly retryRead: () => void;
};

/** Which preparation this panel sends: a plain resume, or an explicit research request. */
type PreparationIntent = "resume" | "research_again";

/** Sentence announced while a preparation is in flight. */
const PREPARING_NOTICE = "Preparing the source pack; the panel is waiting for the runtime.";

/** Sentence announced while a selection revision is in flight. */
const COMMITTING_NOTICE = "Committing the notebook selection; the panel is waiting for the server.";

/** Fixed sentence the read failure shows before the server's own message. */
const READ_FALLBACK = "The notebook could not be read.";

/** Fixed sentence a failed preparation shows before the server's own message. */
const PREPARE_FALLBACK = "The source pack could not be prepared.";

/** Fixed sentence a failed revision shows before the server's own message. */
const COMMIT_FALLBACK = "The notebook selection could not be committed.";

/**
 * Turns one caught failure into the fact this panel renders.
 * @param error Value caught from a request, still unknown until narrowed here.
 * @param fallback Sentence this module wrote for the request that failed.
 * @returns The typed code, a safe sentence and whether another attempt may succeed.
 */
function failureInfo(error: unknown, fallback: string): FailureInfo {
  if (error instanceof ApiError) {
    return { code: error.code, message: error.message, retryable: error.retryable };
  }
  return { code: null, message: fallback, retryable: true };
}

/**
 * Reads the notebook and holds the pack, the draft and the two writes this panel performs.
 * @param options Journey, activity, objective and the session view the panel was given.
 * @returns The read state, the pack, the draft, the pending flags and the four actions.
 */
export function useNotebookSources(options: UseNotebookSourcesOptions): NotebookSourcesModel {
  const { journeyId, activityId, objectiveId, session } = options;
  const ownerId = session?.owner_id ?? null;
  const csrfToken = session?.csrf_token ?? null;

  const notebookKey = useMemo(
    () => [...privateQueryKey(ownerId), "notebook", journeyId],
    [ownerId, journeyId],
  );
  const read = useQuery({
    queryKey: notebookKey,
    queryFn: () => readNotebook(journeyId),
    enabled: session !== null,
  });

  const [pack, setPack] = useState<PackState>({ kind: "idle" });
  const [prepareFailure, setPrepareFailure] = useState<FailureInfo | null>(null);
  const [preparing, setPreparing] = useState(false);
  const [commit, setCommit] = useState<CommitState>({ kind: "idle" });
  const [committing, setCommitting] = useState(false);
  const [draft, setDraft] = useState<SelectionDraft>(EMPTY_DRAFT);

  // One write at a time, and no write after unmount: the refs survive a render, the flags do not.
  const preparingRef = useRef(false);
  const committingRef = useRef(false);
  const mounted = useRef(true);

  // The flag is set again on mount, so the development double-mount cannot leave it stuck false.
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // The idle state is reachable only without a session, where the panel renders its own notice; a
  // pending query with a session is the loading state a screen reader announces.
  let notebook: NotebookReadState;
  if (session === null) {
    notebook = { kind: "idle" };
  } else if (read.isSuccess) {
    notebook = { kind: "ready", document: read.data };
  } else if (read.isError) {
    notebook = { kind: "failed", failure: failureInfo(read.error, READ_FALLBACK) };
  } else {
    notebook = { kind: "loading" };
  }

  const document = notebook.kind === "ready" ? notebook.document : null;
  const summary =
    document === null ? null : summarise(document.sources, document.notebook, draft);

  const startPreparation = useCallback(
    (intent: PreparationIntent): void => {
      if (document === null || csrfToken === null || preparingRef.current) {
        return;
      }
      // The plan pin is the notebook's own, and the objective is the one the caller says this panel
      // serves; the request names no owner, journey, activity, budget or model instruction.
      const body: PackPrepareBody = {
        schema_version: 1,
        plan_id: document.notebook.plan_id,
        plan_version: document.notebook.plan_version,
        objective_id: objectiveId,
      };
      preparingRef.current = true;
      setPreparing(true);
      setPrepareFailure(null);
      prepareSourcePack({
        journeyId,
        activityId,
        body,
        // The transport adds the member only for the research intent; a resume omits it.
        researchAgain: intent === "research_again",
        csrfToken,
      }).then(
        (preparation) => {
          // The flag is released either way; only the state write waits for the mounted check.
          preparingRef.current = false;
          if (mounted.current) {
            setPreparing(false);
            setPack({ kind: "prepared", preparation });
          }
        },
        (error: unknown) => {
          preparingRef.current = false;
          if (mounted.current) {
            setPreparing(false);
            // The displayed pack is deliberately untouched: a failed retry keeps what the learner
            // was reading, and the failure is announced beside it.
            setPrepareFailure(failureInfo(error, PREPARE_FALLBACK));
          }
        },
      );
    },
    [document, csrfToken, journeyId, activityId, objectiveId],
  );

  const prepare = useCallback((): void => {
    startPreparation("resume");
  }, [startPreparation]);

  const researchAgain = useCallback((): void => {
    startPreparation("research_again");
  }, [startPreparation]);

  const refetch = read.refetch;

  const commitSelection = useCallback((): void => {
    if (document === null || csrfToken === null || committingRef.current) {
      return;
    }
    // A stale refusal is answered by the learner's explicit reload, never by this send again.
    if (commit.kind === "stale") {
      return;
    }
    const candidate = summarise(document.sources, document.notebook, draft);
    if (!candidate.changed || candidate.unrecorded.length > 0 || draft.reason.trim() === "") {
      return;
    }
    const body = selectionBody(candidate, document.notebook, document.version, draft.reason);
    committingRef.current = true;
    setCommitting(true);
    setCommit({ kind: "idle" });
    commitNotebookSelection({ journeyId, body, csrfToken }).then(
      (outcome) => {
        committingRef.current = false;
        if (!mounted.current) {
          return;
        }
        setCommitting(false);
        setCommit(outcome);
        if (outcome.kind === "committed") {
          // The committed response carries no source views, so the read is repeated to show the
          // record's new selection. The draft is spent, and nothing else in the view is reset.
          setDraft(EMPTY_DRAFT);
          void refetch();
        }
      },
      (error: unknown) => {
        committingRef.current = false;
        if (!mounted.current) {
          return;
        }
        setCommitting(false);
        // The draft survives a ordinary refusal, so the learner keeps what they chose.
        setCommit({ kind: "failed", failure: failureInfo(error, COMMIT_FALLBACK) });
      },
    );
  }, [document, csrfToken, commit, draft, journeyId, refetch]);

  const pick = useCallback((snapshotId: string, choice: SelectionChoice): void => {
    setDraft((current) => withPick(current, snapshotId, choice));
  }, []);

  const setReason = useCallback((reason: string): void => {
    setDraft((current) => withReason(current, reason));
  }, []);

  const reloadNotebook = useCallback((): void => {
    // The stale notice is answered by the fresh read; the draft is left exactly as the learner set
    // it, so their choice outlives the version the server moved on from.
    setCommit({ kind: "idle" });
    void refetch();
  }, [refetch]);

  const retryRead = useCallback((): void => {
    void refetch();
  }, [refetch]);

  const busy = preparing || committing;
  const pendingNotice = preparing
    ? PREPARING_NOTICE
    : committing
      ? COMMITTING_NOTICE
      : null;

  return {
    notebook,
    pack,
    prepareFailure,
    commit,
    busy,
    pendingNotice,
    draft,
    summary,
    pick,
    setReason,
    prepare,
    researchAgain,
    commitSelection,
    reloadNotebook,
    retryRead,
  };
}
