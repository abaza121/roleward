/**
 * The curriculum region: the eight named sections the plan document publishes, as a secondary view
 * below the approval decision.
 *
 * **Every section is accounted for.** The rows follow the document's own order and, after them, the
 * sections the contract names but this read does not carry. A published section appears exactly
 * once even if a payload listed it twice, and a section the read omits is stated as not published
 * rather than rendered as an empty row — the same honesty the rest of the plan page applies to an
 * absent narrative or a missing weekly roadmap.
 *
 * **The text is text.** This region adds no Markdown pipeline and no HTML injection: each section's
 * `markdown` is escaped into a `<pre>` with preserved whitespace, so a table stays a table-shaped
 * block and a `<script>` stays four words a reader can see. The sanitised pipeline belongs to
 * `PlanBudget`, which renders the weekly table the plan page reads before the decision; putting the
 * same bytes through a second renderer here would be a second authority on what the plan says.
 */
import { useId } from "react";
import type { JSX } from "react";
import type { PlanDocument, PlanSectionContent, PlanVersionRead } from "../../api/plans";
import { PLAN_SECTION_LABELS, PLAN_SECTION_ORDER } from "./planDocument";
import styles from "./PlanSections.module.css";

/** One row of the section list: the contract's name, its label and what this read published. */
type SectionRow = {
  /** Section value the contract names. */
  readonly section: PlanSectionContent["section"];
  /** Reader-facing label of that section. */
  readonly label: string;
  /** The document's entry for it, or null when this read publishes none. */
  readonly published: PlanSectionContent | null;
};

/** Sentence stating that a published section's entry carries no planner narrative. */
const NARRATIVE_ABSENCE = "This section's entry publishes no narrative, so none is written here.";

/** Sentence stating that a section the contract names has no entry in this read. */
const SECTION_OMITTED =
  "This read publishes no entry for this section, so nothing is written in its place.";

/**
 * Builds one row per named section from the entries a document published.
 *
 * Published rows keep the document's own order, because that order is the plan's; rows for sections
 * the read omits are appended in the contract's frozen order, so the list always accounts for all
 * eight names. A section listed twice keeps its first entry only, which is what makes a published
 * section appear exactly once.
 * @param document The stored document, or null when no document is filed under the version.
 * @returns The rows to render, published sections first.
 */
function rowsOf(document: PlanDocument | null): readonly SectionRow[] {
  const seen = new Set<PlanSectionContent["section"]>();
  const rows: SectionRow[] = [];
  for (const entry of document?.sections ?? []) {
    if (seen.has(entry.section)) {
      continue;
    }
    seen.add(entry.section);
    rows.push({
      section: entry.section,
      label: PLAN_SECTION_LABELS[entry.section],
      published: entry,
    });
  }
  for (const section of PLAN_SECTION_ORDER) {
    if (!seen.has(section)) {
      rows.push({ section, label: PLAN_SECTION_LABELS[section], published: null });
    }
  }
  return rows;
}

/** Props of the curriculum region. */
export type PlanSectionsProps = {
  /** The document read of the displayed version, which carries the published sections. */
  readonly read: PlanVersionRead;
};

/**
 * Lists the eight named sections with their narrative and their text behind a disclosure.
 * @param props The document read of the displayed version.
 * @returns The labelled curriculum region.
 */
export function PlanSections({ read }: PlanSectionsProps): JSX.Element {
  const headingId = useId();
  // The contract publishes the document as optional *and* nullable, so one local settles both.
  const document = read.document ?? null;
  const version = read.plan.version;
  const rows = rowsOf(document);

  return (
    <section className={styles.panel} aria-labelledby={headingId}>
      <h2 className={styles.title} id={headingId}>
        The eight sections of this plan
      </h2>
      <p className={styles.intro}>
        The document files eight named sections. Every section this read publishes is listed once,
        in the document&apos;s own order, with its narrative when it has one; the sections it does
        not publish are stated as not published. Opening a section shows its text exactly as it was
        committed, as plain text rather than as rendered Markdown.
      </p>
      <ul className={styles.list}>
        {rows.map((row) => (
          <li className={styles.row} key={row.section}>
            <h3 className={styles.sectionTitle}>{row.label}</h3>
            {row.published === null ? (
              <p className={styles.omitted}>
                {document === null
                  ? `No plan document is filed under version ${String(version)}, so this section is not published.`
                  : SECTION_OMITTED}
              </p>
            ) : (
              <>
                {row.published.narrative === null || row.published.narrative === undefined ? (
                  <p className={styles.omitted}>{NARRATIVE_ABSENCE}</p>
                ) : (
                  <p className={styles.narrative}>{row.published.narrative}</p>
                )}
                <details className={styles.details}>
                  <summary className={styles.summary}>Read this section</summary>
                  <pre className={styles.markdown}>{row.published.markdown}</pre>
                </details>
              </>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
