/**
 * The draft, previews, confirmation and selection revision behind `SourceUpload`.
 *
 * The hook owns three pieces of state that must survive a refusal: the learner's draft, the last
 * preview the server returned and the editor text seeded from it. A failed preview replaces only
 * the failure it announces; a failed confirmation keeps the handle, hash and text the learner was
 * reading, and a failed selection revision keeps both the source receipt and the learner's reason.
 * Nothing here resets the route, the sources panel or any conversation, and nothing reads browser
 * storage: the confirmation's replay keys live in one ref for the life of this flow.
 *
 * **Server authority.** The previews' text, hash, handle, locator and page locators are rendered
 * exactly as returned, and the receipt's identifier, visibility, kind, lineage and index are
 * rendered exactly as returned. This hook never mints a source identifier, computes a hash or
 * claims a deletion; the only identifiers it mints are the confirmation's rate-limit-free
 * `Idempotency-Key` values, which are the client's half of the route's documented replay contract.
 *
 * **One write at a time.** A ref guards every send as well as the pending flags, because two clicks
 * in one render tick would otherwise both pass the flag check. The notebook read is shared with
 * `SourcesPanel` through the same query key, so confirming a source or committing a selection
 * re-reads the one notebook both views display instead of creating a second copy of it.
 *
 * **The notebook selection is the only way a source becomes visible or excluded.** The notebook
 * read lists the snapshots the stored selection holds; a freshly confirmed source is not listed
 * until a revision names it. Both selection actions therefore build the complete revision through
 * `notebookSelection` at the version the read returned, adding the confirmed source's
 * server-issued identifier when the read does not list it yet. There is no delete route: exclusion
 * is the control, and the stored snapshot and its passages remain.
 */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError } from "../../api/client";
import type { SessionView } from "../../api/client";
import {
  commitNotebookSelection,
  confirmNotebookSource,
  previewNotebookPdfSource,
  previewNotebookTextSource,
  previewNotebookUrlSource,
  readNotebook,
} from "../../api/notebook";
import type {
  NotebookDocument,
  NotebookPreview,
  NotebookSourceReceipt,
  SelectionOutcome,
} from "../../api/notebook";
import { privateQueryKey } from "../../api/queryKeys";
import { EMPTY_DRAFT, selectionBody, summarise, withPick } from "./notebookSelection";
import type { SelectionChoice, SelectionSummary } from "./notebookSelection";
import {
  confirmationBody,
  confirmationSignature,
  editedPreviewBody,
  EMPTY_SOURCE_UPLOAD_DRAFT,
  notePreviewBody,
  pdfPreviewQuery,
  previewFreshness,
  urlPreviewBody,
} from "./sourceUploadDraft";
import type {
  PreviewFreshness,
  SourceUploadDraft,
  SourceUploadMode,
} from "./sourceUploadDraft";
import type { FailureInfo, NotebookReadState } from "./useNotebookSources";

/** One state of the notebook selection revision this flow sends after a confirmation. */
export type SourceSelectionState =
  | {
      /** No revision has been sent from this flow yet. */
      readonly kind: "idle";
    }
  | SelectionOutcome
  | {
      /** The revision was refused for a reason other than a stale version. */
      readonly kind: "failed";
      /** What the failure reported. */
      readonly failure: FailureInfo;
    };

/** Options the host page supplies to the hook. */
export type UseSourceUploadOptions = {
  /** Journey the previews and the confirmation are scoped to, from the caller's authorised read. */
  readonly journeyId: string;
  /** The in-memory session view, or null when no session is presented. */
  readonly session: SessionView | null;
};

