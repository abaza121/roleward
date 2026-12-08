/*
 * The Review page's one durable review operation: start it, follow the child stages the server
 * publishes, retry it explicitly and reattach to it after a reload (checklist INF-B04).
 *
 * The page used to sequence three synchronous analyses in the browser, so a reload lost the chain
 * and a slow stage could only be described generically. This hook follows the additive operation
 * route through the shared client instead: one `start` for the exact advert-and-experience pair, one
 * poll of the parent summary, and one explicit retry the learner asks for. The summary publishes the
 * three stages — `job`, `candidate` and `gaps` — with their closed states and recorded phases; the
 * committed text stays where it was and is read from the existing detail routes by the page.
 *
 * Five rules this hook exists to keep.
 *
 * 1. **One operation per intent.** The replay key is minted once per selected snapshot pair and
 *    reused, so a repeated activation asks the server for the operation it already reserved. The
 *    shared client deduplicates the request itself; this hook adds no second start behind it.
 * 2. **Reattaching never dispatches.** On mount the latest `review` operation is read and adopted
 *    only when its pinned inputs name the exact two snapshots the page has selected. Nothing is
 *    stored in the browser, so the route is the only way back, and a summary pinned to another
 *    selection is never shown as this one's.
 * 3. **A reconnection is not a failed operation.** A status or result read failure keeps the last
 *    summary and is reported beside it; the client owns the retry budget, and nothing here marks the
 *    operation failed or starts another attempt.
 * 4. **A retry is the learner's own action.** `retry` calls the client's explicit retry once, under
 *    a fresh key, and only for a retryable outcome the server reported. A refusal keeps the state on
 *    screen and reports the server's own typed failure.
 * 5. **Completion follows the committed result read.** A `complete` summary reports `ready` only
 *    after the page attempted the committed gap result read through the existing detail route, so a
 *    finished review is never shown without that read's outcome — either its document or the panel's
 *    own failure and retry.
 *
 * A `404` or `405` from the start route is the one fallback signal: it means this build does not
 * serve the additive route, so `start` resolves `unavailable` and the caller keeps its existing
 * serial chain for every action. A durable operation that was accepted is never abandoned for that
 * chain, and the retry route's own `404`/`405` keeps the page's correction path instead. The
 * collection read is not that signal: it answers a scoped `404` when the journey holds no review
 * operation, so the client resolves it as an absence and a reattach adopts nothing.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError } from "../../api/client";
import { AnalysisOperationClient } from "../analysis/analysisOperationClient";
import type { PollHandlers, PollOutcome } from "../analysis/analysisOperationClient";
import type {
  AnalysisOperationSummary,
  AnalysisStep,
  StepStage,
  TerminalOutcome,
} from "../analysis/analysisProgress";

/** What one failed request reported, in the shape the page renders it. */
export type ReviewFailure = {
  /** Closed error code the failure reported, or null when the request never reached the server. */
  readonly code: string | null;
  /** Sentence this page wrote for the request that failed. */
  readonly message: string;
  /** Whether the server said the same request may succeed later. */
  readonly retryable: boolean;
};

/**
 * One state the Review page renders for its durable operation, discriminated by `kind`.
 *
 * `ready` is only reached after the committed result was read, and `terminal` carries the server's
 * own outcome rather than a message this page inferred. `unavailable` is not a failure: it is the
 * additivity probe answering that the route is not deployed, which is the caller's signal to keep
 * its existing path.
 */
export type ReviewProgressState =
  | { readonly kind: "idle" }
  | { readonly kind: "starting" }
  | {
      /** The operation is queued, running or complete but its result is not read yet. */
      readonly kind: "tracking";
      /** The summary exactly as the status route published it. */
      readonly summary: AnalysisOperationSummary;
      /** The last read failure, kept beside the summary it did not invalidate. */
      readonly reconnecting: ReviewFailure | null;
    }
  | {
      /**
       * The operation completed and its committed result was read into the page.
       *
       * A read that failed is the panel's own state with its own retry, so `ready` states that the
       * result read happened, not that every document arrived.
       */
      readonly kind: "ready";
      /** The complete summary the rendered result belongs to. */
      readonly summary: AnalysisOperationSummary;
      /** Committed run the detail route was read at. */
      readonly resultId: string;
    }
  | {
      /** The server ended the operation without a complete result. */
      readonly kind: "terminal";
      /** The summary that reported the outcome. */
      readonly summary: AnalysisOperationSummary;
      /** Which of the four non-success outcomes ended it. */
      readonly outcome: TerminalOutcome;
      /** The server's closed code and this page's explanation of that outcome. */
      readonly failure: ReviewFailure;
    }
  | {
      /** A start or a status read failed with no summary in hand. */
      readonly kind: "failed";
      /** What the request reported. */
      readonly failure: ReviewFailure;
    }
  | {
      /** The additive route is not served by this build; the caller keeps its existing chain. */
      readonly kind: "unavailable";
    };

