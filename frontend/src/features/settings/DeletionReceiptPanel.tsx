/**
 * The durable evidence one completed account deletion leaves behind.
 *
 * The panel renders the receipt exactly as the server returned it: one count per stored family, the
 * deletion instant and the receipt's own hash. It adds no local total, no derived time zone and no
 * repair for an absent family, because the receipt is the authority on what the transaction removed
 * and a client-side recomputation would be a second, weaker claim. Every count is a pair a screen
 * reader reads as one row, and zero stays visible rather than being hidden.
 */
import type { JSX } from "react";
import type { DeletionReceipt } from "../../api/account";
import styles from "./AccountData.module.css";

/** Props of the receipt panel. */
export type DeletionReceiptPanelProps = {
  /** The account receipt the deletion's transaction wrote. */
  readonly receipt: DeletionReceipt;
};

/**
 * Renders one account deletion receipt.
 * @param props The receipt returned by the server.
 * @returns The evidence region: the target, the counts table and the two receipt facts.
 */
export function DeletionReceiptPanel({ receipt }: DeletionReceiptPanelProps): JSX.Element {
  return (
    <div className={styles.receipt}>
      <table className={styles.counts}>
        <caption className={styles.countsCaption}>
          Rows the server removed, by stored family
        </caption>
        <thead>
          <tr>
            <th className={styles.countsHead} scope="col">
              Stored family
            </th>
            <th className={styles.countsHead} scope="col">
              Rows removed
            </th>
          </tr>
        </thead>
        <tbody>
          {receipt.counts.map((count, index) => (
            // The contract states each table once; the position keeps a malformed duplicate from
            // collapsing two counts into one row.
            <tr key={`${count.table}-${String(index)}`}>
              <th className={styles.countsCell} scope="row">
                <code>{count.table}</code>
              </th>
              <td className={styles.countsNumber}>{String(count.rows)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <dl className={styles.evidence}>
        <div className={styles.evidenceRow}>
          <dt className={styles.evidenceTerm}>Target (as the server recorded it)</dt>
          <dd className={styles.evidenceValue}>
            <code>{receipt.target}</code>
          </dd>
        </div>
        <div className={styles.evidenceRow}>
          <dt className={styles.evidenceTerm}>Deletion time (as the server recorded it)</dt>
          <dd className={styles.evidenceValue}>
            <code>{receipt.deleted_at}</code>
          </dd>
        </div>
        <div className={styles.evidenceRow}>
          <dt className={styles.evidenceTerm}>Receipt hash</dt>
          <dd className={styles.evidenceValue}>
            <code>{receipt.receipt_hash}</code>
          </dd>
        </div>
      </dl>
      <p className={styles.receiptNote}>
        The hash is computed from this receipt&rsquo;s own target, counts and instant, so a later
        reader can check that the numbers shown here were not edited.
      </p>
    </div>
  );
}
