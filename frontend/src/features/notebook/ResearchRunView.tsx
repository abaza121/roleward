import type { JSX } from "react";
import type { PackPreparation, ResearchBudget, ResearchRun, ResearchUsage } from "../../api/notebook";
import { CoverageTable } from "./CoverageTable";
import { coverageChanges, describeResearchState, describeSearchMode } from "./sourceVocabulary";
import styles from "./SourcesPanel.module.css";

/** Props of the research region. */
export type ResearchRunViewProps = {
  /** The preparation whose research run, search mode and library size this region reports. */
  readonly preparation: PackPreparation;
};

/** One reported figure: the label the panel shows and the value, or null when none was reported. */
type ReportedFigure = {
  /** What the figure counts, for example `Input tokens`. */
  readonly label: string;
  /** The reported value as text, or null when the provider reported nothing. */
  readonly value: string | null;
};

/**
 * Converts one reported count to text, keeping an unreported figure absent.
 *
 * The contract makes "unknown is not zero" a rule: a figure the provider did not report is
 * unknown, never a free run, so a missing count stays null and renders as unknown rather than as
 * `0`. This conversion is the one place that decision is applied to a token count.
 * @param value Count the provider reported, or null and undefined when it reported nothing.
 * @returns The count as text, or null when nothing was reported.
 */
function counted(value: number | null | undefined): string | null {
  return value === null || value === undefined ? null : String(value);
}

/**
 * Lists the limits one run published, or states that it published none.
 * @param budget Limits the run published, or undefined when the member was absent.
 * @returns One entry per published limit, in the order the schema documents them.
 */
function budgetFigures(budget: ResearchBudget | undefined): readonly ReportedFigure[] {
  if (budget === undefined) {
    return [];
  }
  // Every limit is a published number, so none of them is optional once the budget is present.
  return [
    { label: "Queries allowed", value: String(budget.max_queries) },
    { label: "Missing topics allowed", value: String(budget.max_missing_topics) },
    { label: "Sources one run may fetch", value: String(budget.max_fetched_sources) },
    { label: "Results considered per query", value: String(budget.max_results_per_query) },
    { label: "Extracted bytes per source", value: String(budget.max_extracted_bytes_per_source) },
    { label: "Wall-clock seconds per fetch", value: String(budget.max_fetch_seconds) },
  ];
}

/**
 * Lists the usage one run published, or states that it published none.
 * @param usage Usage the run published, or undefined when the member was absent.
 * @returns One entry per published figure; an unreported figure keeps a null value.
 */
function usageFigures(usage: ResearchUsage | undefined): readonly ReportedFigure[] {
  if (usage === undefined) {
    return [];
  }
  return [
    { label: "Input tokens", value: counted(usage.input_tokens) },
    { label: "Output tokens", value: counted(usage.output_tokens) },
    { label: "Cost", value: usage.cost ?? null },
  ];
}

/**
 * Renders the research the runtime actually ran, or states that no run was made.
 *
 * The region reports the provider, the queries as the run recorded them, the two coverage reports
 * with their facet states, the budget and the usage, and the recoverable states the run ended in.
 * The comparison between the two reports is a difference of published values, not a rationale: why
 * a pack is short of evidence is the runtime's `error_states` and the pack's own reasons, and this
 * region adds no cause of its own. The planner's per-query rationale, domain hint and expected
 * source type are not published by the contract, so they are absent rather than invented.
 * @param props The preparation whose research this region reports.
 * @returns The research region.
 */