/** Everything `SourceUpload` needs to render and to act. */
export type SourceUploadModel = {
  /** The shared notebook read: idle without a session, loading, ready or refused. */
  readonly notebook: NotebookReadState;
  /** True while the shared notebook read is re-reading a committed change. */
  readonly notebookRefreshing: boolean;
  /** The learner's typed draft, preserved across every refusal. */
  readonly draft: SourceUploadDraft;
  /** The last preview the server returned, or null when none is on screen. */
  readonly preview: NotebookPreview | null;
  /** The editable text seeded from the last preview; the bytes a confirmation would store. */
  readonly previewText: string;
  /** Whether the editor still holds the previewed text, or null when no preview is on screen. */
  readonly freshness: PreviewFreshness | null;
  /** True while a preview is in flight. */
  readonly previewing: boolean;
  /** The last preview failure, kept beside the preview it did not replace; null when none. */
  readonly previewFailure: FailureInfo | null;
  /** True while a confirmation is in flight. */
  readonly confirming: boolean;
  /** The last confirmation failure, kept beside the preview it did not replace; null when none. */
  readonly confirmFailure: FailureInfo | null;
  /** The committed source the server described, or null before a confirmation succeeds. */
  readonly receipt: NotebookSourceReceipt | null;
  /** The state of the selection revision that followed a confirmation. */
  readonly selection: SourceSelectionState;
  /** The stored notebook choice for the confirmed source, or null when the read does not list it. */
  readonly listedChoice: SelectionChoice | null;
  /** The learner's own reason for the selection revision. */
  readonly reason: string;
  /** True while any request this flow sent is in flight. */
  readonly busy: boolean;
  /** Sentence announcing what is in flight, or null when nothing is. */
  readonly pendingNotice: string | null;
  /** Switches entry point; a preview belongs to the kind that produced it and is cleared. */
  readonly setMode: (mode: SourceUploadMode) => void;
  /** Replaces the source details the learner typed, keeping every other member. */
  readonly update: (patch: Partial<Omit<SourceUploadDraft, "mode">>) => void;
  /** Replaces the editor text without replacing the preview it came from. */
  readonly setPreviewText: (text: string) => void;
  /** Records the learner's own reason for the selection revision. */
  readonly setReason: (reason: string) => void;
  /** Previews the pasted note the draft names. */
  readonly previewNote: () => void;
  /** Previews the public page the draft names. */
  readonly previewUrl: () => void;
  /** Previews the PDF document the learner selected. */
  readonly previewPdf: () => void;
  /** Previews the editor text as a second text preview of the same document. */
  readonly previewEdit: () => void;
  /** Confirms the preview whose text is on screen. */
  readonly confirm: () => void;
  /** Discards the preview and returns to the details form, keeping every typed value. */
  readonly changeDetails: () => void;
  /** Includes or excludes the confirmed source in one notebook selection revision. */
  readonly chooseSource: (choice: SelectionChoice) => void;
  /** Re-reads the notebook after a stale revision, keeping the learner's reason. */
  readonly reloadNotebook: () => void;
  /** Re-reads the notebook after a failed read. */
  readonly retryRead: () => void;
  /** Starts another upload after a committed source, keeping the typed details. */
  readonly startOver: () => void;
};

/** Sentence announced while a preview is in flight. */
const PREVIEWING_NOTICE = "Previewing the source; nothing is stored until you confirm.";

/** Sentence announced while a confirmation is in flight. */
const CONFIRMING_NOTICE = "Confirming the preview and storing the private source.";

/** Sentence announced while a selection revision is in flight. */
const SELECTING_NOTICE = "Committing the notebook selection; the flow is waiting for the server.";

/** Fixed sentence a failed preview shows before the server's own message. */
const PREVIEW_FALLBACK = "The source could not be previewed.";

/** Fixed sentence a failed confirmation shows before the server's own message. */
const CONFIRM_FALLBACK = "The previewed source could not be confirmed.";

/** Fixed sentence a failed selection revision shows before the server's own message. */
const SELECTION_FALLBACK = "The notebook selection could not be committed.";

/**
 * Turns one caught failure into the fact this flow renders.
 * @param error Value caught from a request, still unknown until narrowed here.
 * @param fallback Sentence this module wrote for the request that failed.
 * @returns The typed code, a safe sentence and whether another attempt may succeed.
 */
function failureOf(error: unknown, fallback: string): FailureInfo {
  if (error instanceof ApiError) {
    return { code: error.code, message: error.message, retryable: error.retryable };
  }
  return { code: null, message: fallback, retryable: true };
}

/**
 * Completes a selection summary with the confirmed source when the read does not list it yet.
 *
 * The notebook read lists only the snapshots the stored selection holds, so a source confirmed in
 * this flow is absent from it until a revision names it. Its server-issued identifier and the
 * learner's choice are therefore added to the complete selection the revision sends; a source the
 * read already lists keeps the choice {@link summarise} gave it.
 * @param summary The revision built from the listed sources and the learner's pick.
 * @param sourceId The confirmed source's server-issued identifier.
 * @param choice The state the learner chose for it.
 * @returns The complete summary, with the confirmed source in exactly one list.
 */
