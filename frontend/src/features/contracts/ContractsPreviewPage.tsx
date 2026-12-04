import { useQuery } from "@tanstack/react-query";
import type { UseQueryResult } from "@tanstack/react-query";
import type { JSX } from "react";
import { ApiError, getMeta, isNotFoundError, listDevFixtures } from "../../api/client";
import type { ApiErrorCode, FixtureList, FixtureSummary, MetaSummary } from "../../api/client";
import { EmptyState } from "../../components/EmptyState";
import { LoadingState } from "../../components/LoadingState";
import styles from "./ContractsPreviewPage.module.css";

/**
 * One rendered state of the fixtures panel.
 *
 * The state is derived from the two reads on every render instead of being stored, so it cannot
 * contradict the query results it describes. `unavailable` is a normal state, not a failure: the
 * fixture routes exist only in the development environment.
 */
type FixturesPanelState =
  | { kind: "loading"; label: string }
  | { kind: "unavailable"; message: string }
  | { kind: "failed"; message: string; code: ApiErrorCode | null }
  | { kind: "empty" }
  | { kind: "ready"; scenarios: readonly FixtureSummary[] };

/**
 * Reads the closed error code of a failed request.
 * @param error Rejection reason from React Query, still unknown until narrowed here.
 * @returns The documented `ErrorCode`, or `null` for a failure this client did not type.
 */
function errorCode(error: unknown): ApiErrorCode | null {
  return error instanceof ApiError ? error.code : null;
}

/**
 * Describes whether one scenario carries the synthetic marker.
 *
 * The value is read from the scenario instead of being assumed: every fixture in this build is
 * synthetic, but a page that printed "synthetic" unconditionally would still claim something the
 * record did not say.
 * @param scenario One entry of the fixture list.
 * @returns A sentence stating the marker and what it means for the reader.
 */
function syntheticLabel(scenario: FixtureSummary): string {
  return scenario.synthetic
    ? "Yes, generated for evaluation; no real data"
    : "No, this scenario is not marked synthetic";
}

/**
 * Derives the one state the fixtures panel renders.
 *
 * The metadata read comes first because it decides whether the fixture route may be called at all:
 * `feature_flags.dev_fixtures` is the server's statement about this environment, so the client does
 * not guess from an environment name. A `NOT_FOUND` from the fixture route is also treated as
 * unavailable, because that is exactly what a production-like environment answers, and showing an
 * error page for an expected state would be dishonest.
 * @param metadata Result of the `/api/v1/meta` read.
 * @param fixtures Result of the dev fixture-list read; disabled until the flag allows it.
 * @returns The panel state for the current results.
 */
function derivePanelState(
  metadata: UseQueryResult<MetaSummary>,
  fixtures: UseQueryResult<FixtureList>,
): FixturesPanelState {
  if (metadata.status === "pending") {
    return { kind: "loading", label: "Checking the API metadata" };
  }
  if (metadata.status === "error") {
    return {
      kind: "failed",
      message: "The API metadata could not be loaded, so the fixture list cannot be requested.",
      code: errorCode(metadata.error),
    };
  }
  if (!metadata.data.feature_flags.dev_fixtures) {
    return {
      kind: "unavailable",
      message:
        "The fixture routes are served only while the API runs in the development environment. " +
        "This build does not publish scenario metadata.",
    };
  }
  if (fixtures.status === "pending") {
    return { kind: "loading", label: "Loading fixture metadata" };
  }
  if (fixtures.status === "error") {
    if (isNotFoundError(fixtures.error)) {
      return {
        kind: "unavailable",
        message:
          "The fixture route answered that this record is not available. Outside the development " +
          "environment that is the expected response, not a defect.",
      };
    }
    return {
      kind: "failed",
      message: "The frozen scenario list could not be loaded.",
      code: errorCode(fixtures.error),
    };
  }
  if (fixtures.data.scenarios.length === 0) {
    return { kind: "empty" };
  }
  return { kind: "ready", scenarios: fixtures.data.scenarios };
}

