/**
 * The completed state of one generation: what the receipt committed and where the draft appears.
 *
 * The panel renders the receipt's own figures — the plan it filed, the version, the weeks and the
 * minutes it schedules — and nothing it did not publish. It is a polite status because a commit is
 * not an alarm, and it stays above the page's regions so it is still readable after the collection
 * re-read swaps the empty state for the draft it just filed.
 */
import type { JSX } from "react";
import type { PlanGenerationReceipt } from "../../api/plans";
import { minutes } from "./planLabels";
import styles from "./PlanPage.module.css";

/** Props of the committed-receipt panel. */
export type PlanGenerationReceiptPanelProps = {
  /** The receipt the generate route published for this commit or replay. */
  readonly receipt: PlanGenerationReceipt;
};

/**
 * Renders the figures one committed generation reported.
 *
 * The plan identifier, the version, the week count and the scheduled minutes are the receipt's own
 * members, so a reader can name the record the page is about to display without this panel deriving
 * or re-counting anything.
 * @param props The receipt this commit reported.
 * @returns The completed state of that generation.
 */
export function PlanGenerationReceiptPanel({
  receipt,
}: PlanGenerationReceiptPanelProps): JSX.Element {
  return (
    <div className={styles.status} role="status">
      <h2 className={styles.statusTitle}>Version {receipt.plan_version} is generated</h2>
      <dl className={styles.figures}>
        <dt>Plan</dt>
        <dd>
          <code>{receipt.plan_id}</code>
        </dd>
        <dt>Version</dt>
        <dd>{receipt.plan_version}</dd>
        <dt>Weeks</dt>
        <dd>{receipt.week_count}</dd>
        <dt>Scheduled minutes</dt>
        <dd>{minutes(receipt.scheduled_minutes)}</dd>
      </dl>
      <p>
        The server filed this draft version. The page is reading it now, so its weekly budget and the
        objectives it leaves uncovered follow below; nothing needs reloading.
        {receipt.replayed
          ? " This request replayed the receipt the first attempt committed, so nothing was filed twice."
          : ""}
      </p>
    </div>
  );
}
