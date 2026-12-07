/*
 * The Goal page's durable advert analysis: start it, follow it, reattach to it and read what it
 * committed (checklist INF-B03).
 *
 * One `AnalysisOperationClient` is built per journey and session token, so every read is scoped to
 * the caller's own journey and every unsafe write carries the session's CSRF token. The wait between
 * status reads is an injected `sleep`; the default schedules a real timer and clears it when the
 * signal aborts, so unmounting the page leaves no timer behind and the client itself stays clock-free.
 *
 * Five rules this hook exists to keep.
 *
 * 1. **A resume never starts an operation.** Reattaching asks the journey for its latest `job`
 *    operation and adopts it only when its pinned inputs name the exact saved advert on screen.
 *    Nothing is stored in the browser, so a reload has no handle to replay; the route is the only way
 *    back.
 * 2. **Only one operation is ever in hand.** `begin` refuses while an operation is starting, running,
 *    decided or ready, and it reuses one replay key per saved advert, so a repeated press asks the
 *    server for the operation it already reserved rather than for a second one.
 * 3. **A retry is the learner's own action.** `retry` calls the client's explicit retry once, under a
 *    fresh key, and only from the retryable outcome the server reported. Polling never retries.
 * 4. **`reread` is one status read.** It never starts and never retries; it asks the status route once
 *    and, if that answer is complete, reads the committed requirements the existing detail route
 *    publishes so the analysed block can render.
 * 5. **Only the requirements read is authoritative for a result.** `ready` is produced after the
 *    committed document was read, and the identifier read is the summary's own `result_run_id` when
 *    it names one, because that is the run the existing requirements route addresses.
 *
 * A `404` or `405` from `start` or `retry` means this build does not serve the additive route, so
 * the hook reports `unavailable` and the caller keeps its existing analysis path. A `404` from
 * `latest` is a different answer and never reaches this hook as a failure: the contract publishes it
 * when the journey holds no operation of that kind, the client resolves that absence, and the page
 * stays idle without starting anything. Every other failure is reported with its closed code and
 * never retried here.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError } from "../../api/client";
import { AnalysisOperationClient } from "../analysis/analysisOperationClient";
import type { PollHandlers, PollOutcome } from "../analysis/analysisOperationClient";
import type { AnalysisOperationSummary } from "../analysis/analysisProgress";
import { readJobRequirements } from "./roleAnalysis";
import type { JobRequirements } from "./roleAnalysis";

/**
 * One state the advert half of Goal renders, discriminated by `kind`.
 *
 * `unavailable` is not a failure: it is the additive route answering that it is not there, which
 * tells the caller to keep its existing path. `ready` is reached only after the committed
 * requirements document was read, and it carries the result identifier that document belongs to.
 */
export type AdvertProgressState =
  | { readonly kind: "idle" }
  | { readonly kind: "starting" }
  | { readonly kind: "running"; readonly summary: AnalysisOperationSummary }
  | { readonly kind: "retryable"; readonly summary: AnalysisOperationSummary }
  | { readonly kind: "timeout"; readonly summary: AnalysisOperationSummary }
  | {
      readonly kind: "ready";
      readonly summary: AnalysisOperationSummary;
      readonly resultId: string;
    }
  | { readonly kind: "unavailable" }
  | { readonly kind: "failed"; readonly code: string | null };

/**
 * The wait and attempt schedule a caller may inject, so a test drives the poll without a timer.
 *
 * A browser passes neither and the hook schedules its own bounded waits.
 */
export type AdvertProgressTiming = {
  /** Wait between status reads; resolves when the delay elapsed or the signal aborted. */
  readonly sleep?: (ms: number, signal: AbortSignal) => Promise<void>;
  /** Schedule of waits, whose length is also the reconnection budget. */
  readonly backoffMs?: readonly number[];
};

/** Options one advert-progress hook is built with. */
export type AdvertProgressOptions = AdvertProgressTiming & {
  /** Journey every operation read and write is scoped to. */
  readonly journeyId: string;
  /** Session token, or null before the shell knows one; no client exists without it. */
  readonly csrfToken: string | null;
  /** The saved advert the page's goal names, which is what a reattach must match. */
  readonly savedAdvertId: string | null;
  /** Whether reattaching may run at all; a caller passes true once the session is known. */
  readonly enabled: boolean;
};