export function ResearchRunView({ preparation }: ResearchRunViewProps): JSX.Element {
  const run: ResearchRun | null = preparation.research_run ?? null;
  const searchMode = describeSearchMode(preparation.search_mode);
  const changes = coverageChanges(run?.coverage_before, run?.coverage_after);
  const limits = budgetFigures(run?.budget);
  const usage = usageFigures(run?.usage);

  return (
    <>
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Research run made</dt>
          <dd className={styles.factValue}>{preparation.researched ? "yes" : "no"}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Pack reused</dt>
          <dd className={styles.factValue}>
            {preparation.reused
              ? "yes; an adequate current pack described this selection, so nothing was researched"
              : "no; this preparation produced a pack version"}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Search mode</dt>
          <dd className={styles.factValue}>
            <span className={styles.badge} data-state={preparation.search_mode}>
              {searchMode.token}
            </span>{" "}
            {searchMode.gloss}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Library sources before preparation</dt>
          <dd className={styles.factValue}>{preparation.library_source_count}</dd>
        </div>
      </dl>
      {run === null ? (
        <p className={styles.notice}>
          The preparation published no research run, so there is no provider, query, budget or usage
          to report for it.
        </p>
      ) : (
        <>
          <dl className={styles.facts}>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>Run</dt>
              <dd className={`${styles.factValue} ${styles.mono}`}>{run.id}</dd>
            </div>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>Provider</dt>
              <dd className={`${styles.factValue} ${styles.mono}`}>{run.provider}</dd>
            </div>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>Objective researched</dt>
              <dd className={`${styles.factValue} ${styles.mono}`}>
                {run.objective_id} at version {run.objective_version}
              </dd>
            </div>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>Public scope of the queries</dt>
              <dd className={styles.factValue}>{run.public_scope}</dd>
            </div>
          </dl>
          <p className={styles.notice}>Queries as the runtime recorded them:</p>
          {run.queries.length === 0 ? (
            <p className={styles.notice}>The run recorded no query.</p>
          ) : (
            <ol className={styles.list}>
              {run.queries.map((query) => (
                <li key={query}>{query}</li>
              ))}
            </ol>
          )}
          <p className={styles.notice}>Recoverable states the run ended in:</p>
          {run.error_states.length === 0 ? (
            <p className={styles.notice}>The run reported no recoverable error state.</p>
          ) : (
            <ul className={styles.list}>
              {run.error_states.map((state) => {
                const described = describeResearchState(state);
                return (
                  <li key={state}>
                    <span className={styles.badge} data-state={state}>
                      {described.token}
                    </span>{" "}
                    {described.gloss}
                  </li>
                );
              })}
            </ul>
          )}
          {/* A report the run did not publish is named as absent; it is not drawn as an empty one. */}
          {run.coverage_before === null || run.coverage_before === undefined ? (
            <p className={styles.notice}>
              The run published no coverage report for the objective before it searched.
            </p>
          ) : (
            <CoverageTable facets={run.coverage_before.facets} label="Coverage before the run" />
          )}
          {run.coverage_after === null || run.coverage_after === undefined ? (
            <p className={styles.notice}>
              The run published no coverage report for the objective after it searched.
            </p>
          ) : (
            <CoverageTable facets={run.coverage_after.facets} label="Coverage after the run" />
          )}
          <p className={styles.notice}>Facets the before and after reports do not agree on:</p>
          {changes.length === 0 ? (
            <p className={styles.notice}>
              No facet differs between the two reports, or the run published no pair of them.
            </p>
          ) : (
            <ul className={styles.list}>
              {changes.map((change) => (
                <li key={change.facet}>
                  {change.facet}: {change.before ?? "not named before"} to{" "}
                  {change.after ?? "not named after"}
                </li>
              ))}
            </ul>
          )}
          <p className={styles.notice}>Budget the run was given:</p>
          {/* Limits and figures are mapped, so a member the run omitted leaves nothing behind. */}
          {limits.length === 0 ? (
            <p className={styles.notice}>The run published no budget.</p>
          ) : (
            <dl className={styles.facts}>
              {limits.map((limit) => (
                <div className={styles.fact} key={limit.label}>
                  <dt className={styles.factTerm}>{limit.label}</dt>
                  <dd className={styles.factValue}>{limit.value}</dd>
                </div>
              ))}
            </dl>
          )}
          <p className={styles.notice}>Usage the run reported:</p>
          {usage.length === 0 ? (
            <p className={styles.notice}>The run published no usage record.</p>
          ) : (
            <>
              <p className={styles.notice}>
                {run.usage?.unknown === true
                  ? "The run reported that at least one usage figure was not measured, so the figures below are not a complete account of what the run spent."
                  : "The run reported every usage figure it lists."}
              </p>
              <dl className={styles.facts}>
                {usage.map((figure) => (
                  <div className={styles.fact} key={figure.label}>
                    <dt className={styles.factTerm}>{figure.label}</dt>
                    <dd className={styles.factValue}>
                      {figure.value ?? "unknown; the provider reported no figure"}
                    </dd>
                  </div>
                ))}
              </dl>
            </>
          )}
        </>
      )}
    </>
  );
}
