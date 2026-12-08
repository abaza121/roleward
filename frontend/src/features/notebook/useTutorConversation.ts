/**
 * The persistent tutor conversation behind `TutorChat`: the restored exchange, the turns this page
 * commits, and the one provisional answer in flight.
 *
 * **One authority per answer.** A streamed `text_delta` is collected into `pending.provisional` and
 * rendered as provisional text only. It is never appended to the transcript and never treated as an
 * answer: the committed turn, with its citations and its assistance metadata, comes from the
 * terminal `completed` frame's own `turn`, and from nowhere else. When the stream ends without a
 * terminal frame or fails to read, the hook polls `readTutorTurnOperation` until the state leaves
 * `running` and takes its turn, retained draft or typed code from that document.
 *
 * **The learner's text survives a refusal.** A message is shown once, with the turn index the
 * session expected, from the moment the server accepts it. If the start is refused, the operation
 * fails or is interrupted, the learner's message stays as a settled entry beside the typed failure,
 * and a control puts its exact text back into the composer so nothing has to be retyped.
 *
 * **Assistance is requested, never assumed.** The hint and direct-solution controls arm the *next*
 * turn's `requested_assistance`, and the disarm control clears it. The answer's own `assistance` is
 * what the transcript shows. A committed answer the server classified as `hints` or
 * `direct_solution` records the matching `hint_viewed` or `solution_viewed` exposure once, with the
 * session's lesson version and objective; the replay key is remembered per turn so a repeated view
 * can never append a second exposure.
 *
 * **A mode is assistance plus a visible message.** The worked example and the timed mock interview
 * have no field of their own to travel in: the payload is frozen and carries only a message and an
 * assistance level. Each control therefore composes one fixed message into the learner's own
 * composer — the box the learner reads and edits — and the worked example also arms
 * `direct_solution`. Nothing is submitted by composing, so the exact text is always the text the
 * learner can see before pressing Send, and no mode is inferred from anything the learner did not
 * write.
 *
 * **Nothing is stored in the browser.** The restored exchange and the retained draft are the
 * session start's own response, so a reload rebuilds them by asking the server again; the replay
 * keys this hook mints live in refs for the life of the component. One request is in flight at a
 * time, guarded by a ref as well as by the pending state, because two submissions in one render
 * tick would otherwise both pass the state check.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import {
  readTutorTurnOperation,
  recordSessionExposure,
  startTutorTurn,
  streamTutorTurn,
} from "../../api/sessions";
import type {
  AssistanceLevel,
  ExposureKind,
  SessionDraft,
  TutorStreamFrame,
  TutorTurn,
  TutorTurnAccepted,
} from "../../api/sessions";
import { toFailureInfo } from "./notebookFailure";
import { MOCK_INTERVIEW_REQUEST, WORKED_EXAMPLE_REQUEST } from "./tutorModes";
import type { FailureInfo } from "./useNotebookSources";

/** One entry the transcript renders, in the order the conversation happened. */
export type ChatEntry =
  | {
      /** A learner turn: the message and the one-based index the session gave it. */
      readonly kind: "learner";
      /** The message exactly as it was committed. */
      readonly text: string;
      /** One-based position of the learner's turn in the session. */
      readonly index: number;
      /** True when this entry was restored from the session start's response. */
      readonly restored: boolean;
    }
  | {
      /** A committed tutor turn with its citations and assistance metadata. */
      readonly kind: "tutor";
      /** The turn exactly as the server committed it. */
      readonly turn: TutorTurn;
      /** True when this entry was restored from the session start's response. */
      readonly restored: boolean;
    }
  | {
      /** A retained draft the session or an interrupted operation published. */
      readonly kind: "draft";
      /** The draft exactly as it was saved, including whether the stream was cut short. */
      readonly draft: SessionDraft;
      /** True when this entry was restored from the session start's response. */
      readonly restored: boolean;
    }
  | {
      /** A message the server refused or could not commit; its text is kept here. */
      readonly kind: "refused";
      /** The learner's message, exactly as typed. */
      readonly text: string;
      /** The turn index the session expected for it. */
      readonly index: number;
      /** The assistance that was requested with it. */
      readonly assistance: AssistanceLevel;
      /** What the refusal reported. */
      readonly failure: FailureInfo;
    };