/** What one mounted hook returns to the caller. */
export type AdvertProgress = {
  /** The state the advert half renders from. */
  readonly state: AdvertProgressState;
  /** The committed requirements document, once a `ready` state has read it. */
  readonly result: JobRequirements | null;
  /** Starts the job analysis of one saved advert, unless an operation is already in hand. */
  begin(sourceId: string): void;
  /** Asks the server for one new attempt of a retryable outcome, then follows it. */
  retry(): void;
  /** Reads the operation's status once, without starting or retrying anything. */
  reread(): void;
};

/**
 * Waits on a real timer, resolving at once when the signal aborts.
 *
 * The client owns the attempt budget, so an aborted wait resolves rather than rejects: the loop then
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
    // The timer is created before the listener, so an abort can always clear it; the callback fires
    // only after this line, so the reference below is initialised by the time either path runs.
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, Math.max(0, ms));
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

/**
 * Reports whether one failure means the additive route is not deployed in this build.
 * @param error Value caught from a start, latest or retry call.
 * @returns True for the two statuses a missing route answers with.
 */
function routeAbsent(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 404 || error.status === 405);
}

/**
 * Reduces one failure to the closed code a caller quotes, or null when no response arrived.
 * @param error Value caught from a call.
 * @returns The typed code, or null for a request that never reached the server.
 */
function failureCode(error: unknown): string | null {
  return error instanceof ApiError ? error.code : null;
}

/**
 * Reports whether one summary is a job operation of the exact saved advert the page names.
 * @param summary Summary the latest-by-kind route answered with.
 * @param sourceId `source:<uuid7>` identifier of the saved advert on screen.
 * @returns True when the summary is that advert's own operation.
 */
function pinsSource(summary: AnalysisOperationSummary, sourceId: string): boolean {
  return (
    summary.kind === "job" &&
    summary.inputs.some((input) => input.source_id === sourceId)
  );
}

/**
 * Reads the operative run a completed summary's result belongs to.
 *
 * A summary that names a separate committed run is the one the existing requirements route addresses;
 * otherwise the operation's own run is that run.
 * @param summary Completed operation summary.
 * @returns The result run identifier to read and to report.
 */
function resultIdOf(summary: AnalysisOperationSummary): string {
  return summary.result_run_id ?? summary.run_id;
}

/**
 * Maps one summary onto the state a view renders while the operation is followed.
 *
 * A running or queued operation is `running`; a complete one stays `running` until its result was
 * read, because completeness is not the same fact as a readable result. A decided operation is
 * `retryable` when the server offers one, and `failed` with the server's own code otherwise.
 * @param summary Summary the status route published.
 * @returns The state that summary stands for.
 */
function stateOfSummary(summary: AnalysisOperationSummary): AdvertProgressState {
  switch (summary.state) {
    case "queued":
    case "running":
    case "complete":
      return { kind: "running", summary };
    case "partial":
    case "needs_input":
    case "failed":
    case "interrupted":
      return summary.retryable
        ? { kind: "retryable", summary }
        : { kind: "failed", code: summary.error_code ?? null };
  }
}

/**
 * Reports whether a state means an operation is already in hand.
 * @param kind Kind of the current advert-progress state.
 * @returns True while nothing may start another operation.
 */
function inHand(kind: AdvertProgressState["kind"]): boolean {
  return (
    kind === "starting" ||
    kind === "running" ||
    kind === "retryable" ||
    kind === "timeout" ||
    kind === "ready"
  );
}

/**
 * Follows one durable job operation on the Goal page.
 *
 * The hook owns no storage, no clock and no timer of its own beyond the injected wait. Every read is
 * cancelled with the component's own signal, so an unmounted page makes no further request and
 * reports no further state.
 * @param options Journey, session token, the saved advert on screen, whether to reattach and the
 * injected wait and schedule.
 * @returns The current state, the committed result once ready, and the three explicit actions.
 */
