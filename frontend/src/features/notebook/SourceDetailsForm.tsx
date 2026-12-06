import { useId } from "react";
import type { JSX } from "react";
import type { SourceUploadDraft } from "./sourceUploadDraft";
import styles from "./SourceUpload.module.css";

/** Props of the private-source details form. */
export type SourceDetailsFormProps = {
  /** The learner's typed source details. */
  readonly draft: SourceUploadDraft;
  /** True while a preview or confirmation is in flight, which disables the controls. */
  readonly busy: boolean;
  /** Replaces the typed details without touching the entry point. */
  readonly onUpdate: (patch: Partial<Omit<SourceUploadDraft, "mode">>) => void;
  /** Asks the server to preview the pasted note. */
  readonly onPreviewNote: () => void;
  /** Asks the server to preview the public page. */
  readonly onPreviewUrl: () => void;
};

/**
 * Renders the labelled fields one private source is described with, and the preview action.
 *
 * No field is marked required and nothing is pre-validated here. The preview route owns the
 * blank-value, length and content rules, so a malformed pasted value or an over-long body reaches
 * the server and its published refusal code is announced instead of being replaced by a client
 * guess. The form submits with Enter as well as with the button, and every field is a native
 * labelled control.
 * @param props The draft, the busy flag, the field callback and the two preview actions.
 * @returns The details form for the entry point the draft names.
 */
export function SourceDetailsForm({
  draft,
  busy,
  onUpdate,
  onPreviewNote,
  onPreviewUrl,
}: SourceDetailsFormProps): JSX.Element {
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const locatorId = `${prefix}-locator`;
  const urlId = `${prefix}-url`;
  const applicabilityId = `${prefix}-applicability`;
  const publisherId = `${prefix}-publisher`;
  const textId = `${prefix}-text`;
  const noteHelpId = `${prefix}-note-help`;

  /**
   * Sends the preview action the current entry point names.
   * @returns Nothing; the hook renders the pending preview on the next pass.
   */
  const submit = (): void => {
    if (draft.mode === "note") {
      onPreviewNote();
      return;
    }
    onPreviewUrl();
  };

  return (
    <form
      className={styles.form}
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <div className={styles.field}>
        <label htmlFor={titleId}>Title</label>
        <input
          autoComplete="off"
          className={styles.input}
          disabled={busy}
          id={titleId}
          onChange={(event) => onUpdate({ title: event.target.value })}
          type="text"
          value={draft.title}
        />
      </div>
      {draft.mode === "note" ? (
        <div className={styles.field}>
          <label htmlFor={locatorId}>Private locator</label>
          <input
            autoComplete="off"
            className={styles.input}
            disabled={busy}
            id={locatorId}
            onChange={(event) => onUpdate({ locator: event.target.value })}
            type="text"
            value={draft.locator}
          />
          <p className={styles.hint}>
            Where the note came from, for example <span className={styles.mono}>note:reading</span>
            . It is recorded with the source and is never a public address.
          </p>
        </div>
      ) : (
        <div className={styles.field}>
          <label htmlFor={urlId}>Page address</label>
          <input
            autoComplete="url"
            className={styles.input}
            disabled={busy}
            id={urlId}
            onChange={(event) => onUpdate({ url: event.target.value })}
            type="text"
            value={draft.url}
          />
          <p className={styles.hint}>
            The address is resolved by the acquisition port. A locator the port refuses is shown
            with its typed reason and stores nothing.
          </p>
        </div>
      )}
      <div className={styles.field}>
        <label htmlFor={applicabilityId}>Applies to</label>
        <input
          autoComplete="off"
          className={styles.input}
          disabled={busy}
          id={applicabilityId}
          onChange={(event) => onUpdate({ applicability: event.target.value })}
          type="text"
          value={draft.applicability}
        />
      </div>
      <div className={styles.field}>
        <label htmlFor={publisherId}>Publisher (optional)</label>
        <input
          autoComplete="off"
          className={styles.input}
          disabled={busy}
          id={publisherId}
          onChange={(event) => onUpdate({ publisher: event.target.value })}
          type="text"
          value={draft.publisher}
        />
      </div>
      {draft.mode === "note" ? (
        <div className={styles.field}>
          <label htmlFor={textId}>Note text</label>
          <textarea
            aria-describedby={noteHelpId}
            className={styles.textarea}
            disabled={busy}
            id={textId}
            onChange={(event) => onUpdate({ text: event.target.value })}
            rows={10}
            value={draft.text}
          />
          <p className={styles.hint} id={noteHelpId}>
            Previewing normalises this text without storing it. You can edit the preview before you
            confirm what is stored.
          </p>
        </div>
      ) : null}
      <button className={styles.button} disabled={busy} type="submit">
        {draft.mode === "note" ? "Preview the note" : "Preview the page"}
      </button>
    </form>
  );
}
