/**
 * Unit tests for the extra tutor modes' pure rules: the composed messages and the mock interview's
 * countdown state machine.
 *
 * The component tests in `TutorChat.test.tsx` prove what a learner sees and what the turn call
 * sends; this suite proves the rules underneath, including the branches the page cannot reach
 * through its own controls — a tick that arrives after a stop, a stop on a mock that never started,
 * and a countdown that has to stop at zero rather than run past it. Every value is synthetic.
 */
import { describe, expect, it } from "vitest";
import {
  MOCK_INTERVIEW_REQUEST,
  MOCK_INTERVIEW_SECONDS,
  WORKED_EXAMPLE_REQUEST,
  composedRequest,
  formatCountdown,
  mockInterviewNotice,
  startedMockInterview,
  stoppedMockInterview,
  tickedMockInterview,
} from "./tutorModes";
import type { MockInterviewState } from "./tutorModes";

/** A mock that has been started and has ticked down by the given number of seconds. */
function runningWith(remainingSeconds: number): MockInterviewState {
  return { phase: "running", remainingSeconds };
}

describe("composedRequest", () => {
  it("reports the mode only while the message box holds that control's exact text", () => {
    expect(composedRequest(WORKED_EXAMPLE_REQUEST)?.kind).toBe("worked_example");
    expect(composedRequest(MOCK_INTERVIEW_REQUEST)?.kind).toBe("mock_interview");
    // Surrounding whitespace is not part of the learner's message, so it does not change the mode.
    expect(composedRequest(`  ${WORKED_EXAMPLE_REQUEST}\n`)?.kind).toBe("worked_example");
    // A message the learner wrote, or one they edited after composing, belongs to no mode.
    expect(composedRequest("")).toBeNull();
    expect(composedRequest("How do I start?")).toBeNull();
    expect(composedRequest(`${WORKED_EXAMPLE_REQUEST} And what about errors?`)).toBeNull();
  });

  it("reports the text that would be sent, unchanged", () => {
    // The visible text is the sent text: no mode rewrites the message on the way out.
    expect(composedRequest(WORKED_EXAMPLE_REQUEST)?.text).toBe(WORKED_EXAMPLE_REQUEST);
    expect(composedRequest(MOCK_INTERVIEW_REQUEST)?.text).toBe(MOCK_INTERVIEW_REQUEST);
  });
});

describe("mock interview countdown", () => {
  it("starts once at the full length and loses exactly one second per tick", () => {
    const started = startedMockInterview();
    expect(started).toStrictEqual({ phase: "running", remainingSeconds: MOCK_INTERVIEW_SECONDS });

    const once = tickedMockInterview(started);
    expect(once).toStrictEqual({
      phase: "running",
      remainingSeconds: MOCK_INTERVIEW_SECONDS - 1,
    });
  });

  it("ends at zero rather than counting past it", () => {
    expect(tickedMockInterview(runningWith(2))).toStrictEqual({
      phase: "running",
      remainingSeconds: 1,
    });
    // The last second expires the mock instead of producing 0:00 and running on.
    expect(tickedMockInterview(runningWith(1))).toStrictEqual({ phase: "expired" });
    // Any further tick finds a mock that is not running and changes nothing.
    expect(tickedMockInterview({ phase: "expired" })).toStrictEqual({ phase: "expired" });
  });

  it("keeps the time that was left when the learner stops it", () => {
    expect(stoppedMockInterview(runningWith(247))).toStrictEqual({
      phase: "stopped",
      remainingSeconds: 247,
    });
  });

  it("ignores a stop or a tick that does not apply, so a race cannot restart or rewind it", () => {
    // A stop before anything started is not a transition.
    expect(stoppedMockInterview({ phase: "idle" })).toStrictEqual({ phase: "idle" });
    // A stop on a finished mock leaves it finished rather than reviving a leftover count.
    expect(stoppedMockInterview({ phase: "expired" })).toStrictEqual({ phase: "expired" });
    // A tick that arrives after the learner stopped it cannot resume the countdown.
    const stopped = stoppedMockInterview(runningWith(100));
    expect(tickedMockInterview(stopped)).toBe(stopped);
  });
});

describe("formatCountdown", () => {
  it("formats whole seconds as minutes and zero-padded seconds", () => {
    expect(formatCountdown(0)).toBe("0:00");
    expect(formatCountdown(9)).toBe("0:09");
    expect(formatCountdown(60)).toBe("1:00");
    expect(formatCountdown(300)).toBe("5:00");
    expect(formatCountdown(247)).toBe("4:07");
  });

  it("never renders a negative or fractional value", () => {
    // The clock is presentation only, but a bad value must not reach the page as `-1:-3`.
    expect(formatCountdown(-5)).toBe("0:00");
    expect(formatCountdown(59.9)).toBe("0:59");
  });
});

describe("mockInterviewNotice", () => {
  it("speaks once on each phase change and never on a tick", () => {
    const started = startedMockInterview();
    expect(mockInterviewNotice("idle", started)).toContain("presentation only");
    // Two running states are the same phase, so a tick announces nothing.
    expect(mockInterviewNotice("running", tickedMockInterview(started))).toBeNull();
    expect(mockInterviewNotice("running", stoppedMockInterview(started))).toContain("was stopped");
    expect(mockInterviewNotice("running", { phase: "expired" })).toContain("ran out of time");
    // Returning to idle is not a learner-caused transition, so it has nothing to say.
    expect(mockInterviewNotice("stopped", { phase: "idle" })).toBeNull();
  });

  it("says in every sentence it speaks that ending the mock submitted nothing", () => {
    // The mode's one promise, stated wherever it speaks: the clock is presentation only and ending
    // the mock never submits. Only the running sentence speaks about the clock, since that is when
    // there is a clock to speak about.
    const stopped = mockInterviewNotice("running", stoppedMockInterview(runningWith(30)));
    const expired = mockInterviewNotice("running", { phase: "expired" });
    expect(stopped).toContain("Stopping submitted nothing");
    expect(expired).toContain("Nothing was submitted when it ended");
    const started = mockInterviewNotice("idle", startedMockInterview());
    expect(started).toContain("never sent with a message");
    expect(started).toContain("submitted nothing");
  });
});
