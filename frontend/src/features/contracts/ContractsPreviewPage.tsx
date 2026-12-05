import { useQuery } from "@tanstack/react-query";
import type { UseQueryResult } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import type { JSX } from "react";
import { ApiError, getMeta, isNotFoundError, listDevFixtures } from "../../api/client";
import type { ApiErrorCode, FixtureList, FixtureSummary, MetaSummary } from "../../api/client";
import type { CitationEntry, CitationRecord } from "../../components/CitationAnchor";
import { EmptyState } from "../../components/EmptyState";
import { LoadingState } from "../../components/LoadingState";
import { MarkdownView } from "../../components/MarkdownView";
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
 * The frozen answer the renderer preview shows, copied verbatim from
 * `evaluations/scenarios/backend-01/answers/independent-cross-instance.txt`.
 *
 * The copy is the file's text without its trailing line feed, which carries no Markdown meaning.
 * It is embedded instead of fetched because the preview demonstrates the renderer, not a data flow:
 * the frozen answer route is not what this task adds, a second read would make the page depend on
 * the dev fixture route and log a failed request wherever that route is not served, and the browser
 * suite stubs the scenario list only. The copy stays honest because
 * `src/components/__tests__/markdown.test.tsx` reads the frozen file from the repository and fails
 * when this constant and the fixture disagree.
 */
export const PREVIEW_ANSWER = `A durable request key has to be owned by the client and stored where every instance can see it, so I
would put the key in a table with a unique constraint on the key and insert the key and the outcome
of the handler in one transaction.

When two instances receive the same key at the same moment both attempt the insert and the database
serialises them: one commits, and the other gets a unique-constraint violation and does not run the
handler. The loser reads the row the winner committed and replays the stored status code and body;
if the winner has not finished, the loser waits for that transaction and then reads the outcome
rather than running the handler itself.

The failure boundary is the shared store. If the database is unavailable the service rejects the
request with 503 and records nothing, because an effect without a stored outcome could not be
replayed safely. A retry with a known key and a different body is answered with 409 Conflict instead
of being executed, and keys are retained at least as long as a client may retry.

When the stored outcome exists, the service replays it instead of running the handler again. The
record and the effect commit together, so a stored outcome never describes a write that did not
happen.`;

/**
 * The two citations the preview declares.
 *
 * The first is the validated citation the scenario's `citations.json` records: the snapshot title,
 * its `display_locator` and the passage excerpt, copied from that document. The second identifier
 * appears in no row of it on purpose, so the unavailable state is visible beside the resolved one
 * instead of being described only in a test.
 */
const PREVIEW_CITATIONS: readonly CitationEntry[] = [
  {
    citationId: "span:01a24276-7600-71e9-a083-f932b7e2d623",
    citation: {
      sourceTitle: "Synthetic operations note: request keys and duplicate writes",
      locator: "Section 3, Recording the outcome",
      excerpt:
        "When a request arrives with a key that already has a stored outcome, the service replays the stored\n" +
        "status code and body and does not run the handler again.",
    },
  },
  {
    // Deliberately absent from the citation document: an unknown identifier must stay visible.
    citationId: "span:00000000-0000-7000-8000-000000000000",
    citation: null,
  },
];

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
 * The scenarios panel reads through the typed client only: `/api/v1/meta` decides whether the
 * fixture route may be called at all, and the list is metadata — identifiers, manifest digests and
 * the synthetic marker. Loading, empty, disabled and error states are all visible states rather
 * than a blank page.
 *
 * The answer preview below it renders one frozen answer through `MarkdownView`, the single pipeline
 * that turns untrusted text into rendered content. It declares two citations: one resolves to the
 * passage the scenario's citation document records and opens it in the panel, the other is unknown
 * and says so, so the reader sees both states this milestone defines.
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

  const [selectedCitation, setSelectedCitation] = useState<CitationRecord | null>(null);
  const sourcePanelRef = useRef<HTMLElement | null>(null);

  // The panel appears where the reader is not looking, so focus moves to it: without that, keyboard
  // and screen-reader users would have activated a button and been told nothing. Focus is managed
  // rather than announced, because no live region presents content before S4-02.
  useEffect(() => {
    if (selectedCitation !== null) {
      sourcePanelRef.current?.focus();
    }
  }, [selectedCitation]);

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
      <section className={styles.panel} aria-labelledby="render-preview-title">
        <h2 className={styles.panelTitle} id="render-preview-title">
          Rendered answer preview
        </h2>
        <p className={styles.lede}>
          One frozen answer text, rendered through the single pipeline the application uses: GFM, no
          raw HTML and links restricted to http, https, mailto and relative targets. The first
          citation resolves to the passage the scenario records; the second identifier is not in
          that record on purpose, so the unavailable state is visible as well.
        </p>
        <MarkdownView
          markdown={PREVIEW_ANSWER}
          citations={PREVIEW_CITATIONS}
          onCitationSelect={setSelectedCitation}
        />
        {selectedCitation === null ? null : (
          <section
            className={styles.sourcePanel}
            aria-labelledby="source-panel-title"
            ref={sourcePanelRef}
            tabIndex={-1}
          >
            <h3 className={styles.sourcePanelTitle} id="source-panel-title">
              Cited source
            </h3>
            <dl className={styles.facts}>
              <dt className={styles.factTerm}>Source</dt>
              <dd className={styles.factValue}>{selectedCitation.sourceTitle}</dd>
              <dt className={styles.factTerm}>Locator</dt>
              <dd className={styles.factValue}>{selectedCitation.locator}</dd>
            </dl>
            <p className={styles.sourceExcerpt}>{selectedCitation.excerpt}</p>
          </section>
        )}
      </section>
    </section>
  );
}
