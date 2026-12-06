/**
 * The one render the export page performs, reduced to the states the page can render.
 *
 * The hook owns the request lifecycle so the page owns only presentation: it sends one render for
 * the journey and plan version it was given, mints the request's replay key in memory, cancels the
 * request when those arguments change or the page unmounts, and reports exactly one state. Nothing
 * is retried automatically: a retry is the reader activating the page's own control, which is why
 * `retry` exists as a value beside the state.
 *
 * **One key per request.** `Idempotency-Key` is remembered against the request it belongs to — the
 * journey and the plan version — so a retry of the same request presents the key the server may
 * already have committed, while a changed plan version mints a new one. The key lives in a ref,
 * never in `localStorage`, a cookie or a URL, so nothing about the export survives the page.
 *
 * **Branches that are not failures.** A missing CSRF token is a waiting state rather than a request
 * this hook sends without proof, and the four typed refusals have their own states because a reader
 * acts on them differently: a refusal means sign in again, an absent plan version means there is
 * nothing to render yet, a stale version means the plan moved on, and an oversized export means the
 * server refused the note outright. None of them is a document.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, isNotFoundError } from "../../api/client";
import type { ApiErrorCode } from "../../api/client";
import { renderJourneyExport } from "../../api/export";
import type { ExportRenderResult } from "../../api/export";

/** What one failed render reported, as the page's error region renders it. */
export type ExportFailure = {
  /** Closed error code the failure reported, or null when the request never reached the server. */
  readonly code: ApiErrorCode | null;
  /** Whether the server said the same request may succeed later; false hides the retry control. */
  readonly retryable: boolean;
};

/** The states one render can put the export page in. */
export type ExportState =
  | {
      /** No CSRF token is held yet, so no render has been requested. */
      readonly kind: "waiting";
    }
  | {
      /** The render is in flight and nothing has been rendered from it yet. */
      readonly kind: "loading";
    }
  | {
      /** The render committed (or replayed) one artefact. */
      readonly kind: "ready";
      /** The committed document, its run and whether this call replayed an earlier commit. */
      readonly result: ExportRenderResult;
    }
  | {
      /** No journey, approved plan version or filed note under that version is visible. */
      readonly kind: "not_found";
    }
  | {
      /** The plan or the document projected for it moved on from the version asked for. */
      readonly kind: "stale";
    }
  | {
      /** The server refused an export that is larger than its budget; nothing was returned. */
      readonly kind: "oversized";
    }
  | {
      /** The session was refused, so this page cannot render any journey record. */
      readonly kind: "refused";
    }
  | {
      /** Any other failed or unreadable answer, with the typed code it reported. */
      readonly kind: "failed";
      /** What the failure reported, without the response's own text. */
      readonly failure: ExportFailure;
    };

/** Arguments of the render hook. */
export type JourneyExportReadArgs = {
  /** Journey identifier the caller already read from the account's own journey list. */
  readonly journeyId: string;
  /** Exact approved plan version to render, or null for the journey's active version. */
  readonly planVersion: number | null;
  /** The session's CSRF token, or null while no session view is held in memory. */
  readonly csrfToken: string | null;
};

/** What the page receives from the hook: one state and the explicit way to render again. */
export type JourneyExportReadResult = {
  /** The state to render; exactly one member of the union. */
  readonly state: ExportState;
  /** Repeats the same render request, presented with the same replay key. */
  readonly retry: () => void;
};

/** One settled render, remembered with the request it answered. */
type SettledRead = {
  /** Identity of the journey, plan version and attempt this answer belongs to. */
  readonly signature: string;
  /** The state that answer produced. */
  readonly state: ExportState;
};

/** The replay key one render request presents, remembered with the request it was minted for. */
type ReplayKey = {
  /** Identity of the request — journey and plan version — the key belongs to. */
  readonly request: string;
  /** Key the server may have committed this request under. */
  readonly key: string;
};

/**
 * Builds the identity of one read attempt.
 *
 * The signature is what makes the displayed state follow the request: a state is rendered only when
 * its signature matches the current journey, plan version and attempt, so an answer that arrives
 * after the arguments changed can never stand in for the newer read.
 * @param journeyId Journey the render addresses.
 * @param planVersion Plan version pin, or null for the active one.
 * @param attempt How many retries have been requested.
 * @returns A stable identity for that one read.
 */
function readSignature(journeyId: string, planVersion: number | null, attempt: number): string {
  return JSON.stringify([journeyId, planVersion, attempt]);
}

/**
 * Builds the identity of one render request, which is what the replay key belongs to.
 *
 * The attempt counter is deliberately absent: a retry of the same journey and version is the same
 * request for the server's purposes, and presenting a new key would ask it to render and file a
 * second artefact instead of returning the one it already committed.
 * @param journeyId Journey the render addresses.
 * @param planVersion Plan version pin, or null for the active one.
 * @returns A stable identity for that request across its retries.
 */