export function useAdvertProgress(options: AdvertProgressOptions): AdvertProgress {
  const { journeyId, csrfToken, savedAdvertId, enabled } = options;
  const sleep = options.sleep;
  const backoffMs = options.backoffMs;
  const [state, setState] = useState<AdvertProgressState>({ kind: "idle" });
  const [result, setResult] = useState<JobRequirements | null>(null);
  /** Newest summary this hook delivered, which a retry and a reread address. */
  const summaryRef = useRef<AnalysisOperationSummary | null>(null);
  /** The committed document the result read returned, before the state reports ready. */
  const resultRef = useRef<JobRequirements | null>(null);
  /** Whether this mounted hook ever started an operation, which stops a reattach afterwards. */
  const startedRef = useRef(false);
  /** Saved advert a reattach was attempted for, so a re-render never asks twice. */
  const attachedRef = useRef<string | null>(null);
  /** The reattach attempt in hand, so an answer from an older attempt changes nothing. */
  const reattachRef = useRef(0);
  /** The mounted component's own abort signal, replaced only when the component remounts. */
  const lifeRef = useRef<AbortController | null>(null);
  /** The replay key of the saved advert a start belongs to, minted on its first press. */
  const keyRef = useRef<{ sourceId: string; key: string } | null>(null);

  const client = useMemo(
    () =>
      csrfToken === null
        ? null
        : new AnalysisOperationClient({
            journeyId,
            csrfToken,
            sleep: sleep ?? timerSleep,
            ...(backoffMs === undefined ? {} : { backoffMs }),
          }),
    [journeyId, csrfToken, sleep, backoffMs],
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
   * Reports one poll outcome, or nothing at all when the caller aborted.
   *
   * A spent reconnection budget is a transport outcome, so the last summary the hook delivered is
   * reported as `timeout` — the operation itself is unchanged and one explicit reread may still
   * succeed. Only a budget spent with no summary at all leaves the operation's state unknown, which
   * is reported as a failure with the last read's own code.
   * @param outcome The closed outcome the client returned.
   */
  const settle = useCallback((outcome: PollOutcome): void => {
    switch (outcome.kind) {
      case "aborted":
        return;
      case "ready":
        setResult(resultRef.current);
        setState({ kind: "ready", summary: outcome.summary, resultId: outcome.resultId });
        return;
      case "terminal":
        setState(
          outcome.summary.retryable
            ? { kind: "retryable", summary: outcome.summary }
            : { kind: "failed", code: outcome.summary.error_code ?? null },
        );
        return;
      case "reconnecting_exhausted": {
        const last = outcome.summary ?? summaryRef.current;
        if (last !== null) {
          setState({ kind: "timeout", summary: last });
          return;
        }
        const failure = outcome.failures[outcome.failures.length - 1];
        setState({ kind: "failed", code: failure?.code ?? null });
        return;
      }
    }
  }, []);

  /**
   * Polls one operation and reports what it ended as.
   *
   * The handlers keep the newest summary and read the committed requirements once, through the
   * existing requirements route, using the result run the summary names. A failed status read is a
   * reconnection the client retries; it is never rendered as a failed operation here.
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
          setState(stateOfSummary(summary));
        },
        onStatusFailure: () => {
          // The client owns the reconnection budget and keeps the last summary; a view keeps showing
          // that summary, because a failed read says nothing about the operation itself.
        },
        readResult: async (summary) => {
          const resultId = resultIdOf(summary);
          const document = await readJobRequirements({ journeyId, runId: resultId });
          resultRef.current = document;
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
        setState({ kind: "failed", code: failureCode(error) });
      }
    },
    [client, journeyId, settle],
  );

  /**
   * Starts one job analysis under a replay key kept per saved advert.
   *
   * The key is minted once for the advert, so a repeated press replays the operation the server
   * already reserved instead of asking for a second one. No start is sent while an operation is
   * already in hand.
   * @param sourceId `source:<uuid7>` identifier of the saved advert to analyse.
   */
  const begin = useCallback(
    (sourceId: string): void => {
      const active = client;
      const signal = lifeRef.current?.signal;
      if (active === null || signal === undefined || inHand(state.kind)) {
        return;
      }
      // Keep one replay key per saved advert: a second press asks the server for the operation it
      // already reserved rather than for a second one.
      const previous = keyRef.current;
      const key =
        previous !== null && previous.sourceId === sourceId ? previous.key : crypto.randomUUID();
      keyRef.current = { sourceId, key };
      startedRef.current = true;
      // A start invalidates any reattach still in flight: the learner asked for this operation, so an
      // older answer about the journey's previous one must not take the page over.
      reattachRef.current += 1;
      setState({ kind: "starting" });
      void (async () => {
        try {
          const summary = await active.start({ kind: "job", sourceId }, key, signal);
          if (signal.aborted) {
            return;
          }
          summaryRef.current = summary;
          setState(stateOfSummary(summary));
          await follow(summary.run_id, signal);
        } catch (error: unknown) {
          if (signal.aborted) {
            return;
          }
          if (routeAbsent(error)) {
            setState({ kind: "unavailable" });
            return;
          }
          setState({ kind: "failed", code: failureCode(error) });
        }
      })();
    },
    [client, follow, state.kind],
  );

  /**
   * Asks the server for one new attempt of the retryable outcome on screen.
   *
   * The retry route is the only way an attempt begins, a fresh key belongs to each explicit action,
   * and the new attempt is followed exactly as a start is. No retry exists without this call.
   */
  const retry = useCallback((): void => {
    const active = client;
    const summary = summaryRef.current;
    const signal = lifeRef.current?.signal;
    if (active === null || summary === null || signal === undefined || state.kind !== "retryable") {
      return;
    }
    setState({ kind: "starting" });
    void (async () => {
      try {
        const queued = await active.retry(summary.run_id, crypto.randomUUID(), signal);
        if (signal.aborted) {
          return;
        }
        summaryRef.current = queued;
        setState(stateOfSummary(queued));
        await follow(queued.run_id, signal);
      } catch (error: unknown) {
        if (signal.aborted) {
          return;
        }
        if (routeAbsent(error)) {
          setState({ kind: "unavailable" });
          return;
        }
        setState({ kind: "failed", code: failureCode(error) });
      }
    })();
  }, [client, follow, state.kind]);

  /**
   * Reads the followed operation's status once.
   *
   * A status that is still running replaces the shown summary; a complete one authorises one read of
   * the committed requirements through the existing route, and only then is `ready` reported. No
   * start and no retry is ever sent from here.
   */
  const reread = useCallback((): void => {
    const active = client;
    const summary = summaryRef.current;
    const signal = lifeRef.current?.signal;
    if (active === null || summary === null || signal === undefined) {
      return;
    }
    void (async () => {
      try {
        const latest = await active.readStatus(summary.run_id, signal);
        if (signal.aborted) {
          return;
        }
        summaryRef.current = latest;
        setState(stateOfSummary(latest));
        if (latest.state !== "complete") {
          return;
        }
        const resultId = resultIdOf(latest);
        const document = await readJobRequirements({ journeyId, runId: resultId });
        if (signal.aborted) {
          return;
        }
        resultRef.current = document;
        setResult(document);
        setState({ kind: "ready", summary: latest, resultId });
      } catch (error: unknown) {
        if (signal.aborted) {
          return;
        }
        setState({ kind: "failed", code: failureCode(error) });
      }
    })();
  }, [client, journeyId]);

  // Reattaching is the reload path: the browser kept no handle, so the latest job operation of the
  // journey is read and adopted only when its pinned inputs name this exact saved advert. It never
  // starts anything, and one attempt per saved advert is made however many times the page re-renders.
  useEffect(() => {
    if (!enabled || savedAdvertId === null || startedRef.current) {
      return;
    }
    if (attachedRef.current === savedAdvertId) {
      return;
    }
    const active = client;
    const signal = lifeRef.current?.signal;
    if (active === null || signal === undefined) {
      return;
    }
    attachedRef.current = savedAdvertId;
    const attempt = reattachRef.current + 1;
    reattachRef.current = attempt;
    let settled = false;
    void (async () => {
      try {
        const latest = await active.latest("job", signal);
        if (signal.aborted || reattachRef.current !== attempt) {
          return;
        }
        if (latest === null || !pinsSource(latest, savedAdvertId)) {
          return;
        }
        summaryRef.current = latest;
        setState(stateOfSummary(latest));
        await follow(latest.run_id, signal);
      } catch (error: unknown) {
        if (signal.aborted || reattachRef.current !== attempt) {
          return;
        }
        // An absent operation is resolved by the client and never reaches this handler, so whatever
        // arrives here is a real read failure: the page reports its code and starts nothing.
        setState({ kind: "failed", code: failureCode(error) });
      }
    })().finally(() => {
      settled = true;
    });
    return () => {
      // An attempt that never finished is not an attachment: a remount may ask the route again.
      if (!settled && attachedRef.current === savedAdvertId) {
        attachedRef.current = null;
      }
    };
  }, [client, enabled, follow, savedAdvertId]);

  return { state, result, begin, retry, reread };
}
