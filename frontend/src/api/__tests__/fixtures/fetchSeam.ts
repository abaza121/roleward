/**
 * The fetch seam the goal-layer contract tests record their requests through.
 *
 * The workspace has no MSW and this card may not add one, so a test installs a `vi.fn` in place of
 * the global `fetch` exactly as `src/api/client.test.ts` does: nothing reaches the network, every
 * request is recorded with its URL, method, headers and parsed body, and each answer is the
 * response the test built from the house envelope builders.
 *
 * A request with no answer left behind it rejects like a dropped connection, so a module that made
 * a second request, or a request in an unexpected order, fails the test instead of quietly reading
 * an answer meant for another call.
 */
import { vi } from "vitest";

/** One request the seam under test made, as the assertions need to see it. */
export type RecordedRequest = {
  /** Path the module requested, including the `/api/v1` prefix and any query string. */
  readonly url: string;
  /** Upper-case HTTP method. */
  readonly method: string;
  /** Headers the module sent, readable case-insensitively. */
  readonly headers: Headers;
  /** Parsed JSON body, or `undefined` when the request carried none. */
  readonly body: unknown;
};

/** The installed stub and the recorded requests it received. */
export type FetchSeam = {
  /** The mock installed as the global `fetch`; `vitest` resets it between tests. */
  readonly fetchMock: ReturnType<typeof vi.fn<typeof fetch>>;
  /** Every request the module made, in the order it made them. */
  readonly requests: readonly RecordedRequest[];
  /**
   * Reads one recorded request.
   * @param index Position of the request in the recorded order.
   * @returns That request's URL, method, headers and body.
   */
  requestAt(index: number): RecordedRequest;
};

/**
 * Installs a sequential fetch stub over the global `fetch`.
 *
 * Each answer is returned once, in the order it was passed, which is what makes "exactly one
 * same-origin request" provable: a second request finds no answer and rejects.
 * @param answers Responses to return, in the order the module is expected to ask for them.
 * @returns The installed stub and a live view of the requests it received.
 */
export function installFetch(...answers: readonly Response[]): FetchSeam {
  const pending = [...answers];
  const recorded: RecordedRequest[] = [];
  const fetchMock = vi.fn<typeof fetch>((input, init) => {
    const rawBody = init?.body;
    recorded.push({
      url: String(input),
      method: (init?.method ?? "GET").toUpperCase(),
      headers: new Headers(init?.headers),
      body: typeof rawBody === "string" ? (JSON.parse(rawBody) as unknown) : undefined,
    });
    const answer = pending.shift();
    if (answer === undefined) {
      return Promise.reject(new Error(`unexpected request ${String(input)}`));
    }
    return Promise.resolve(answer);
  });
  vi.stubGlobal("fetch", fetchMock);
  return {
    fetchMock,
    requests: recorded,
    requestAt(index: number): RecordedRequest {
      const request = recorded[index];
      if (request === undefined) {
        throw new Error(`no request was recorded at index ${index}`);
      }
      return request;
    },
  };
}

/**
 * Resolves with the rejection reason of a promise expected to fail.
 * @param promise Request promise that must reject.
 * @returns The rejection reason, still `unknown` until a test narrows it.
 */
export async function rejectionOf(promise: Promise<unknown>): Promise<unknown> {
  try {
    await promise;
  } catch (reason: unknown) {
    return reason;
  }
  throw new Error("expected the request to fail, but it resolved");
}