/** Options one review-progress hook is built with. */
export type ReviewProgressOptions = {
  /** Journey every operation read and write is scoped to. */
  readonly journeyId: string | null;
  /** Session token, or null before the shell knows one; no client exists without it. */
  readonly csrfToken: string | null;
  /** `source:<uuid7>` identifier of the saved advert the page currently has selected. */
  readonly jobSourceId: string | null;
  /** Version of that saved advert snapshot, as the inputs route published it. */
  readonly jobSourceVersion: number | null;
  /** `source:<uuid7>` identifier of the saved experience text currently selected. */
  readonly candidateSourceId: string | null;
  /** Version of that saved experience snapshot. */
  readonly candidateSourceVersion: number | null;
  /** Whether the page knows enough to talk to the route at all. */
  readonly enabled: boolean;
  /**
   * Reads one published child step's committed result, through the existing detail route.
   *
   * Called when a child step reaches `complete` or `partial` and names the run that committed it, and
   * once per child run. The advert and gap stages have documents this page renders; the candidate
   * stage has none, so the caller may answer it with nothing. The poll's own result read awaits the
   * gap stage before it reports completion, so the page never shows a finished review whose mappings
   * it could not read.
   * @param stage Which published stage the result belongs to.
   * @param runId Child run the detail route addresses.
   * @returns A promise that settles when the read was attempted.
   */
  readonly readChildResult: (stage: StepStage, runId: string) => Promise<void>;
  /** Ends the shell's in-memory session when the route reports a `401`. */
  readonly onSessionExpired: () => void;
};

/** What one mounted hook returns to the caller. */
export type ReviewProgress = {
  /** The state the Review page renders from. */
  readonly state: ReviewProgressState;
  /** The summary the state holds, or null before one was read and after a refused start. */
  readonly summary: AnalysisOperationSummary | null;
  /** A refused explicit retry, kept beside the state it did not change. */
  readonly notice: ReviewFailure | null;
  /** Whether an explicit retry is in flight, which disables its control until it answers. */
  readonly retrying: boolean;
  /**
   * Starts one review operation for the selected snapshots.
   * @returns `accepted` when the operation exists, `refused` for a typed failure and `unavailable`
   * when this build does not serve the additive route.
   */
  start(): Promise<"accepted" | "refused" | "unavailable">;
  /** Asks the server for one new attempt of the retryable outcome on screen. */
  retry(): void;
};

/** What each outcome means, in the sentence the page shows for it. */
const OUTCOME_MESSAGES: Readonly<Record<TerminalOutcome, string>> = {
  partial:
    "The review stopped with a partial result, so at least one stage did not finish. It is not " +
    "complete.",
  needs_input: "The review needs your input before it can finish.",
  failed: "The review failed and committed no complete result.",
  interrupted:
    "The review was interrupted before it finished, so the server does not know whether its last " +
    "attempt completed.",
};

/** Sentence shown when a status read could not be made but the operation is unchanged. */
const RECONNECTING =
  "Progress could not be read from the server. The operation itself is unchanged and keeps " +
  "running; reopening this page reads it again.";

/** Sentence shown when the explicit retry is refused. */
const RETRY_FAILED =
  "The retry was refused, so the review is exactly as it was. The server's code says why.";

/** Sentence shown when this build does not serve the retry route. */
const RETRY_ABSENT =
  "This build does not offer a retry for a review operation, so nothing was sent. The review is " +
  "unchanged, and the correction controls below still work.";

/** Sentence shown when a start is refused with no other explanation. */
const START_FAILED =
  "The review could not be started. The chosen snapshots are still selected, and trying again " +
  "sends the same request under the same replay key.";

/**
 * Waits on a real timer, resolving at once when the signal aborts.
 *
 * The client owns the attempt budget, so an aborted wait resolves rather than rejects: its loop then
 * sees the aborted signal and returns its own aborted outcome. The timer is cleared on abort, which
 * is what leaves no scheduled work behind after unmount.
 * @param ms Delay to wait, in milliseconds.
 * @param signal Signal whose abort ends the wait.
 * @returns A promise that settles when the delay elapsed or the signal aborted.
 */
function timerSleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) {
      resolve();
      return;
    }
    /**
     * Ends the wait early and clears the timer that is still scheduled for it.
     * @returns Nothing.
     */
    const onAbort = (): void => {
      clearTimeout(timer);
      resolve();
    };
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, Math.max(0, ms));
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

/**
 * Reduces one caught failure to the fact the page renders.
 * @param error Value caught from a request, still unknown until narrowed here.
 * @param fallback Sentence this page wrote for the request that failed.
 * @returns The typed code, a safe sentence and whether another attempt may succeed.
 */
function failureOf(error: unknown, fallback: string): ReviewFailure {
  if (error instanceof ApiError) {
    return { code: error.code, message: error.message, retryable: error.retryable };
  }
  return { code: null, message: fallback, retryable: true };
}

/**
 * Reports whether one failure means the additive route is not deployed in this build.
 * @param error Value caught from a start or retry call.
 * @returns True for the two statuses a missing route answers with.
 */
function routeAbsent(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 404 || error.status === 405);
}

/**
 * Reads the committed run an operation's result belongs to.
 *
 * A review's result is its gap stage's run; when the summary names no separate result the operation's
 * own run is the address the existing detail route expects.
 * @param summary Completed operation summary.
 * @returns The run identifier to read and to report.
 */
function resultIdOf(summary: AnalysisOperationSummary): string {
  return summary.result_run_id ?? summary.steps.gaps?.run_id ?? summary.run_id;
}

/** A published child step that names the run its committed result belongs to. */
type PublishedResult = {
  /** Stage the step belongs to. */
  readonly stage: StepStage;
  /** Child run the existing detail route addresses. */
  readonly runId: string;
};

/**
 * Reads a published child step's committed result, when it published one.
 *
 * A step names a readable result only when it reached `complete` or `partial` and carries the child
 * run that result belongs to. Every other state has no document to read, so none is invented.
 * @param stage Stage the step belongs to.
 * @param step Step the summary published for that stage, if it published one.
 * @returns The stage and its child run, or null when the step has no result.
 */
function childResultOf(stage: StepStage, step: AnalysisStep | undefined): PublishedResult | null {
  if (step === undefined || step.run_id === null) {
    return null;
  }
  if (step.state === "complete" || step.state === "partial") {
    return { stage, runId: step.run_id };
  }
  return null;
}

/**
 * Reports whether one summary is the review operation of the exact snapshots on screen.
 *
 * Both selections and their versions must appear among the pinned inputs, so a summary that
 * analysed another snapshot — or an older version of this one — is never adopted as this page's.
 * @param summary Summary the latest-by-kind route answered with.
 * @param jobSourceId Selected saved advert, with its version.
 * @param candidateSourceId Selected saved experience, with its version.
 * @returns True when the summary pinned exactly this selection.
 */
function pinsSelection(
  summary: AnalysisOperationSummary,
  jobSourceId: { readonly id: string; readonly version: number },
  candidateSourceId: { readonly id: string; readonly version: number },
): boolean {
  /**
   * Reports whether one selection is pinned at its exact version.
   * @param selection Identifier and version of a saved snapshot on screen.
   * @returns True when the summary pinned that pair.
   */
  const pinned = (selection: { readonly id: string; readonly version: number }): boolean =>
    summary.inputs.some(
      (input) => input.source_id === selection.id && input.version === selection.version,
    );
  return summary.kind === "review" && pinned(jobSourceId) && pinned(candidateSourceId);
}

/**
 * Maps one summary onto the state its own operation state stands for.
 *
 * `complete` is not `ready`: the committed result must be read first, so a complete summary is
 * tracked until the poll's result read succeeds. Every other terminal state is reported with the
 * server's code and this page's sentence for that outcome.
 * @param summary Summary the status route published.
 * @returns The tracking or terminal state for that summary.
 */
function stateOfSummary(summary: AnalysisOperationSummary): ReviewProgressState {
  switch (summary.state) {
    case "queued":
    case "running":
    case "complete":
      return { kind: "tracking", summary, reconnecting: null };
    case "partial":
    case "needs_input":
    case "failed":
    case "interrupted":
      return {
        kind: "terminal",
        summary,
        outcome: summary.state,
        failure: {
          code: summary.error_code ?? null,
          message: OUTCOME_MESSAGES[summary.state],
          retryable: summary.retryable,
        },
      };
  }
}

