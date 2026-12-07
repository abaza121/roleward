/**
 * The `Your notes` panel: the journey's private preparation text, read, written and rewritten.
 *
 * A note is private preparation, never evidence (LKRES §3, §8). This panel therefore derives
 * nothing from a note — no skill, no count, no judgement — and says so in words above the listing
 * and on every entry: the text a learner writes here is their own working, kept with the journey,
 * and no member of this file reads it as work. The listing is rendered in the order the server
 * published it, newest first, because a note carries no timestamp and the store's commit instant is
 * the order the contract states rather than a property the client can re-derive.
 *
 * **Three operations, one module.** `listJourneyNotes` reads, `createJourneyNote` writes and
 * `updateJourneyNote` rewrites at a version; the transport is `api/notebook.ts`, so this panel
 * carries no request shape of its own. The client never chooses a note identifier — a create names
 * none and the runtime mints one — and never invents a version: a rewrite asserts the version the
 * listing on screen publishes for that note, and a stale `409` is a typed outcome naming both
 * versions rather than an error to retry.
 *
 * **The listing is read when the learner asks.** Opening the notebook reads the notebook, the plan
 * and the pack; it does not also read the notes, so this panel starts with the disclaimer, the
 * no-delete sentence and one control that reads them. That keeps a private region from issuing a
 * request nobody asked for, and it is what makes the empty listing, the pending read and the
 * listing itself three distinguishable states rather than one region that fills in on its own.
 *
 * **A refused save keeps the draft.** A stale version leaves the text exactly as the learner typed
 * it, explains that the note moved on, names both versions, and offers one explicit reload of the
 * listing. Nothing is re-sent on this panel's own behalf: the send stays disabled until the reload,
 * so a second refusal for the same stale version is impossible.
 *
 * **No delete.** No published operation deletes a note, so no control here offers one; the panel
 * states that a note goes with its journey instead of drawing a button that could not work.
 */
import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { JSX } from "react";
import { ApiError } from "../../api/client";
import type { SessionView } from "../../api/client";
import { createJourneyNote, listJourneyNotes, updateJourneyNote } from "../../api/notebook";
import type { NotebookNoteList, NotebookNoteVersion } from "../../api/notebook";
import { privateQueryKey } from "../../api/queryKeys";
import { LoadingState } from "../../components/LoadingState";
import { PanelFailure } from "./PanelFailure";
import type { FailureInfo } from "./useNotebookSources";
import styles from "./NotebookPage.module.css";

/** Props of the `Your notes` panel. */
export type NotesPanelProps = {
  /** Journey whose private notes are read and written, from the caller's authorised scope. */
  readonly journeyId: string;
  /** The in-memory session view, or null when no session is presented. */
  readonly session: SessionView | null;
};

/**
 * The exact words that keep a note from being read as assessment evidence.
 *
 * Quoted by the region, by every entry and by this card's tests, so the sentence a reader sees and
 * the sentence a test proves cannot drift apart.
 */
export const EVIDENCE_DISCLAIMER = "Private preparation, never evidence.";

/** Sentence stating why no control deletes a note. */
const NO_DELETE_SENTENCE =
  "No note can be deleted here: no published operation deletes one, so a note goes with its " +
  "journey and leaves with it.";

/** Fixed sentence the listing failure shows before the server's own message. */
const READ_FALLBACK = "Your notes could not be read.";

/** Fixed sentence a failed save shows before the server's own message. */
const SAVE_FALLBACK = "Your note could not be saved.";

/** Sentence announced while a save is in flight. */
const SAVING_NOTICE = "Saving your note; the panel is waiting for the server.";

/** Sentence naming what the pending read is. */
const LOADING_NOTICE = "Reading your notes.";

/** One state of the notes listing this panel renders. */
type ListingState =
  | {
      /** No session was presented, so nothing may be read and nothing may be written. */
      readonly kind: "idle";
    }
  | {
      /** No read has been asked for yet, so the panel offers the one control that reads. */
      readonly kind: "unread";
    }
  | {
      /** The read is in flight; nothing about the journey's notes is known yet. */
      readonly kind: "loading";
    }
  | {
      /** The read answered with the journey's notes in the server's own order. */
      readonly kind: "ready";
      /** The versioned listing exactly as the route published it. */
      readonly listing: NotebookNoteList;
    }
  | {
      /** The read was refused; a retry may read it again. */
      readonly kind: "failed";
      /** What the failure reported. */
      readonly failure: FailureInfo;
    };

