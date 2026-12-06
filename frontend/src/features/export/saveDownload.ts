/**
 * Hands one downloaded note to the browser as a file under the server's own attachment name.
 *
 * The text is already decoded as UTF-8 by `api/export.ts`, so this module adds no interpretation: it
 * wraps the Markdown in a `text/markdown;charset=utf-8` blob, names the file with the value the
 * server's `Content-Disposition` header carried, and lets the browser's own save dialog take it.
 * Nothing is written to storage, no credential is involved, and the object URL is released once the
 * click has been handed to the browser.
 */
import type { ExportDownload } from "../../api/export";

/** Media type the saved file declares: Markdown, decoded as UTF-8 exactly as the server served it. */
const FILE_MEDIA_TYPE = "text/markdown;charset=utf-8";

/**
 * Saves one downloaded note through a transient object URL.
 *
 * The anchor is appended before it is activated and removed afterwards, because some browsers ignore
 * a click on a detached element. The object URL is revoked on the next task rather than immediately
 * after the click: the browser resolves the URL when the download begins, and releasing it first
 * would cancel the file on browsers that start the download asynchronously.
 * @param note The note's text and the filename the server named it with.
 * @returns Nothing; the browser receives the file under that name.
 */
export function saveDownload(note: ExportDownload): void {
  const url = URL.createObjectURL(new Blob([note.markdown], { type: FILE_MEDIA_TYPE }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = note.filename;
  anchor.rel = "noopener";
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => {
    URL.revokeObjectURL(url);
  }, 0);
}
