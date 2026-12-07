import { useCallback, useId, useState } from "react";
import type { JSX } from "react";
import type { LessonCitation, SessionDraft, TutorTurn } from "../../api/sessions";
import type { CitedSource } from "./citationSource";
import { MockInterviewPanel } from "./MockInterviewPanel";
import { TutorTurnItem } from "./TutorTurnItem";
import { WorkedExamplePanel } from "./WorkedExamplePanel";
import { composedRequest } from "./tutorModes";
import { useTutorConversation } from "./useTutorConversation";
import type { PendingPhase, RequestedAssistance } from "./useTutorConversation";
import styles from "./NotebookPage.module.css";

/** Props of the tutor conversation region. */
export type TutorChatProps = {
  /** Session the turns belong to, from the session start's response. */
  readonly sessionId: string;
  /** Session token every unsafe turn call carries in `X-CSRF-Token`. */
  readonly csrfToken: string;
  /** Exact lesson version the session pinned, recorded on each exposure. */
  readonly lessonVersion: number;
  /** Objective the lesson pins, recorded on each exposure. */
  readonly objectiveId: string;
  /** The last committed turn the session start restored, or null. */
  readonly lastTurn: TutorTurn | null;
  /** The retained draft the session start restored, or null. */
  readonly draft: SessionDraft | null;
  /** Whether the session start reported that it resumed a session. */
  readonly resumed: boolean;
  /** The lookup that names each citation's source from the two published records. */
  readonly sourceOf: (snapshotId: string) => CitedSource;
  /** Reads the stored passage for the citation the learner activated. */
  readonly onOpenCitation: (citation: LessonCitation) => void;
};

/** The sentence each pending phase adds to the turn in flight. */
const PHASE_SENTENCES: Readonly<Record<PendingPhase, string>> = {
  sending: "Waiting for the server to accept this turn.",
  streaming:
    "Receiving provisional text. The committed answer replaces every provisional character when the stream completes.",
  polling:
    "The stream ended without a validated answer, so the operation status is being read until it settles.",
};

/** What the armed hint control states before it is used. */
const HINT_STATE =
  "A hint is requested with your next message. No hint is shown until the tutor answers, and viewing one records a hint exposure.";

/** What the armed direct-solution control states before it is used. */
const SOLUTION_STATE =
  "The direct solution is requested with your next message. Nothing is revealed until the tutor answers, and viewing it records a solution exposure.";

/** The one extra mode the compact action strip can have open, or null when both are closed. */
type OpenMode = "worked_example" | "mock_interview" | null;

/**
 * Renders the persistent tutor conversation, the assistance controls and the composer.
 *
 * The transcript holds the restored last turn and draft the session start returned, then every turn
 * this page committed, in order. The one turn in flight shows the learner's message once with the
 * turn index the session expected; a provisional block carries streamed deltas and is labelled as
 * provisional, and the committed answer replaces it rather than extending it. A typed error, a
 * failed operation and an interrupted operation each keep the learner's text on screen.
 *
 * The single live region announces request states and settlements, never a token: provisional text
 * sits outside it, so a screen reader hears "the tutor is answering" once rather than every delta.
 * The hint and direct-solution controls are explicit, state what they will do and what they record,
 * and the answer shows the assistance the server actually recorded on it.
 *
 * **One compact strip, one docked composer.** The assistance controls and the two extra modes are a
 * row of small actions beside the composer rather than a second column of panels: the worked
 * example and the timed mock interview open in place, one at a time, from a control that states
 * whether it is expanded. The composer is the last thing in the column and sticks to the bottom of
 * the viewport, so the message box is reachable from anywhere in a long conversation. The panels
 * themselves are unchanged when they are open — same headings, same sentences, same controls — so
 * one extra click is the whole cost of the smaller strip.
 * @param props The session identity, the restored exchange, the source lookup and the citation action.
 * @returns The conversation region with its transcript, the action strip and the composer.
 */