/** What the learner is editing: nothing, a new note, or one listed note's text. */
type Draft =
  | {
      /** No composer is open. */
      readonly kind: "closed";
    }
  | {
      /** A new note is being written; it names no identifier and asserts no version. */
      readonly kind: "create";
      /** The text as the learner typed it, never trimmed here. */
      readonly text: string;
    }
  | {
      /** One listed note is being rewritten in place, at the version the listing carries. */
      readonly kind: "edit";
      /** Identifier the listing published for that note. */
      readonly noteId: string;
      /** The text as the learner typed it, seeded from the stored note. */
      readonly text: string;
    };

/** One stale refusal, kept beside the draft it deliberately did not touch. */
type StaleSave = {
  /** Version the save asserted, as the failure reported it, or null without the detail. */
  readonly expectedVersion: number | null;
  /** Version the server holds, as the failure reported it, or null without the detail. */
  readonly actualVersion: number | null;
  /** The server's safe explanation, rendered as text and never as markup. */
  readonly message: string;
};

/** The closed composer state, shared by the open and close actions. */
const CLOSED_DRAFT: Draft = { kind: "closed" };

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
 * Reports whether a caught value is the one conflict the note rewrite route types.
 * @param error Value caught from a request, still unknown here.
 * @returns True for a `409` carrying `STALE_VERSION`, which is a version fact and not a failure.
 */
function isStaleSave(error: unknown): error is ApiError {
  return error instanceof ApiError && error.status === 409 && error.code === "STALE_VERSION";
}

/**
 * Reads one allowlisted version detail from a conflict, refusing anything that is not a version.
 * @param error The conflict the rewrite reported.
 * @param key Detail key the conflict carries.
 * @returns The reported version, or null when the failure carried no usable value.
 */
function detailVersion(error: ApiError, key: string): number | null {
  const value = error.details[key];
  if (typeof value !== "number" || !Number.isInteger(value) || value < 0) {
    return null;
  }
  return value;
}

/**
 * Renders the journey's private notes, their composer, their versions and their one reload.
 * @param props Journey the notes belong to and the in-memory session view of the page that holds it.
 * @returns The disclaimer, the announced states, the listing and the composer.
 */