/**
 * Follows one durable review operation on the Review page.
 *
 * The hook owns no storage and no clock of its own beyond the injected wait. Every read is cancelled
 * with the component's own signal, so an unmounted page makes no further request and reports no
 * further state.
 * @param options Journey, session token, the selected snapshots, the committed-result read and the
 * wait schedule.
 * @returns The current state, the summary, a refused-retry notice and the two explicit actions.
 */
export function useReviewProgress(options: ReviewProgressOptions): ReviewProgress {
  const {
    journeyId,
    csrfToken,
    jobSourceId,
    jobSourceVersion,
    candidateSourceId,
    candidateSourceVersion,
    enabled,
    readChildResult,
    onSessionExpired,
  } = options;
  const [state, setState] = useState<ReviewProgressState>({ kind: "idle" });
  const [notice, setNotice] = useState<ReviewFailure | null>(null);
  const [retrying, setRetrying] = useState(false);
  /** Newest summary this hook delivered, which a retry addresses. */
  const summaryRef = useRef<AnalysisOperationSummary | null>(null);
  /** Whether this mounted hook ever started an operation, which stops a reattach afterwards. */
  const startedRef = useRef(false);
  /** Selection a reattach was attempted for, so a re-render never asks twice. */
  const attachedRef = useRef<string | null>(null);
  /** The reattach attempt in hand, so an answer from an older attempt changes nothing. */
  const reattachRef = useRef(0);
  /** The start receipt being followed, so a joined second activation does not poll twice. */
  const joinedRef = useRef<AnalysisOperationSummary | null>(null);
  /** The replay key of the selection a start belongs to, minted on its first activation. */
  const keyRef = useRef<{ signature: string; key: string } | null>(null);
  /** Child results already read, so a repeat poll dose not read the same document twice. */
  const readRef = useRef<Set<string>>(new Set());
  /** The mounted component's own abort signal, replaced only when the component remounts. */
  const lifeRef = useRef<AbortController | null>(null);

  const client = useMemo(
    () =>
      journeyId === null || csrfToken === null
        ? null
        : new AnalysisOperationClient({ journeyId, csrfToken, sleep: timerSleep }),
    [journeyId, csrfToken],
  );

  // A fresh controller per mounted instance: StrictMode's probe cleanup aborts only its own, and the
  // component's next effect run installs the one every request below uses.
  useEffect(() => {
    const controller = new AbortController();
    lifeRef.current = controller;
    return () => {
      controller.abort();
      if (lifeRef.current === controller) {
        lifeRef.current = null;
      }
    };
  }, []);

  /**
   * Reads one published child stage's committed result, once per child run.
   *
   * The call is fired from a poll handler rather than an effect, because a poll is the external
   * system that knows a child finished; the page's reader then stores the document it renders. A stage
   * with no readable result, and a child run already read, ask for nothing.
   * @param stage Stage the summary published.
   * @param step Step the summary published for it, if it published one.
   */
  const readStepResult = useCallback(
    (stage: StepStage, step: AnalysisStep | undefined): void => {
      const result = childResultOf(stage, step);
      if (result === null) {
        return;
      }
      const signature = `${result.stage}:${result.runId}`;
      if (readRef.current.has(signature)) {
        return;
      }
      readRef.current.add(signature);
      void readChildResult(result.stage, result.runId);
    },
    [readChildResult],
  );

  /**
   * Reports one poll outcome, or nothing at all when the caller aborted.
   *
   * A spent reconnection budget is a transport outcome: the last summary the hook delivered is kept
   * and the failure is shown beside it, because the operation itself is unchanged. A budget spent
   * with no summary at all leaves the operation's state unknown, which is a failure with the last
   * read's own code.
   * @param outcome The closed outcome the client returned.
   */
  const settle = useCallback(
    (outcome: PollOutcome): void => {
      switch (outcome.kind) {
        case "aborted":
          return;
        case "ready":
          setState({ kind: "ready", summary: outcome.summary, resultId: outcome.resultId });
          return;
        case "terminal":
          setState(stateOfSummary(outcome.summary));
          // A terminal operation has no result read of its own, so a gap stage that still committed a
          // partial result is read from the step that published it.
          readStepResult("gaps", outcome.summary.steps.gaps);
          return;
        case "reconnecting_exhausted": {
          const last = outcome.summary ?? summaryRef.current;
          if (last !== null) {
            const failure = outcome.failures[outcome.failures.length - 1];
            setState({
              kind: "tracking",
              summary: last,
              reconnecting: {
                code: failure?.code ?? null,
                message: RECONNECTING,
                retryable: failure?.retryable ?? true,
              },
            });
            return;
          }
          const failure = outcome.failures[outcome.failures.length - 1];
          setState({
            kind: "failed",
            failure: { code: failure?.code ?? null, message: RECONNECTING, retryable: true },
          });
          return;
        }
      }
    },
    [readStepResult],
  );

  /**
   * Polls one operation and reports what it ended as.
   *
   * The handlers keep the newest summary, report a failed read without failing the operation, and
   * read the committed result once through the existing detail route, so `ready` is only reported
   * once the page holds the document it renders. A `401` ends the shell's session; every other
   * surfaced failure is reported with its own code.
   * @param runId Operation to follow.
   * @param signal Aborts the poll when the page goes away.
   */
  const follow = useCallback(
    async (runId: string, signal: AbortSignal): Promise<void> => {
      const active = client;
      if (active === null) {
        return;
      }
      const handlers: PollHandlers = {
        onSummary: (summary) => {
          summaryRef.current = summary;
          setState({ kind: "tracking", summary, reconnecting: null });
          // A child that already committed its result is read while the operation is still running,
          // so the advert's requirements can appear before the gap analysis finishes.
          readStepResult("job", summary.steps.job);
        },
        onStatusFailure: (failure) => {
          // The client owns the budget and keeps reading; a view keeps the summary it already has.
          setState((previous) =>
            previous.kind === "tracking"
              ? {
                  kind: "tracking",
                  summary: previous.summary,
                  reconnecting: {
                    code: failure.code,
                    message: RECONNECTING,
                    retryable: failure.retryable,
                  },
                }
              : previous,
          );
        },
        readResult: async (summary) => {
          const resultId = resultIdOf(summary);
          const signature = `gaps:${resultId}`;
          if (!readRef.current.has(signature)) {
            readRef.current.add(signature);
            await readChildResult("gaps", resultId);
          }
          return resultId;
        },
      };
      try {
        const outcome = await active.poll(runId, signal, handlers);
        if (signal.aborted) {
          return;
        }
        settle(outcome);
      } catch (error: unknown) {
        if (signal.aborted) {
          return;
        }
        if (error instanceof ApiError && error.status === 401) {
          onSessionExpired();
          return;
        }
        setState({ kind: "failed", failure: failureOf(error, RECONNECTING) });
      }
    },
    [client, onSessionExpired, readChildResult, readStepResult, settle],
  );

  /**
   * Starts one review operation under a replay key kept per selected snapshot pair.
   *
   * The key is minted once for the pair, so a repeated activation asks the server for the operation
   * it already reserved; the shared client joins the request in flight and this hook only avoids
   * following one receipt twice. A `404`/`405` proves the route is absent and is the caller's
   * fallback signal; every other refusal is reported with its own code and starts nothing else.
   * @returns `accepted`, `refused` or `unavailable`, as the caller's fallback decision needs.
   */
  const start = useCallback(async (): Promise<"accepted" | "refused" | "unavailable"> => {
    const active = client;
    const signal = lifeRef.current?.signal;
    if (
      active === null ||
      signal === undefined ||
      jobSourceId === null ||
      candidateSourceId === null
    ) {
      return "refused";
    }
    const signature = `${jobSourceId}|${candidateSourceId}`;
    const previous = keyRef.current;
    const key =
      previous !== null && previous.signature === signature ? previous.key : crypto.randomUUID();
    keyRef.current = { signature, key };
    startedRef.current = true;
    // An activation outdates any reattach still in flight: the learner asked for this operation, so
    // an older answer about the journey's previous one must not take the page over.
    reattachRef.current += 1;
    setNotice(null);
    setState({ kind: "starting" });
    try {
      const summary = await active.start(
        { kind: "review", jobSourceId, candidateSourceId },
        key,
        signal,
      );
      if (signal.aborted) {
        return "accepted";
      }
      if (joinedRef.current === summary) {
        // A second activation joined this start's own request; the first one already follows it.
        return "accepted";
      }
      joinedRef.current = summary;
      summaryRef.current = summary;
      setState(stateOfSummary(summary));
      await follow(summary.run_id, signal);
      return "accepted";
    } catch (error: unknown) {
      if (signal.aborted) {
        return "refused";
      }
      if (error instanceof ApiError && error.status === 401) {
        onSessionExpired();
        return "refused";
      }
      if (routeAbsent(error)) {
        setState({ kind: "unavailable" });
        return "unavailable";
      }
      setState({ kind: "failed", failure: failureOf(error, START_FAILED) });
      return "refused";
    }
  }, [client, candidateSourceId, follow, jobSourceId, onSessionExpired]);

  /**
   * Asks the server for one new attempt of the retryable outcome on screen.
   *
   * The retry route is the only way an attempt begins, a fresh key belongs to each explicit
   * activation and the new attempt is followed exactly as a start is. A refusal changes no state: the
   * outcome stays on screen with the server's typed message beside it, and a build without the retry
   * route keeps the correction path instead.
   */
  const retry = useCallback((): void => {
    const active = client;
    const summary = summaryRef.current;
    const signal = lifeRef.current?.signal;
    if (active === null || summary === null || signal === undefined) {
      return;
    }
    if (state.kind !== "terminal" || !state.failure.retryable) {
      return;
    }
    setNotice(null);
    setRetrying(true);
    void (async () => {
      try {
        const queued = await active.retry(summary.run_id, crypto.randomUUID(), signal);
        if (signal.aborted) {
          return;
        }
        summaryRef.current = queued;
        joinedRef.current = queued;
        setState(stateOfSummary(queued));
        await follow(queued.run_id, signal);
      } catch (error: unknown) {
        if (signal.aborted) {
          return;
        }
        if (error instanceof ApiError && error.status === 401) {
          onSessionExpired();
          return;
        }
        if (routeAbsent(error)) {
          setNotice({
            code: error instanceof ApiError ? error.code : null,
            message: RETRY_ABSENT,
            retryable: false,
          });
          return;
        }
        setNotice(failureOf(error, RETRY_FAILED));
      } finally {
        setRetrying(false);
      }
    })();
  }, [client, follow, onSessionExpired, state]);

  // Reattaching is the reload path: the browser kept no handle, so the journey's latest review
  // operation is read and adopted only when its pinned inputs name this exact selection. It never
  // starts anything, and one attempt per selection is made however often the page re-renders.
  useEffect(() => {
    if (!enabled || jobSourceId === null || candidateSourceId === null) {
      return;
    }
    if (jobSourceVersion === null || candidateSourceVersion === null) {
      return;
    }
    if (startedRef.current) {
      return;
    }
    const signature = `${jobSourceId}|${candidateSourceId}`;
    if (attachedRef.current === signature) {
      return;
    }
    const active = client;
    const signal = lifeRef.current?.signal;
    if (active === null || signal === undefined) {
      return;
    }
    attachedRef.current = signature;
    const attempt = reattachRef.current + 1;
    reattachRef.current = attempt;
    let settled = false;
    void (async () => {
      try {
        const latest = await active.latest("review", signal);
        if (signal.aborted || reattachRef.current !== attempt) {
          return;
        }
        if (
          latest === null ||
          !pinsSelection(
            latest,
            { id: jobSourceId, version: jobSourceVersion },
            { id: candidateSourceId, version: candidateSourceVersion },
          )
        ) {
          // No operation, or one that analysed another snapshot: this page stays idle and shows no
          // progress it did not cause, and the start control is the way forward.
          return;
        }
        joinedRef.current = latest;
        summaryRef.current = latest;
        setState(stateOfSummary(latest));
        readStepResult("job", latest.steps.job);
        await follow(latest.run_id, signal);
      } catch (error: unknown) {
        if (signal.aborted || reattachRef.current !== attempt) {
          return;
        }
        if (error instanceof ApiError && error.status === 401) {
          onSessionExpired();
          return;
        }
        // A failed reattach read adopts nothing and starts nothing. An absence never arrives here:
        // the client resolves the collection's scoped `404` as "no operation of this kind", so the
        // start's own answer remains what proves the route missing.
      }
    })().finally(() => {
      settled = true;
    });
    return () => {
      // An attempt that never finished is not an attachment: a remount may ask the route again.
      if (!settled && attachedRef.current === signature) {
        attachedRef.current = null;
      }
    };
  }, [
    client,
    candidateSourceId,
    candidateSourceVersion,
    enabled,
    follow,
    jobSourceId,
    jobSourceVersion,
    onSessionExpired,
    readStepResult,
  ]);

  // The summary is read from the state, never from the ref during render, so a render always shows
  // the summary that belongs to the state it renders.
  const summary =
    state.kind === "tracking" || state.kind === "ready" || state.kind === "terminal"
      ? state.summary
      : null;

  return { state, summary, notice, retrying, start, retry };
}