export function TutorChat(props: TutorChatProps): JSX.Element {
  const conversation = useTutorConversation({
    sessionId: props.sessionId,
    csrfToken: props.csrfToken,
    lessonVersion: props.lessonVersion,
    objectiveId: props.objectiveId,
    lastTurn: props.lastTurn,
    draft: props.draft,
    resumed: props.resumed,
  });
  const [openMode, setOpenMode] = useState<OpenMode>(null);
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const helpTitleId = `${prefix}-help-title`;
  const composerId = `${prefix}-composer`;
  const composerHelpId = `${prefix}-composer-help`;
  const workedExampleId = `${prefix}-worked-example`;
  const mockInterviewId = `${prefix}-mock-interview`;
  const pending = conversation.pending;
  const canSend = !conversation.busy && conversation.composer.trim() !== "";
  // The composer is the only copy of the message, so what the modes report is read back from it. A
  // composed request the learner has edited stops being reported as the control's own text.
  const composed = composedRequest(conversation.composer);
  const composerHasText = conversation.composer.trim() !== "";

  /**
   * Opens or closes one extra mode.
   *
   * One mode is open at a time, so the strip never grows into the block of panels this layout
   * replaced; activating the open mode's own control closes it again.
   * @param mode The mode the activated control belongs to.
   */
  const toggleMode = useCallback((mode: Exclude<OpenMode, null>): void => {
    setOpenMode((current) => (current === mode ? null : mode));
  }, []);

  return (
    <section className={styles.region} aria-labelledby={titleId} aria-busy={conversation.busy}>
      <div className={styles.regionHeader}>
        <h2 className={styles.regionTitle} id={titleId}>
          Tutor conversation
        </h2>
        <p className={styles.regionLede}>
          Your messages and the tutor's validated answers are committed to this session as turns. A
          provisional answer is replaced by the committed answer, and only the committed answer's
          citations can be opened.
        </p>
      </div>
      {/*
        The one live region: request states and settlements. Provisional tokens are rendered
        outside it, so a screen reader hears the state change once rather than every delta.
      */}
      <p aria-live="polite" className={styles.statusLine} role="status">
        {conversation.notice ?? "The conversation is idle; nothing is in flight."}
      </p>

      <ol className={styles.transcript}>
        {conversation.entries.map((entry, position) => (
          <li className={styles.transcriptItem} key={`${String(position)}-${entry.kind}`}>
            <TutorTurnItem
              entry={entry}
              onOpenCitation={props.onOpenCitation}
              onRestoreMessage={conversation.restoreMessage}
              sourceOf={props.sourceOf}
            />
          </li>
        ))}
        {/* The one turn in flight: the learner's message once, then provisional text only. */}
        {pending === null ? null : (
          <li className={styles.transcriptItem}>
            <article
              className={styles.pending}
              aria-label={`Turn ${String(pending.index)}: waiting for the tutor`}
            >
              <p className={styles.turnRole}>Turn {String(pending.index)} · you · in flight</p>
              <p className={styles.learnerText}>{pending.text}</p>
              <p className={styles.statusLine}>{PHASE_SENTENCES[pending.phase]}</p>
              {pending.provisional === "" ? (
                <p className={styles.notice}>No provisional text has arrived yet.</p>
              ) : (
                // The provisional block is labelled and never enters the live region above.
                <div className={styles.provisional} aria-label="Provisional answer text">
                  <p className={styles.provisionalLabel}>
                    Provisional text · not a committed answer · not yet cited
                  </p>
                  <p className={styles.provisionalText}>{pending.provisional}</p>
                </div>
              )}
            </article>
          </li>
        )}
      </ol>

      <section className={styles.subregion} aria-labelledby={helpTitleId}>
        <h3 className={styles.subtitle} id={helpTitleId}>
          Ask for more help
        </h3>
        <p className={styles.notice}>
          These controls change only the next message's assistance request. The tutor's answer
          carries the assistance the server recorded, and viewing a hint or the direct solution is
          recorded as an exposure against this session, lesson version and objective.
        </p>
        {/* One compact strip: the assistance controls, then the two modes as disclosures. */}
        <div className={styles.chatActions}>
          <button
            aria-pressed={conversation.requestedAssistance === "hints"}
            className={styles.button}
            disabled={conversation.busy}
            onClick={() => conversation.requestAssistance("hints")}
            type="button"
          >
            Ask for a hint
          </button>
          <button
            aria-pressed={conversation.requestedAssistance === "direct_solution"}
            className={styles.button}
            disabled={conversation.busy}
            onClick={() => conversation.requestAssistance("direct_solution")}
            type="button"
          >
            Show the direct solution
          </button>
          {/* The disarm control exists only while something is armed. */}
          {conversation.requestedAssistance === "unassisted" ? null : (
            <button
              className={styles.button}
              disabled={conversation.busy}
              onClick={conversation.cancelAssistance}
              type="button"
            >
              Cancel the assistance request
            </button>
          )}
          {/* Each mode is one compact action; its panel opens in place, one at a time. */}
          <button
            aria-controls={workedExampleId}
            aria-expanded={openMode === "worked_example"}
            className={styles.button}
            onClick={() => toggleMode("worked_example")}
            type="button"
          >
            {openMode === "worked_example" ? "Hide the worked example" : "Show the worked example"}
          </button>
          <button
            aria-controls={mockInterviewId}
            aria-expanded={openMode === "mock_interview"}
            className={styles.button}
            onClick={() => toggleMode("mock_interview")}
            type="button"
          >
            {openMode === "mock_interview"
              ? "Hide the mock interview"
              : "Show the mock interview"}
          </button>
        </div>
        <p className={styles.statusLine}>
          {armedSentence(conversation.requestedAssistance)}
        </p>

        {/* Both modes are rendered only while open, so nothing unreachable sits in the tab order. */}
        {openMode === "worked_example" ? (
          <div id={workedExampleId}>
            <WorkedExamplePanel
              busy={conversation.busy}
              composed={composed?.kind === "worked_example"}
              composerHasText={composerHasText}
              onCompose={conversation.composeWorkedExample}
            />
          </div>
        ) : null}
        {openMode === "mock_interview" ? (
          <div id={mockInterviewId}>
            <MockInterviewPanel
              busy={conversation.busy}
              composerHasText={composerHasText}
              onAnnounce={conversation.announce}
              onComposeRequest={conversation.composeMockInterview}
            />
          </div>
        ) : null}
      </section>

      <form
        className={styles.composer}
        onSubmit={(event) => {
          event.preventDefault();
          conversation.send();
        }}
      >
        <label htmlFor={composerId}>Your message</label>
        <textarea
          aria-describedby={composerHelpId}
          className={styles.textarea}
          disabled={conversation.busy}
          id={composerId}
          onChange={(event) => conversation.setComposer(event.target.value)}
          rows={4}
          value={conversation.composer}
        />
        <p className={styles.hint} id={composerHelpId}>
          The message is sent at the turn index the session expects. If the turn is refused nothing
          is committed and your text stays on the page, ready to put back in this box.
          {composed === null
            ? ""
            : ` This is exactly the ${composed.kind === "worked_example" ? "worked-example" : "mock-interview"} request, character for character; edit it and the page stops calling it that.`}
        </p>
        <div className={styles.actions}>
          <button className={styles.button} disabled={!canSend} type="submit">
            Send your message
          </button>
        </div>
      </form>
    </section>
  );
}

/**
 * Reads the sentence the armed state shows.
 * @param requested The assistance armed for the next message.
 * @returns A sentence stating what the next message requests, or that nothing is armed.
 */
function armedSentence(requested: RequestedAssistance): string {
  if (requested === "hints") {
    return HINT_STATE;
  }
  if (requested === "direct_solution") {
    return SOLUTION_STATE;
  }
  return "The next message is sent without a hint or the direct solution.";
}