function withConfirmedChoice(
  summary: SelectionSummary,
  sourceId: string,
  choice: SelectionChoice,
): SelectionSummary {
  if (summary.entries.some((entry) => entry.snapshotId === sourceId)) {
    return summary;
  }
  return {
    entries: [...summary.entries, { snapshotId: sourceId, choice }],
    selected: choice === "selected" ? [...summary.selected, sourceId] : summary.selected,
    excluded: choice === "excluded" ? [...summary.excluded, sourceId] : summary.excluded,
    unrecorded: summary.unrecorded.filter((identifier) => identifier !== sourceId),
    changed: true,
  };
}

/**
 * Reads the stored selection state of one source the notebook read lists.
 * @param document The notebook read, or null when it has not succeeded.
 * @param sourceId The confirmed source's server-issued identifier.
 * @returns The stored choice, or null when the read does not list that source.
 */
function listedChoiceOf(
  document: NotebookDocument | null,
  sourceId: string | null,
): SelectionChoice | null {
  if (document === null || sourceId === null) {
    return null;
  }
  const listed = document.sources.find((source) => source.snapshot.id === sourceId);
  if (listed === undefined) {
    return null;
  }
  // The contract answers one of the two states; a view that names neither is still handled, so an
  // unrecorded source is not presented as excluded.
  if (listed.selected) {
    return "selected";
  }
  if (listed.excluded) {
    return "excluded";
  }
  return null;
}

/**
 * Holds the source draft, the previews and the two writes that follow one confirmation.
 * @param options Journey to scope the requests to and the session view the host page holds.
 * @returns The read state, the draft, the previews, the receipt and every action the flow offers.
 */