function requestSignature(journeyId: string, planVersion: number | null): string {
  return JSON.stringify([journeyId, planVersion]);
}

/**
 * Translates one caught failure into the state the page renders.
 *
 * Each refusal keeps its own state because the reader's next step differs; every other failure
 * keeps its typed code and retryability, and a thrown value that is not an `ApiError` — a dropped
 * connection — is reported as a retryable failure with no code.
 * @param error Value caught from the render, still unknown until narrowed here.
 * @returns The refused, absent, stale, oversized or failed state for that failure.
 */
function failureState(error: unknown): ExportState {
  // The branches are checked in the order the reader's recovery differs most.
  if (error instanceof ApiError) {
    // No session and a stale token both mean the reader must sign in before anything else.
    if (error.status === 401 || error.code === "UNAUTHENTICATED") {
      return { kind: "refused" };
    }
    // An identifier the scope cannot see is the absence of a plan version, not a broken request.
    if (isNotFoundError(error)) {
      return { kind: "not_found" };
    }
    // The version this page pinned is no longer the one the plan projects, so the identical request
    // would be refused again: repeating it is not the recovery, which is why it is not `failed`.
    if (error.code === "STALE_VERSION") {
      return { kind: "stale" };
    }
    // A 413 from this route is the export's own byte budget: a request body of one plan version
    // cannot exceed the transport's cap, so the only thing that can be too large is the note.
    if (error.code === "PAYLOAD_TOO_LARGE" || error.status === 413) {
      return { kind: "oversized" };
    }
    // Every other typed code keeps its code and its retryability; nothing is retried automatically.
    return { kind: "failed", failure: { code: error.code, retryable: error.retryable } };
  }
  // A dropped connection is not a server answer: it is reported as retryable, with no code.
  return { kind: "failed", failure: { code: null, retryable: true } };
}

/**
 * Renders one journey's export and reports the state the page renders.
 *
 * One render runs per journey, plan version, token and attempt. The effect's cleanup marks the read
 * cancelled and aborts its request, so a response that arrives after the arguments changed cannot
 * replace the newer read's state. A retry increments the attempt counter, which is the only way a
 * second render starts: mounting, re-rendering or navigating within the page never repeats it.
 * @param args Journey, the plan version pin and the session's CSRF token.
 * @returns The current state and the retry action.
 */
export function useJourneyExport(args: JourneyExportReadArgs): JourneyExportReadResult {
  const { journeyId, planVersion, csrfToken } = args;
  const [settled, setSettled] = useState<SettledRead | null>(null);
  const [attempt, setAttempt] = useState(0);
  const pendingKey = useRef<ReplayKey | null>(null);
  const signature = readSignature(journeyId, planVersion, attempt);
  // No answer for this attempt yet, so the state is waiting without a token and loading with one.
  // It is derived rather than assigned in the effect, so a retry never renders a stale artefact.
  const state: ExportState =
    settled?.signature === signature
      ? settled.state
      : csrfToken === null
        ? { kind: "waiting" }
        : { kind: "loading" };

  /**
   * Returns the replay key of one render request, minting it for the first attempt.
   * @param request Identity of the request the key belongs to.
   * @returns The key this request's attempts present.
   */
  const keyFor = useCallback((request: string): string => {
    const pending = pendingKey.current;
    if (pending !== null && pending.request === request) {
      return pending.key;
    }
    const key = crypto.randomUUID();
    pendingKey.current = { request, key };
    return key;
  }, []);

  useEffect(() => {
    // Steps: derive the request identity, mint or reuse its replay key, send one request, and record
    // the answer only while its signature is still the current one.
    // Without a token the request could only be refused, so nothing is sent until one is held.
    if (csrfToken === null) {
      return;
    }
    const controller = new AbortController();
    let cancelled = false;
    const request = requestSignature(journeyId, planVersion);

    void renderJourneyExport({
      journeyId,
      planVersion,
      csrfToken,
      idempotencyKey: keyFor(request),
      signal: controller.signal,
    })
      .then((result) => {
        if (cancelled) {
          return;
        }
        setSettled({ signature, state: { kind: "ready", result } });
      })
      .catch((error: unknown) => {
        if (cancelled) {
          return;
        }
        setSettled({ signature, state: failureState(error) });
      });

    return () => {
      cancelled = true;
      // Aborting rejects the pending request; its answer is not recorded because its signature is
      // now stale, and the effect never assigns a state that belongs to another read.
      controller.abort();
    };
  }, [journeyId, planVersion, attempt, signature, csrfToken, keyFor]);

  /**
   * Starts one fresh render of the same journey and plan version.
   * @returns Nothing; the attempt counter moves and the effect renders again under the same key.
   */
  const retry = useCallback((): void => {
    setAttempt((previous) => previous + 1);
  }, []);

  return { state, retry };
}
