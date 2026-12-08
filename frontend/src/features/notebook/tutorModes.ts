/**
 * The two extra tutor modes beside a plain message: a worked example asked for as one visible
 * message, and a timed text mock interview whose clock is presentation only.
 *
 * **Nothing is hidden and nothing is sent that is not shown.** A mode never submits a turn. The
 * worked-example control and the mock interview's start control both compose one fixed message into
 * the learner's own composer, which is the message the existing turn call would send; the exact text
 * is therefore visible and editable before anything leaves the page, and `composedRequest` reads it
 * back from the composer instead of keeping a second copy of it.
 *
 * **The mode is `AssistanceLevel` plus a composed message.** The turn payload cannot carry a new
 * mode, so the worked example requests `direct_solution` and says what it wants in words. Nothing
 * here invents a server rule: the engine decides the stance from the assistance level it receives.
 *
 * **The clock is presentation only.** `MockInterviewState` is a closed set of four states and the
 * functions below are the only transitions, so a countdown can be resumed or stopped but never
 * become a claim. The remaining time is never put into a message, never stored and never read as
 * work: stopping or letting it run out ends the mock without submitting anything.
 */

/** The whole message the worked-example control composes, exactly as it will be sent. */
export const WORKED_EXAMPLE_REQUEST: string =
  "Show me a worked example for this exercise: walk through one complete attempt from start to " +
  "finish, say what each step produces, and name the passage each step rests on. I know this shows " +
  "me the direct solution and that the turn records it as assistance.";

/** The whole message starting the mock interview composes, exactly as it will be sent. */
export const MOCK_INTERVIEW_REQUEST: string =
  "Give me one realistic mock interview question for this exercise. Ask the question on its own so " +
  "I can answer it in my own words, and keep the rubric out of the question.";

/** Which composed message the learner's composer currently holds. */
export type ComposedRequestKind = "worked_example" | "mock_interview";

/** One composed message, with the mode whose control wrote it. */
export type ComposedRequest = {
  /** The mode that composed the text. */
  readonly kind: ComposedRequestKind;
  /** The exact text that will be sent if the learner sends the composer as it stands. */
  readonly text: string;
};

/**
 * Reads which mode composed the learner's current message, if any.
 *
 * The comparison is against the composer the learner sees rather than against a stored flag, so a
 * message the learner has edited is no longer reported as the control's exact text.
 * @param composer The learner's composer text, as typed or as composed.
 * @returns The composed request the text is, or null when the learner wrote it.
 */
export function composedRequest(composer: string): ComposedRequest | null {
  const text = composer.trim();
  if (text === WORKED_EXAMPLE_REQUEST) {
    return { kind: "worked_example", text: WORKED_EXAMPLE_REQUEST };
  }
  if (text === MOCK_INTERVIEW_REQUEST) {
    return { kind: "mock_interview", text: MOCK_INTERVIEW_REQUEST };
  }
  return null;
}

/** Length of one timed mock interview, in seconds of presentation only. */
export const MOCK_INTERVIEW_SECONDS = 300;

/** How often the countdown is decremented. */
export const MOCK_INTERVIEW_TICK_MS = 1_000;

/** The closed phases a timed mock interview moves through. */
export type MockInterviewPhase = "idle" | "running" | "stopped" | "expired";

/** Everything a timed mock interview can be; the remaining time exists only while it is live. */
export type MockInterviewState =
  | { readonly phase: "idle" }
  | { readonly phase: "running"; readonly remainingSeconds: number }
  | { readonly phase: "stopped"; readonly remainingSeconds: number }
  | { readonly phase: "expired" };

/** The countdown and its two controls, as the panel renders them. */
export type MockInterviewModel = {
  /** The mock's current phase, with the remaining seconds while it is live or stopped. */
  readonly state: MockInterviewState;
  /** Starts the clock, or does nothing when the mock is already running. */
  readonly start: () => void;
  /** Stops the clock, or does nothing when the mock is not running. */
  readonly stop: () => void;
};

/**
 * Returns the state a freshly started mock interview begins in.
 * @returns The running state with a full countdown.
 */
export function startedMockInterview(): MockInterviewState {
  return { phase: "running", remainingSeconds: MOCK_INTERVIEW_SECONDS };
}

/**
 * Returns the state one tick of the clock produces.
 *
 * Exactly one second is removed per tick, and reaching zero ends the mock rather than wrapping or
 * running into negative time. Any state that is not running is returned unchanged, so a stop and a
 * tick that race cannot restart the clock.
 * @param state The mock's current state.
 * @returns The running state with one second less, or the expired state at zero.
 */
export function tickedMockInterview(state: MockInterviewState): MockInterviewState {
  if (state.phase !== "running") {
    return state;
  }
  return state.remainingSeconds <= 1
    ? { phase: "expired" }
    : { phase: "running", remainingSeconds: state.remainingSeconds - 1 };
}

/**
 * Returns the state stopping the clock produces, keeping the time that was left.
 * @param state The mock's current state.
 * @returns The stopped state, or the state unchanged when the mock was not running.
 */
export function stoppedMockInterview(state: MockInterviewState): MockInterviewState {
  return state.phase === "running"
    ? { phase: "stopped", remainingSeconds: state.remainingSeconds }
    : state;
}

/**
 * Formats one countdown as minutes and seconds.
 * @param seconds Remaining seconds, a non-negative integer.
 * @returns The value as `m:ss`, for example `4:07`.
 */
export function formatCountdown(seconds: number): string {
  const whole = Math.max(0, Math.trunc(seconds));
  const minutes = Math.floor(whole / 60);
  const remainder = whole % 60;
  return `${String(minutes)}:${String(remainder).padStart(2, "0")}`;
}

/**
 * Reads the one sentence a phase change adds to the conversation's status region.
 *
 * Only the three transitions a learner can cause produce a sentence; a running mock that ticks
 * produces none, so the countdown never speaks once per second. Every sentence states the two
 * promises the mode makes: the clock is presentation only, and ending the mock submits nothing.
 * @param previous The phase the mock was last announced in.
 * @param current The mock's state now.
 * @returns The sentence to announce, or null when nothing changed or nothing is announced.
 */
export function mockInterviewNotice(
  previous: MockInterviewPhase,
  current: MockInterviewState,
): string | null {
  if (current.phase === previous) {
    return null;
  }
  if (current.phase === "running") {
    return (
      "The timed mock interview started; the countdown begins at " +
      `${formatCountdown(MOCK_INTERVIEW_SECONDS)} and is presentation only. It is never sent with ` +
      "a message and never stored, and starting it submitted nothing."
    );
  }
  if (current.phase === "stopped") {
    return (
      "The timed mock interview was stopped with " +
      `${formatCountdown(current.remainingSeconds)} left on the countdown. Stopping submitted ` +
      "nothing, and your message box is unchanged."
    );
  }
  if (current.phase === "expired") {
    return (
      "The timed mock interview ran out of time and ended. Nothing was submitted when it ended, " +
      "and your message box is unchanged."
    );
  }
  return null;
}