/** Which request the provisional answer is waiting on. */
export type PendingPhase = "sending" | "streaming" | "polling";

/** The one turn in flight: the learner's message and the provisional text received so far. */
export type PendingTurn = {
  /** The learner's message, exactly as typed. */
  readonly text: string;
  /** The turn index the session is expected to give it, or did give it. */
  readonly index: number;
  /** The assistance requested with the message. */
  readonly assistance: AssistanceLevel;
  /** Which request is in flight, so the page can say what it is waiting for. */
  readonly phase: PendingPhase;
  /** Provisional delta text; never authoritative and never appended to the transcript. */
  readonly provisional: string;
};

/** Assistance the controls may arm: a hint, the direct solution or an unassisted turn. */
export type RequestedAssistance = "unassisted" | "hints" | "direct_solution";

/** Options the page supplies to the conversation. */
export type UseTutorConversationOptions = {
  /** Session the turns belong to, from the session start's own response. */
  readonly sessionId: string;
  /** Session token every unsafe turn and exposure call carries in `X-CSRF-Token`. */
  readonly csrfToken: string;
  /** Exact lesson version the session pinned, recorded on each exposure. */
  readonly lessonVersion: number;
  /** Objective the lesson pins, recorded on each exposure. */
  readonly objectiveId: string;
  /** The last committed turn the session start returned, or null when it returned none. */
  readonly lastTurn: TutorTurn | null;
  /** The retained draft the session start returned, or null when it retained none. */
  readonly draft: SessionDraft | null;
  /** Whether the session start's own response reported that it resumed a session. */
  readonly resumed: boolean;
};

/** Everything `TutorChat` renders and the actions its controls offer. */
export type TutorConversationModel = {
  /** The transcript: restored entries first, then every turn and refusal this page settled. */
  readonly entries: readonly ChatEntry[];
  /** The one turn in flight, or null when nothing is. */
  readonly pending: PendingTurn | null;
  /** The learner's composer text, as typed. */
  readonly composer: string;
  /** The assistance armed for the next message. */
  readonly requestedAssistance: RequestedAssistance;
  /** One sentence for the polite live region, or null when there is nothing new to say. */
  readonly notice: string | null;
  /** True while a turn is being sent, streamed or polled. */
  readonly busy: boolean;
  /** Replaces the composer text without sending it. */
  readonly setComposer: (text: string) => void;
  /** Arms a hint or the direct solution for the next message. */
  readonly requestAssistance: (level: Exclude<RequestedAssistance, "unassisted">) => void;
  /** Clears the armed assistance so the next message is unassisted. */
  readonly cancelAssistance: () => void;
  /**
   * Puts the worked-example request in the composer and arms the direct solution for it.
   *
   * The composed text is the exact message Send would submit; nothing is sent by composing.
   */
  readonly composeWorkedExample: () => void;
  /**
   * Puts the mock-interview question request in the composer and clears any armed assistance.
   *
   * The composed text is the exact message Send would submit; nothing is sent by composing.
   */
  readonly composeMockInterview: () => void;
  /** Writes one sentence into the conversation's single status region. */
  readonly announce: (notice: string) => void;
  /** Sends the composer text as the next turn at the index the session expects. */
  readonly send: () => void;
  /** Puts one refused message back into the composer without sending it. */
  readonly restoreMessage: (text: string) => void;
};

/** Sentence the live region shows while a message is waiting for the server to accept it. */
const SENDING_NOTICE = "Sending your message; the turn has not been committed yet.";

/** Sentence the live region shows while provisional text is arriving. */
const STREAMING_NOTICE =
  "The tutor is answering. The text below is provisional and is not a committed answer.";

/** Sentence the live region shows while the operation status is being polled. */
const POLLING_NOTICE =
  "The answer stream ended before a validated answer, so the operation status is being read until it settles.";