export function NotesPanel({ journeyId, session }: NotesPanelProps): JSX.Element {
  const ownerId = session?.owner_id ?? null;
  const csrfToken = session?.csrf_token ?? null;

  // The listing belongs to one journey inside one owner's scope, so its cache key says both.
  const notesKey = useMemo(
    () => [...privateQueryKey(ownerId), "notes", journeyId],
    [ownerId, journeyId],
  );
  const [requested, setRequested] = useState(false);
  const read = useQuery({
    queryKey: notesKey,
    queryFn: () => listJourneyNotes(journeyId),
    // Nothing is read before the learner asks for it, and never without a session to scope it to.
    enabled: session !== null && requested,
  });

  const [draft, setDraft] = useState<Draft>(CLOSED_DRAFT);
  const [saving, setSaving] = useState(false);
  const [saveFailure, setSaveFailure] = useState<FailureInfo | null>(null);
  const [stale, setStale] = useState<StaleSave | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  // One save at a time, and no state write after unmount: the ref survives a render.
  const savingRef = useRef(false);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  let listing: ListingState;
  if (session === null) {
    listing = { kind: "idle" };
  } else if (!requested) {
    listing = { kind: "unread" };
  } else if (read.isSuccess) {
    listing = { kind: "ready", listing: read.data };
  } else if (read.isError) {
    listing = { kind: "failed", failure: failureInfo(read.error, READ_FALLBACK) };
  } else {
    listing = { kind: "loading" };
  }

  const notes: readonly NotebookNoteVersion[] =
    listing.kind === "ready" ? listing.listing.notes : [];
  const refetch = read.refetch;

  const readNotes = useCallback((): void => {
    setRequested(true);
  }, []);

  const retryRead = useCallback((): void => {
    setRequested(true);
    void refetch();
  }, [refetch]);

  // The version a rewrite asserts is the one the listing on screen publishes for that note: the
  // learner read it there, and a reload replaces it with the version the server now holds. Nothing
  // is invented, and a note the fresh listing no longer carries has no sendable version at all.
  const editingNote =
    draft.kind === "edit" ? notes.find((note) => note.id === draft.noteId) ?? null : null;
  const editingVersion = editingNote === null ? null : editingNote.version;
  const text = draft.kind === "closed" ? "" : draft.text;
  const canSave =
    session !== null &&
    draft.kind !== "closed" &&
    text.trim() !== "" &&
    !saving &&
    stale === null &&
    (draft.kind === "create" || editingVersion !== null);

  const startCreate = useCallback((): void => {
    setStale(null);
    setSaveFailure(null);
    setSaved(null);
    setDraft({ kind: "create", text: "" });
  }, []);

  const startEdit = useCallback((note: NotebookNoteVersion): void => {
    setStale(null);
    setSaveFailure(null);
    setSaved(null);
    setDraft({ kind: "edit", noteId: note.id, text: note.text });
  }, []);

  const closeDraft = useCallback((): void => {
    setDraft(CLOSED_DRAFT);
  }, []);

  const changeText = useCallback((next: string): void => {
    setDraft((current) => (current.kind === "closed" ? current : { ...current, text: next }));
  }, []);

  /**
   * Saves the draft: a create with no identifier and no version, or a rewrite at the read version.
   *
   * The body is built from the draft alone, so no member names an owner, a journey or a timestamp,
   * and a create carries neither an identifier nor an `expected_version`. A stale refusal keeps the
   * draft and stops this panel saving it again until the learner reloads the listing.
   */
  const save = (): void => {
    if (csrfToken === null || draft.kind === "closed" || savingRef.current || stale !== null) {
      return;
    }
    const body = draft.text;
    if (body.trim() === "") {
      return;
    }
    if (draft.kind === "edit" && editingVersion === null) {
      return;
    }
    savingRef.current = true;
    setSaving(true);
    setSaveFailure(null);
    setSaved(null);
    const settled = (note: NotebookNoteVersion): void => {
      savingRef.current = false;
      if (!mounted.current) {
        return;
      }
      setSaving(false);
      setSaved(`Your note was saved at version ${String(note.version)}.`);
      // The draft is spent only once the server stored it, and the listing is re-read because a
      // save publishes one note rather than the whole list.
      setDraft(CLOSED_DRAFT);
      void refetch();
    };
    const refused = (error: unknown): void => {
      savingRef.current = false;
      if (!mounted.current) {
        return;
      }
      setSaving(false);
      if (isStaleSave(error)) {
        setStale({
          expectedVersion: detailVersion(error, "expected_version"),
          actualVersion: detailVersion(error, "actual_version"),
          message: error.message,
        });
        return;
      }
      setSaveFailure(failureInfo(error, SAVE_FALLBACK));
    };
    if (draft.kind === "create") {
      createJourneyNote({
        journeyId,
        // A create names no identifier and asserts no version: the runtime mints both facts.
        body: { schema_version: 1, text: body },
        csrfToken,
      }).then(settled, refused);
      return;
    }
    const asserted = editingVersion;
    updateJourneyNote({
      journeyId,
      noteId: draft.noteId,
      // The rewrite repeats the complete note at the version the learner read.
      body: { schema_version: 1, text: body, expected_version: asserted },
      csrfToken,
    }).then((outcome) => {
      if (outcome.kind === "stale") {
        savingRef.current = false;
        if (mounted.current) {
          setSaving(false);
          setStale({
            expectedVersion: outcome.expectedVersion,
            actualVersion: outcome.actualVersion,
            message: outcome.message,
          });
        }
        return;
      }
      settled(outcome.note);
    }, refused);
  };

  /**
   * Re-reads the listing after a stale refusal, keeping the learner's draft exactly as they typed it.
   */
  const reloadListing = useCallback((): void => {
    setStale(null);
    setSaved(null);
    void refetch();
  }, [refetch]);

  return (
    <div
      aria-busy={saving}
      aria-label="Your notes panel"
      className={styles.notesPanel}
      role="group"
    >
      <p className={styles.notice}>
        <strong className={styles.notesBadge}>{EVIDENCE_DISCLAIMER}</strong> These notes are your own
        working, kept with this journey for your preparation. Nothing on this page reads a note as
        work you have done, and no note reaches the assessment record.
      </p>

      {listing.kind === "loading" ? <LoadingState label={LOADING_NOTICE} /> : null}
      {saving ? (
        <p className={styles.statusLine} role="status">
          {SAVING_NOTICE}
        </p>
      ) : null}
      {saved === null ? null : (
        <p className={styles.statusLine} role="status">
          {saved}
        </p>
      )}

      {listing.kind === "idle" ? (
        <p className={styles.notice} role="status">
          No session is presented, so this panel reads no note and writes no note. Sign in and open
          it again.
        </p>
      ) : null}

      {listing.kind === "unread" ? (
        <div className={styles.notesComposer}>
          <p className={styles.notice}>
            Reading your notes is one request, and nothing here reads one until you ask. Your own
            text comes back in the order the server stores it, newest first.
          </p>
          <button className={styles.button} onClick={readNotes} type="button">
            Read your notes
          </button>
        </div>
      ) : null}

      {listing.kind === "failed" ? (
        <PanelFailure
          failure={listing.failure}
          onRetry={retryRead}
          retryLabel="Read your notes again"
          title="Your notes could not be read"
        />
      ) : null}

      {/* An empty listing is its own state, with one clear action and no list drawn around it. */}
      {listing.kind === "ready" && notes.length === 0 && draft.kind === "closed" ? (
        <div className={styles.notesComposer}>
          <p className={styles.notice}>
            You have written no note for this journey yet, so the listing is empty. Your first note
            is your own preparation text, and it is never read as assessment evidence.
          </p>
          <button className={styles.button} onClick={startCreate} type="button">
            Write your first note
          </button>
        </div>
      ) : null}

      {/* The listing keeps the server's order — newest first — and re-sorts nothing. */}
      {notes.length === 0 ? null : (
        <ol className={styles.notesList}>
          {notes.map((note, index) => (
            <li className={styles.notesEntry} key={note.id} aria-label={`Note ${String(index + 1)}`}>
              <p className={styles.notesBadge}>{EVIDENCE_DISCLAIMER}</p>
              {draft.kind === "edit" && draft.noteId === note.id ? (
                <label className={styles.notesLabel}>
                  {`Your note ${String(index + 1)}, being edited`}
                  <textarea
                    className={styles.textarea}
                    disabled={saving}
                    onChange={(event) => changeText(event.target.value)}
                    rows={4}
                    value={draft.text}
                  />
                </label>
              ) : (
                <p className={styles.notesText}>{note.text}</p>
              )}
              <p className={styles.hint}>
                {`Stored at version ${String(note.version)}.`}
                {note.objective_id === null || note.objective_id === undefined
                  ? ""
                  : ` Written against ${note.objective_id}.`}
                {note.source_id === null || note.source_id === undefined
                  ? ""
                  : ` Attached to ${note.source_id}.`}
              </p>
              {draft.kind === "edit" && draft.noteId === note.id ? (
                <div className={styles.actions}>
                  <button
                    className={styles.button}
                    disabled={!canSave}
                    onClick={save}
                    type="button"
                  >
                    Save this note
                  </button>
                  <button
                    className={styles.button}
                    disabled={saving}
                    onClick={closeDraft}
                    type="button"
                  >
                    Cancel the edit
                  </button>
                </div>
              ) : (
                <button
                  className={styles.button}
                  disabled={saving || draft.kind !== "closed" || stale !== null}
                  onClick={() => startEdit(note)}
                  type="button"
                >
                  {`Edit note ${String(index + 1)}`}
                </button>
              )}
            </li>
          ))}
        </ol>
      )}

      {draft.kind === "create" ? (
        <div className={styles.notesComposer}>
          <label className={styles.notesLabel}>
            Your note
            <textarea
              className={styles.textarea}
              disabled={saving}
              onChange={(event) => changeText(event.target.value)}
              rows={4}
              value={draft.text}
            />
          </label>
          <div className={styles.actions}>
            <button className={styles.button} disabled={!canSave} onClick={save} type="button">
              Save the note
            </button>
            <button className={styles.button} disabled={saving} onClick={closeDraft} type="button">
              Cancel the note
            </button>
          </div>
          <p className={styles.hint}>
            A new note names no identifier: the server mints it. The note is stored exactly as you
            write it, and a note over the 8 KiB bound is refused rather than shortened.
          </p>
        </div>
      ) : null}

      {/* The one action that opens a note, offered only once the listing has been read. */}
      {notes.length > 0 && draft.kind === "closed" ? (
        <div className={styles.actions}>
          <button className={styles.button} onClick={startCreate} type="button">
            Write a note
          </button>
        </div>
      ) : null}

      {saveFailure === null ? null : (
        <PanelFailure
          failure={saveFailure}
          onRetry={saving || stale !== null ? undefined : save}
          retryLabel="Save your note again"
          title="Your note could not be saved"
        />
      )}

      {stale === null ? null : (
        <div className={styles.stale} role="alert">
          <p className={styles.statusLine}>
            The note moved on from the version this save asserted, so nothing was written. Your
            draft is kept.
          </p>
          <p className={styles.statusLine}>
            This save asserted version{" "}
            {stale.expectedVersion === null ? "not reported" : String(stale.expectedVersion)}. The
            server holds version{" "}
            {stale.actualVersion === null ? "not reported" : String(stale.actualVersion)}.
          </p>
          <p className={styles.statusLine}>{stale.message}</p>
          <p className={styles.statusLine}>
            This panel will not save this note again until you reload your notes.
          </p>
          <button className={styles.button} onClick={reloadListing} type="button">
            Reload your notes
          </button>
        </div>
      )}

      <p className={styles.hint}>{NO_DELETE_SENTENCE}</p>
    </div>
  );
}
