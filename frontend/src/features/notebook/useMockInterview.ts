import { useCallback, useEffect, useRef, useState } from "react";
import {
  MOCK_INTERVIEW_TICK_MS,
  mockInterviewNotice,
  startedMockInterview,
  stoppedMockInterview,
  tickedMockInterview,
} from "./tutorModes";
import type { MockInterviewModel, MockInterviewPhase, MockInterviewState } from "./tutorModes";

/**
 * Holds the one countdown a timed text mock interview reads, and announces its transitions.
 *
 * The clock is presentation only: it is one interval started by the start control and cleared on
 * stop, expiry and unmount, the remaining seconds live in this hook alone, and nothing here is
 * sent, stored or read as a claim about the learner. Announcing is driven from the state
 * transitions rather than from the countdown, so the status region speaks on start, stop and expiry
 * and never once per second.
 * @param onAnnounce Writes one sentence into the conversation's single status region.
 * @returns The current state together with the start and stop controls.
 */
export function useMockInterview(onAnnounce: (notice: string) => void): MockInterviewModel {
  const [state, setState] = useState<MockInterviewState>({ phase: "idle" });
  const announcedPhase = useRef<MockInterviewPhase>("idle");

  // One announcement per transition: the effect compares the announced phase with the current one,
  // so a re-render cannot repeat a sentence and a tick cannot speak at all.
  useEffect(() => {
    const notice = mockInterviewNotice(announcedPhase.current, state);
    if (notice === null) {
      return;
    }
    announcedPhase.current = state.phase;
    onAnnounce(notice);
  }, [state, onAnnounce]);

  // The interval exists only while the mock is running and is cleared on every exit path, so a
  // stopped, expired or unmounted mock leaves no timer behind.
  useEffect(() => {
    if (state.phase !== "running") {
      return;
    }
    const timer = setInterval(() => {
      setState((current) => tickedMockInterview(current));
    }, MOCK_INTERVIEW_TICK_MS);
    return () => {
      clearInterval(timer);
    };
  }, [state.phase]);

  const start = useCallback((): void => {
    setState((current) => (current.phase === "running" ? current : startedMockInterview()));
  }, []);

  const stop = useCallback((): void => {
    setState((current) => stoppedMockInterview(current));
  }, []);

  return { state, start, stop };
}