/** Props of the panel content renderer. */
type PanelContentProps = {
  /** State derived from the current query results. */
  state: FixturesPanelState;
  /** Refetches the read that failed. */
  onRetry: () => void;
};

/**
 * Renders the fixtures panel for exactly one derived state.
 * @param props Derived state and the retry action offered by the failure state.
 * @returns The panel content for that state.
 */
function panelContent({ state, onRetry }: PanelContentProps): JSX.Element {
  switch (state.kind) {
    case "loading":
      return <LoadingState label={state.label} />;
    case "unavailable":
      return (
        <EmptyState title="Fixture metadata is not available in this environment">
          <p>{state.message}</p>
        </EmptyState>
      );
    case "empty":
      return (
        <EmptyState title="No frozen scenarios were found">
          <p>
            The fixture route answered successfully with an empty list. Nothing is wrong with this
            page; the frozen set it reads is empty.
          </p>
        </EmptyState>
      );
    case "failed":
      return (
        <div className={styles.failure} role="alert">
          <p className={styles.failureText}>{state.message}</p>
          {state.code === null ? null : (
            <p className={styles.failureText}>
              Reported error code: <code>{state.code}</code>
            </p>
          )}
          <button className={styles.retry} type="button" onClick={onRetry}>
            Try again
          </button>
        </div>
      );
    case "ready":
      return (
        <ul className={styles.list}>
          {state.scenarios.map((scenario) => (
            <li className={styles.scenario} key={scenario.scenario_id}>
              <h3 className={styles.scenarioId}>{scenario.scenario_id}</h3>
              <dl className={styles.facts}>
                <dt className={styles.factTerm}>Synthetic</dt>
                <dd className={styles.factValue}>{syntheticLabel(scenario)}</dd>
                <dt className={styles.factTerm}>Manifest SHA-256</dt>
                <dd className={styles.factValue}>
                  <code className={styles.hash}>{scenario.manifest_sha256}</code>
                </dd>
              </dl>
            </li>
          ))}
        </ul>
      );
  }
}

/**
 * Preview of the frozen scenario metadata the dev fixture route publishes.
 *
 * The page reads through the typed client only: `/api/v1/meta` decides whether the fixture route
 * may be called at all, and the list is metadata — identifiers, manifest digests and the synthetic
 * marker. No fixture text, annotation or gold label is fetched or shown. Loading, empty, disabled
 * and error states are all visible states rather than a blank page, and this page does no analysis,
 * Markdown rendering or citation work; that is later milestone scope.
 * @returns The contracts preview page.
 */
export function ContractsPreviewPage(): JSX.Element {
  const metadata = useQuery({ queryKey: ["meta"], queryFn: getMeta });
  const fixturesEnabled =
    metadata.status === "success" && metadata.data.feature_flags.dev_fixtures;
  const fixtures = useQuery({
    queryKey: ["dev-fixtures"],
    queryFn: listDevFixtures,
    enabled: fixturesEnabled,
  });
  const state = derivePanelState(metadata, fixtures);

  /**
   * Refetches whichever read failed, leaving the other cache entry untouched.
   * @returns Nothing; the promise is observed by React Query.
   */
  const retry = (): void => {
    if (metadata.status === "error") {
      void metadata.refetch();
      return;
    }
    void fixtures.refetch();
  };

  return (
    <section className={styles.page} aria-labelledby="contracts-title">
      <h1 id="contracts-title">Contracts preview</h1>
      <p className={styles.lede}>
        This build freezes synthetic evaluation scenarios and publishes their identity, a digest of
        their frozen file set and the synthetic marker. The list below is metadata only; the job
        adverts and answers inside a scenario are not shown here, and nothing on this page analyses
        them.
      </p>
      <section className={styles.panel} aria-labelledby="fixtures-title">
        <h2 className={styles.panelTitle} id="fixtures-title">
          Frozen scenarios
        </h2>
        {panelContent({ state, onRetry: retry })}
      </section>
    </section>
  );
}