/** How long one polling fallback waits between status reads. */
const POLL_INTERVAL_MS = 250;

/** What the live region says when a hint's view was recorded. */
const HINT_RECORDED = "The hint view was recorded.";

/** What the live region says when a direct solution's view was recorded. */
const SOLUTION_RECORDED = "The direct-solution view was recorded.";

/** Fixed sentence a failed exposure shows before the server's own message. */
const EXPOSURE_FALLBACK = "The view could not be recorded.";

/** Fixed sentence a refused start shows before the server's own message. */
const START_FALLBACK = "Your message was not accepted; its text is still on the page.";

/** Fixed sentence a failed operation read shows before the server's own message. */
const OPERATION_FALLBACK = "The tutor's answer could not be read.";

/**
 * Builds the entries a session start's own response restores.
 *
 * A committed last turn is restored as its own role, and an interrupted tutor draft is restored as
 * a labelled draft. A learner's unsent draft is seeded into the composer instead, because it is the
 * message the learner had not sent yet and showing it twice would be one message in two places.
 * @param lastTurn The last committed turn the response carried, or null.
 * @param draft The retained draft the response carried, or null.
 * @returns The entries the transcript opens with.
 */
function restoredEntries(
  lastTurn: TutorTurn | null,
  draft: SessionDraft | null,
): readonly ChatEntry[] {
  const entries: ChatEntry[] = [];
  if (lastTurn !== null) {
    entries.push(
      lastTurn.role === "tutor"
        ? { kind: "tutor", turn: lastTurn, restored: true }
        : { kind: "learner", text: lastTurn.text, index: lastTurn.index, restored: true },
    );
  }
  // Only a tutor draft is provisional text the session kept; the learner's own unsent message is
  // restored into the composer by the caller's initial value instead.
  if (draft !== null && draft.role === "tutor") {
    entries.push({ kind: "draft", draft, restored: true });
  }
  return entries;
}

/**
 * Builds the sentence the live region opens with after a resume.
 * @param resumed The session start's own `resumed` member.
 * @param lastTurn The last committed turn it restored, or null.
 * @param draft The retained draft it restored, or null.
 * @returns The sentence to announce, or null when the session is a new one.
 */
function openingNotice(
  resumed: boolean,
  lastTurn: TutorTurn | null,
  draft: SessionDraft | null,
): string | null {
  if (!resumed) {
    return "This session is new. Your messages and the tutor's answers appear here as they commit.";
  }
  const restored: string[] = [];
  if (lastTurn !== null) {
    restored.push(`the last committed turn at index ${String(lastTurn.index)}`);
  }
  if (draft?.role === "learner") {
    restored.push("your unsent message in the composer");
  } else if (draft !== null) {
    restored.push("an interrupted tutor draft");
  }
  return restored.length === 0
    ? "Your previous session was resumed; the server restored no turn and no draft."
    : `Your previous session was resumed: ${restored.join(" and ")} came from the session's own record.`;
}

/**
 * Reads the initial composer text a retained learner draft supplies.
 * @param draft The retained draft the session start returned, or null.
 * @returns The draft text when it is the learner's unsent message, otherwise an empty string.
 */
function initialComposer(draft: SessionDraft | null): string {
  return draft !== null && draft.role === "learner" ? draft.text : "";
}

/**
 * Waits one polling interval, releasing early when the caller aborts.
 * @param signal Abort signal that cancels the wait.
 * @returns A promise resolved after the interval or on abort.
 */
function waitForInterval(signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, POLL_INTERVAL_MS);
    signal.addEventListener(
      "abort",
      () => {
        clearTimeout(timer);
        resolve();
      },
      { once: true },
    );
  });
}

/**
 * Names the exposure one assisted answer's view records.
 * @param assistance The assistance the server recorded on the committed turn.
 * @returns The matching exposure kind, or null for an unassisted or unknown answer.
 */