export function useSourceUpload(options: UseSourceUploadOptions): SourceUploadModel {
  const { journeyId, session } = options;
  const ownerId = session?.owner_id ?? null;
  const csrfToken = session?.csrf_token ?? null;
  const queryClient = useQueryClient();

  // This key is deliberately the one `useNotebookSources` uses: the upload flow and the sources
  // panel must read and refresh one notebook, not two copies of it.
  const notebookKey = useMemo(
    () => [...privateQueryKey(ownerId), "notebook", journeyId],
    [ownerId, journeyId],
  );
  const read = useQuery({
    queryKey: notebookKey,
    queryFn: () => readNotebook(journeyId),
    enabled: session !== null,
  });

  const [draft, setDraft] = useState<SourceUploadDraft>({
    ...EMPTY_SOURCE_UPLOAD_DRAFT,
  });
  const [preview, setPreview] = useState<NotebookPreview | null>(null);
  const [previewText, setPreviewTextState] = useState("");
  const [previewing, setPreviewing] = useState(false);
  const [previewFailure, setPreviewFailure] = useState<FailureInfo | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [confirmFailure, setConfirmFailure] = useState<FailureInfo | null>(null);
  const [receipt, setReceipt] = useState<NotebookSourceReceipt | null>(null);
  const [selection, setSelection] = useState<SourceSelectionState>({ kind: "idle" });
  const [committing, setCommitting] = useState(false);
  const [reason, setReason] = useState("");

  // One write at a time across all four requests; the ref survives renders, the flags do not.
  const inFlight = useRef(false);
  // Replay keys are keyed by the preview they confirm and never leave this component's memory.
  const replayKeys = useRef(new Map<string, string>());
  const mounted = useRef(true);

  // The flag is set again on mount, so the development double-mount cannot leave it stuck false.
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // The idle state is reachable only without a session, where the flow renders its own notice; a
  // pending query with a session is the loading state a screen reader announces.
  let notebook: NotebookReadState;
  if (session === null) {
    notebook = { kind: "idle" };
  } else if (read.isSuccess) {
    notebook = { kind: "ready", document: read.data };
  } else if (read.isError) {
    notebook = { kind: "failed", failure: failureOf(read.error, "The notebook could not be read.") };
  } else {
    notebook = { kind: "loading" };
  }

  const document = notebook.kind === "ready" ? notebook.document : null;
  const freshness = preview === null ? null : previewFreshness(preview, previewText);
  const listedChoice = listedChoiceOf(document, receipt?.source_id ?? null);
  const busy = previewing || confirming || committing;
  const pendingNotice = previewing
    ? PREVIEWING_NOTICE
    : confirming
      ? CONFIRMING_NOTICE
      : committing
        ? SELECTING_NOTICE
        : null;

  const setMode = useCallback((mode: SourceUploadMode): void => {
    setDraft((current) => ({ ...current, mode }));
    // A preview belongs to the entry point that produced it; the typed details stay untouched.
    setPreview(null);
    setPreviewTextState("");
    setPreviewFailure(null);
    setConfirmFailure(null);
  }, []);

  const update = useCallback((patch: Partial<Omit<SourceUploadDraft, "mode">>): void => {
    setDraft((current) => ({ ...current, ...patch }));
  }, []);

  const setPreviewText = useCallback((text: string): void => {
    setPreviewTextState(text);
  }, []);

  /**
   * Sends one preview and adopts it only when the server answers.
   *
   * A refusal leaves the previous preview, the editor text and every typed detail exactly on
   * screen: only the announced failure is new, which is what lets the learner correct what the
   * server refused instead of retyping it from an empty form.
   * @param send Builds and sends the preview request whose document should replace the editor.
   * @returns Nothing; the preview is rendered on the next pass.
   */
  const sendPreview = useCallback(
    (send: () => Promise<NotebookPreview>): void => {
      if (csrfToken === null || inFlight.current) {
        return;
      }
      inFlight.current = true;
      setPreviewing(true);
      setPreviewFailure(null);
      send().then(
        (documentOrNull) => {
          inFlight.current = false;
          if (!mounted.current) {
            return;
          }
          setPreviewing(false);
          // The editor is seeded with the server's normalised text, so what the learner confirms
          // is exactly the bytes the response said would be stored.
          setPreview(documentOrNull);
          setPreviewTextState(documentOrNull.text);
          setConfirmFailure(null);
        },
        (error: unknown) => {
          inFlight.current = false;
          if (!mounted.current) {
            return;
          }
          setPreviewing(false);
          setPreviewFailure(failureOf(error, PREVIEW_FALLBACK));
        },
      );
    },
    [csrfToken],
  );

  const previewNote = useCallback((): void => {
    if (csrfToken === null) {
      return;
    }
    sendPreview(() =>
      previewNotebookTextSource({
        journeyId,
        body: notePreviewBody(draft),
        csrfToken,
      }),
    );
  }, [csrfToken, draft, journeyId, sendPreview]);

  const previewUrl = useCallback((): void => {
    if (csrfToken === null) {
      return;
    }
    sendPreview(() =>
      previewNotebookUrlSource({
        journeyId,
        body: urlPreviewBody(draft),
        csrfToken,
      }),
    );
  }, [csrfToken, draft, journeyId, sendPreview]);

  const previewPdf = useCallback((): void => {
    // No document means nothing to send: the file is chosen in the details form, and the route's
    // media type is the document itself, so a request without bytes would only be refused there.
    const file = draft.pdfFile;
    if (csrfToken === null || file === null) {
      return;
    }
    sendPreview(() =>
      previewNotebookPdfSource({
        journeyId,
        file,
        query: pdfPreviewQuery(draft),
        csrfToken,
      }),
    );
  }, [csrfToken, draft, journeyId, sendPreview]);

  const previewEdit = useCallback((): void => {
    if (csrfToken === null || preview === null) {
      return;
    }
    // The edit is a second text preview of the same document: the preview's metadata and locator
    // travel with it, so the new handle describes the document the confirmation will state.
    sendPreview(() =>
      previewNotebookTextSource({
        journeyId,
        body: editedPreviewBody(preview, previewText),
        csrfToken,
      }),
    );
  }, [csrfToken, preview, previewText, journeyId, sendPreview]);

  /**
   * Confirms the preview whose text is on screen, presenting one replay key per preview.
   *
   * The key is remembered by the preview handle and hash, so a retry of the same commit replays
   * the receipt instead of storing a second source; a re-preview returns a new handle and mints a
   * new key. A refusal keeps the preview so the learner may retry exactly what they saw.
   * @returns Nothing; the receipt is rendered on the next pass.
   */
  const confirm = useCallback((): void => {
    if (csrfToken === null || preview === null || inFlight.current) {
      return;
    }
    // Only a fresh preview may be confirmed: an edited editor belongs to a handle the learner has
    // not seen yet, and confirming it would store bytes that were never previewed.
    if (previewFreshness(preview, previewText) !== "fresh") {
      return;
    }
    const signature = confirmationSignature(preview);
    const remembered = replayKeys.current.get(signature);
    const replayKey = remembered ?? crypto.randomUUID();
    if (remembered === undefined) {
      replayKeys.current.set(signature, replayKey);
    }
    inFlight.current = true;
    setConfirming(true);
    setConfirmFailure(null);
    confirmNotebookSource({
      journeyId,
      body: confirmationBody(preview),
      csrfToken,
      idempotencyKey: replayKey,
    }).then(
      (committed) => {
        inFlight.current = false;
        if (!mounted.current) {
          return;
        }
        setConfirming(false);
        setReceipt(committed);
        // The receipt is metadata, hash and lineage only; the previewed text leaves the screen with
        // the preview, so a committed source is never presented as editable again.
        setPreview(null);
        setPreviewTextState("");
        // The notebook read now needs the source a fresh revision can name, and the sources panel
        // shares that read, so one re-read serves the upload flow and the panel together.
        void queryClient.invalidateQueries({ queryKey: notebookKey });
      },
      (error: unknown) => {
        inFlight.current = false;
        if (!mounted.current) {
          return;
        }
        setConfirming(false);
        setConfirmFailure(failureOf(error, CONFIRM_FALLBACK));
      },
    );
  }, [csrfToken, preview, previewText, journeyId, queryClient, notebookKey]);

  /**
   * Includes or excludes the confirmed source in one complete notebook selection revision.
   *
   * The revision is built by `notebookSelection` at the version the shared read returned. The
   * confirmed source is added from its receipt identifier when the read does not list it yet, and
   * a stale refusal keeps the receipt and the learner's reason until they reload the read.
   * @param choice The state the learner chose for the confirmed source.
   * @returns Nothing; the outcome is rendered on the next pass.
   */
  const chooseSource = useCallback(
    (choice: SelectionChoice): void => {
      if (
        receipt === null ||
        document === null ||
        csrfToken === null ||
        inFlight.current ||
        selection.kind === "stale" ||
        reason.trim() === ""
      ) {
        return;
      }
      const picked = withPick(EMPTY_DRAFT, receipt.source_id, choice);
      const summary = withConfirmedChoice(
        summarise(document.sources, document.notebook, picked),
        receipt.source_id,
        choice,
      );
      // A revision that changes nothing is refused by the route, so an unchanged selection is not
      // sent; the panel disables the control that would produce one.
      if (!summary.changed) {
        return;
      }
      const body = selectionBody(summary, document.notebook, document.version, reason);
      inFlight.current = true;
      setCommitting(true);
      setSelection({ kind: "idle" });
      commitNotebookSelection({ journeyId, body, csrfToken }).then(
        (outcome) => {
          inFlight.current = false;
          if (!mounted.current) {
            return;
          }
          setCommitting(false);
          setSelection(outcome);
          if (outcome.kind === "committed") {
            // The reason is spent and the read is now out of date; both the upload flow and the
            // sources panel follow the same re-read.
            setReason("");
            void queryClient.invalidateQueries({ queryKey: notebookKey });
          }
        },
        (error: unknown) => {
          inFlight.current = false;
          if (!mounted.current) {
            return;
          }
          setCommitting(false);
          // The receipt and the reason survive so the learner can act once the failure is read.
          setSelection({ kind: "failed", failure: failureOf(error, SELECTION_FALLBACK) });
        },
      );
    },
    [receipt, document, csrfToken, selection, reason, journeyId, queryClient, notebookKey],
  );

  const setReasonValue = useCallback((next: string): void => {
    setReason(next);
  }, []);

  const changeDetails = useCallback((): void => {
    // Deliberate, not a failure reset: the typed draft stays and a fresh preview will re-state it.
    setPreview(null);
    setPreviewTextState("");
    setPreviewFailure(null);
    setConfirmFailure(null);
  }, []);

  const refetch = read.refetch;

  const reloadNotebook = useCallback((): void => {
    // The stale notice is answered by a fresh read; the reason and the receipt stay untouched.
    setSelection({ kind: "idle" });
    void refetch();
  }, [refetch]);

  const retryRead = useCallback((): void => {
    void refetch();
  }, [refetch]);

  const startOver = useCallback((): void => {
    // A committed source is finished work. This explicit action returns the form with every typed
    // detail still in place; nothing is cleared by a refusal anywhere in this flow.
    setPreview(null);
    setPreviewTextState("");
    setPreviewFailure(null);
    setConfirmFailure(null);
    setReceipt(null);
    setSelection({ kind: "idle" });
    setReason("");
    replayKeys.current.clear();
  }, []);

  return {
    notebook,
    notebookRefreshing: read.isFetching,
    draft,
    preview,
    previewText,
    freshness,
    previewing,
    previewFailure,
    confirming,
    confirmFailure,
    receipt,
    selection,
    listedChoice,
    reason,
    busy,
    pendingNotice,
    setMode,
    update,
    setPreviewText,
    setReason: setReasonValue,
    previewNote,
    previewUrl,
    previewPdf,
    previewEdit,
    confirm,
    changeDetails,
    chooseSource,
    reloadNotebook,
    retryRead,
    startOver,
  };
}