function exposureFor(assistance: AssistanceLevel): ExposureKind | null {
  if (assistance === "hints") {
    return "hint_viewed";
  }
  if (assistance === "direct_solution") {
    return "solution_viewed";
  }
  return null;
}

/**
 * Holds the conversation, the composer and the turn in flight.
 * @param options The session identity, its pinned lesson and the exchange the start restored.
 * @returns The transcript, the pending turn, the composer, the armed assistance and the actions.
 */
export function useTutorConversation(
  options: UseTutorConversationOptions,
): TutorConversationModel {
  const [entries, setEntries] = useState<readonly ChatEntry[]>(() =>
    restoredEntries(options.lastTurn, options.draft),
  );
  const [pending, setPending] = useState<PendingTurn | null>(null);
  const [composer, setComposerValue] = useState(() => initialComposer(options.draft));
  const [requestedAssistance, setRequestedAssistance] =
    useState<RequestedAssistance>("unassisted");
  const [nextIndex, setNextIndex] = useState(() => (options.lastTurn?.index ?? 0) + 1);
  const [notice, setNotice] = useState<string | null>(() =>
    openingNotice(options.resumed, options.lastTurn, options.draft),
  );

  // One request in flight at a time, one replay key ring for turn submissions and one for the
  // exposures a view records; all of them live only for the life of this component.
  const inFlight = useRef(false);
  const turnKeys = useRef(new Map<string, string>());
  const exposureKeys = useRef(new Map<string, string>());
  const controller = useRef<AbortController | null>(null);
  const mounted = useRef(true);

  // A turn that outlives the page must neither write state nor keep a request open; the flag is
  // set again on mount so the development double-mount cannot leave it stuck false.
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      controller.current?.abort();
    };
  }, []);

  const setComposer = useCallback((text: string): void => {
    setComposerValue(text);
  }, []);

  const requestAssistance = useCallback(
    (level: Exclude<RequestedAssistance, "unassisted">): void => {
      setRequestedAssistance(level);
      setNotice(
        level === "hints"
          ? "A hint will be requested with your next message. No hint is shown until the tutor answers."
          : "The direct solution will be requested with your next message. Nothing is revealed until the tutor answers.",
      );
    },
    [],
  );

  const cancelAssistance = useCallback((): void => {
    setRequestedAssistance("unassisted");
    setNotice("The next message will be sent without a hint or the direct solution.");
  }, []);

  const restoreMessage = useCallback((text: string): void => {
    // The refused entry stays in the transcript; this only makes its text editable again.
    setComposerValue(text);
    setNotice("The refused message is back in the composer; nothing has been sent again.");
  }, []);

  const composeWorkedExample = useCallback((): void => {
    // The message and the armed assistance are one request: the payload cannot carry a mode, so the
    // mode *is* this text plus `direct_solution`. Nothing is submitted here.
    setComposerValue(WORKED_EXAMPLE_REQUEST);
    setRequestedAssistance("direct_solution");
    setNotice(
      "The exact worked-example request is in your message box and the direct solution is armed "
        + "for it. Nothing has been sent; read the text, then send it yourself.",
    );
  }, []);

  const composeMockInterview = useCallback((): void => {
    // The mock asks for a question, so no hint or solution is armed for it; a later answer is the
    // learner's own message and is sent exactly as typed.
    setComposerValue(MOCK_INTERVIEW_REQUEST);
    setRequestedAssistance("unassisted");
    setNotice(
      "The exact mock-interview question request is in your message box and no assistance is "
        + "armed for it. Nothing has been sent; send it yourself when you are ready.",
    );
  }, []);

  const announce = useCallback((notice: string): void => {
    setNotice(notice);
  }, []);

  const send = useCallback((): void => {
    const message = composer.trim();
    // A blank message, a waiting turn or a missing session has nothing the route would accept; the
    // control that calls this is disabled for the first two, and the session is always present.
    if (message === "" || pending !== null || inFlight.current) {
      return;
    }
    const expected = nextIndex;
    const assistance: AssistanceLevel = requestedAssistance;
    const signature = JSON.stringify([options.sessionId, expected, message, assistance]);
    let replayKey = turnKeys.current.get(signature);
    if (replayKey === undefined) {
      replayKey = crypto.randomUUID();
      turnKeys.current.set(signature, replayKey);
    }
    const abort = new AbortController();
    controller.current = abort;
    inFlight.current = true;
    setPending({ text: message, index: expected, assistance, phase: "sending", provisional: "" });
    setComposerValue("");
    setRequestedAssistance("unassisted");
    setNotice(SENDING_NOTICE);

    /** Releases the one-request guard once this turn has settled. */
    const settle = (): void => {
      inFlight.current = false;
      controller.current = null;
    };

    /**
     * Appends the committed turn and releases the provisional block.
     * @param turn The validated turn the completed frame or the status read published.
     */
    const commit = (turn: TutorTurn): void => {
      settle();
      if (!mounted.current) {
        return;
      }
      setEntries((current) => [
        ...current,
        { kind: "learner", text: message, index: expected, restored: false },
        { kind: "tutor", turn, restored: false },
      ]);
      setPending(null);
      setNextIndex(turn.index + 1);
      setNotice(
        `The tutor's answer is committed at turn ${String(turn.index)} with assistance ${turn.assistance}.`,
      );
      const kind = exposureFor(turn.assistance);
      if (kind === null) {
        return;
      }
      // The exposure is recorded once per committed assisted turn; the key ring is what keeps a
      // repeated view from appending a second event under the route's replay contract.
      const exposureSignature = `${kind}:${String(turn.index)}`;
      if (exposureKeys.current.has(exposureSignature)) {
        return;
      }
      const exposureKey = crypto.randomUUID();
      exposureKeys.current.set(exposureSignature, exposureKey);
      recordSessionExposure({
        sessionId: options.sessionId,
        body: {
          schema_version: 1,
          kind,
          lesson_version: options.lessonVersion,
          objective_id: options.objectiveId,
        },
        csrfToken: options.csrfToken,
        idempotencyKey: exposureKey,
      }).then(
        (receipt) => {
          if (!mounted.current) {
            return;
          }
          setNotice(
            `${kind === "hint_viewed" ? HINT_RECORDED : SOLUTION_RECORDED} The server committed it${
              receipt.replayed ? " as a replay of the same view" : ""
            }.`,
          );
        },
        (error: unknown) => {
          if (!mounted.current) {
            return;
          }
          // The answer stays on screen; only the record of the view is reported as missing.
          setNotice(
            `${EXPOSURE_FALLBACK} ${toFailureInfo(error, EXPOSURE_FALLBACK).message}`,
          );
        },
      );
    };

    /**
     * Keeps the learner's message and announces why no answer was committed.
     * @param failure The typed refusal or the sentence this hook wrote.
     */
    const refuse = (failure: FailureInfo): void => {
      settle();
      if (!mounted.current) {
        return;
      }
      setEntries((current) => [
        ...current,
        { kind: "refused", text: message, index: expected, assistance, failure },
      ]);
      setPending(null);
      setNotice(
        failure.code === null
          ? `No answer was committed. ${failure.message}`
          : `No answer was committed; the server answered ${failure.code}. ${failure.message}`,
      );
    };

    /**
     * Keeps the learner's message and the draft an interrupted operation retained.
     * @param draft The retained draft, or null when the server retained none.
     */
    const interrupt = (draft: SessionDraft | null): void => {
      settle();
      if (!mounted.current) {
        return;
      }
      setEntries((current) => {
        const settled: ChatEntry[] = [
          ...current,
          { kind: "learner", text: message, index: expected, restored: false },
        ];
        if (draft !== null) {
          settled.push({ kind: "draft", draft, restored: false });
        }
        return settled;
      });
      setPending(null);
      setNotice(
        draft === null
          ? "The turn was interrupted before it was validated, and the server retained no draft."
          : "The turn was interrupted before it was validated; the tutor's retained draft is shown as a draft, not as an answer.",
      );
    };

    /**
     * Reads the operation's status until it leaves `running`, then settles one branch.
     * @param runId Operation identifier the accepted turn returned.
     */
    const poll = async (runId: string): Promise<void> => {
      setPending((current) =>
        current === null ? current : { ...current, phase: "polling" },
      );
      setNotice(POLLING_NOTICE);
      for (;;) {
        if (abort.signal.aborted || !mounted.current) {
          return;
        }
        let operation;
        try {
          operation = await readTutorTurnOperation(runId, abort.signal);
        } catch (error) {
          if (!abort.signal.aborted && mounted.current) {
            refuse(toFailureInfo(error, OPERATION_FALLBACK));
          }
          return;
        }
        if (abort.signal.aborted || !mounted.current) {
          return;
        }
        if (operation.state === "running") {
          // A running operation holds no turn, draft or code yet; the wait is the only work.
          await waitForInterval(abort.signal);
          continue;
        }
        if (operation.state === "complete") {
          if (operation.turn === undefined || operation.turn === null) {
            // A complete operation without its turn is not the documented document; nothing is
            // rendered from it rather than an empty answer standing in for a turn.
            refuse({
              code: "INTERNAL",
              message: "The operation reported completion without a committed turn.",
              retryable: false,
            });
            return;
          }
          commit(operation.turn);
          return;
        }
        if (operation.state === "interrupted") {
          interrupt(operation.draft ?? null);
          return;
        }
        refuse({
          code: operation.error_code ?? null,
          message: "The runtime refused the turn; nothing was committed.",
          retryable: false,
        });
        return;
      }
    };

    /**
     * Reads the stream and falls back to the status route when it ends without a terminal frame.
     * @param accepted The operation handle the accepted turn returned.
     */
    const consume = async (accepted: TutorTurnAccepted): Promise<void> => {
      setPending((current) =>
        current === null ? current : { ...current, phase: "streaming" },
      );
      setNotice(STREAMING_NOTICE);
      let provisional = "";
      let settled = false;
      /**
       * Reads one recognised frame: provisional text is collected, a terminal frame settles the turn.
       * @param frame The typed frame the stream reader delivered.
       */
      const onFrame = (frame: TutorStreamFrame): void => {
        if (frame.event === "text_delta") {
          provisional += frame.text;
          if (mounted.current) {
            setPending((current) =>
              current === null ? current : { ...current, provisional },
            );
          }
          return;
        }
        if (settled) {
          return;
        }
        settled = true;
        if (frame.event === "completed") {
          commit(frame.turn);
        } else {
          refuse({ code: frame.code, message: frame.message, retryable: false });
        }
      };
      try {
        const outcome = await streamTutorTurn({
          runId: accepted.run_id,
          signal: abort.signal,
          onFrame,
        });
        // A terminal frame settled this turn through `onFrame`; a closed stream did not.
        if (outcome.terminal || settled || abort.signal.aborted) {
          return;
        }
      } catch {
        // A dropped stream, an unreadable body or a refused read is not an answer; the status route
        // is the published fallback and its document is the same validated record.
        if (settled || abort.signal.aborted) {
          return;
        }
      }
      await poll(accepted.run_id);
    };

    startTutorTurn({
      sessionId: options.sessionId,
      body: {
        schema_version: 1,
        expected_turn_index: expected,
        message,
        requested_assistance: assistance,
      },
      csrfToken: options.csrfToken,
      idempotencyKey: replayKey,
    }).then(
      (accepted) => {
        if (mounted.current) {
          void consume(accepted);
        }
      },
      (error: unknown) => {
        refuse(toFailureInfo(error, START_FALLBACK));
      },
    );
  }, [
    composer,
    pending,
    nextIndex,
    requestedAssistance,
    options.sessionId,
    options.csrfToken,
    options.lessonVersion,
    options.objectiveId,
  ]);

  return {
    entries,
    pending,
    composer,
    requestedAssistance,
    notice,
    busy: pending !== null,
    setComposer,
    requestAssistance,
    cancelAssistance,
    composeWorkedExample,
    composeMockInterview,
    announce,
    send,
    restoreMessage,
  };
}
