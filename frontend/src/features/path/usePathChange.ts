/**
 * The state machine behind the path-change panel: one read-only preview, one approval, and every
 * answer either can receive.
 *
 * **Seven states, and each one means one thing.** `idle` has nothing on screen but the form;
 * `previewing` is one preview in flight; `preview` is the diff the learner is reviewing; `applying`
 * is one approval in flight; `applied` is the path version the approval committed; `preview_failure`
 * and `apply_failure` are refusals that are not about a version; and `stale` is the one refusal that
 * is, for either call. Every transition starts from a learner action — this hook holds no effect, no
 * timer and no retry — so nothing is previewed, approved or re-read on the learner's behalf.
 *
 * **The request carries the versions the learner read.** The body is built from the loaded path
 * version's own pins (`expected_path_version`, `goal_version`, `profile_version`) plus the minutes
 * the learner states and their optional note. Nothing else is typed by hand, and nothing here mints
 * a version: a path that moved on is the server's `STALE_VERSION` refusal rather than a guess.
 *
 * **The approval repeats the preview's versions.** `approve` sends the body the preview was computed
 * from, unchanged, for the same reason `api/path.ts` gives: the two routes take one document, so a
 * client cannot approve a change against versions it never reviewed. The approval is never replayed,
 * and the only re-read is the one a commit asks the page's own path read to perform.
 *
 * **A stale refusal is terminal for that diff.** It keeps whatever review was on screen, disables
 * approval, and offers one action: reading the path again. Nothing further is sent from this hook in
 * that state, which is what keeps a diff taken against another path from being applied to this one.
 *
 * **A failure is mapped, never invented.** Every other `ApiError` becomes a `ReadFailure` through the
 * feature's one `failureFacts`, so the panel renders the same vocabulary the rest of the page uses,
 * and a failure never carries response text into the interface.
 */
import { useCallback, useState } from "react";
import { applyPathChange, previewPathChange } from "../../api/path";
import type { PathChangePreview, PathChangeRequest, SkillPathVersion } from "../../api/path";
import { failureFacts } from "./pathFailure";
import type { ReadFailure } from "./pathFailure";

/**
 * Longest change note the contract accepts, mirrored from `ChangeNote` so a control never sends a
 * text the server refuses.
 */
export const CHANGE_NOTE_MAX_LENGTH = 500;

/**
 * The body both change routes accept, without the contract-version member `api/path.ts` adds.
 *
 * It is spelled out here so the preview and the approval provably carry the same four values rather
 * than two builders that could drift.
 */
export type PathChangeBody = Omit<PathChangeRequest, "schema_version">;

/** Which of the two calls a stale refusal answered. */
export type PathChangeStage = "preview" | "apply";

/**
 * What the change panel is doing, or what the server answered.
 *
 * `review` is the last diff the server computed, and it survives a failure and a stale refusal: a
 * reader must never lose the thing they were reviewing because a later request was refused. It is
 * `null` only when no preview has ever settled in this panel.
 */
export type PathChangeState =
  | { readonly kind: "idle" }
  | {
      /** One preview is in flight for this body. */
      readonly kind: "previewing";
      /** The body the preview sent. */
      readonly request: PathChangeBody;
      /** The last diff this panel settled on, or null when there is none yet. */
      readonly review: PathChangePreview | null;
    }
  | {
      /** The preview settled and the diff is on screen for review. */
      readonly kind: "preview";
      /** The body the preview sent, which the approval will repeat. */
      readonly request: PathChangeBody;
      /** The diff the learner is reviewing. */
      readonly review: PathChangePreview;
    }
  | {
      /** The preview was refused for a reason that is not a moved-on version; nothing was written. */
      readonly kind: "preview_failure";
      /** The body the refused preview sent. */
      readonly request: PathChangeBody;
      /** Any earlier diff, kept on screen rather than discarded. */
      readonly review: PathChangePreview | null;
      /** What the refusal reported. */
      readonly failure: ReadFailure;
    }
  | {
      /** A reviewed version moved on; nothing was written and nothing further may be sent. */
      readonly kind: "stale";
      /** Whether the preview or the approval was refused. */
      readonly stage: PathChangeStage;
      /** The body the refused call sent. */
      readonly request: PathChangeBody;
      /** Any earlier diff, kept on screen while approval is disabled. */
      readonly review: PathChangePreview | null;
      /** Version the refused call asserted. */
      readonly expectedVersion: number;
      /** Version the server reported, or null when its details named none. */
      readonly actualVersion: number | null;
      /** What the refusal reported. */
      readonly failure: ReadFailure;
    }
  | {
      /** One approval of the reviewed diff is in flight. */
      readonly kind: "applying";
      /** The body the preview computed, which the approval repeats. */
      readonly request: PathChangeBody;
      /** The diff being approved. */
      readonly review: PathChangePreview;
    }
  | {
      /** The approval committed this path version. */
      readonly kind: "applied";
      /** The body the approval sent. */
      readonly request: PathChangeBody;
      /** The diff that was approved. */
      readonly review: PathChangePreview;
      /** The new path version the server stored. */
      readonly path: SkillPathVersion;
    }
  | {
      /** The approval was refused; nothing was written. */
      readonly kind: "apply_failure";
      /** The body the refused approval sent. */
      readonly request: PathChangeBody;
      /** The diff whose approval was refused, still on screen. */
      readonly review: PathChangePreview;
      /** What the refusal reported. */
      readonly failure: ReadFailure;
    };

/** What one page passes to the change hook. */
export type PathChangeOptions = {
  /** The path version on screen, whose own pins every request carries. */
  readonly path: SkillPathVersion;
  /** Journey the change is stated inside, from the caller's authorised read. */
  readonly journeyId: string;
  /** Session token the routes require in `X-CSRF-Token`, or null while no session is held. */
  readonly csrfToken: string | null;
  /**
   * Reports the path version an approval committed, so the page can keep it on screen and re-read.
   *
   * It runs only after a commit, and the version it carries is the server's own answer rather than a
   * version this hook moved forward: the page re-reads the path and the read's own answer replaces
   * it.
   */
  readonly onCommitted: (path: SkillPathVersion) => void;
  /** Re-reads the path after a stale refusal's explicit action, discarding the preview. */
  readonly onReadRequested: () => void;
  /** Called when a failure proves the session ended, so the shell can sign the reader out. */
  readonly onSessionExpired: () => void;
};

/** The change panel's state, its announcement and the three actions it offers. */
export type PathChangeController = {
  /** What the panel is doing, or what the server answered. */
  readonly state: PathChangeState;
  /** The sentence the panel's polite status region shows. */
  readonly announcement: string;
  /** Reports whether the approval control may be offered at all. */
  readonly canApprove: boolean;
  /** Previews one stated availability and optional note; writes nothing. */
  preview(availabilityMinutes: number, note: string): Promise<void>;
  /** Approves the diff on screen with the versions the preview carried. */
  approve(): Promise<void>;
  /** Discards the local preview, sending nothing and re-reading nothing. */
  decline(): void;
  /** Discards the preview and asks the page to read the path again. */
  readAgain(): void;
};

/**
 * Builds the request body from the loaded path's pins, the stated minutes and the optional note.
 *
 * The three versions are copied from the document the page is showing, so a request can never name a
 * version this learner has not seen. A note that is empty or only whitespace travels as `null`, which
 * is the contract's own "no note" value; otherwise it is trimmed and bounded.
 * @param path The path version on screen.
 * @param availabilityMinutes Minutes per week the learner states, an integer of at least one.
 * @param note What the learner typed, exactly as the control holds it.
 * @returns The body both change routes accept.
 */
function changeBodyOf(
  path: SkillPathVersion,
  availabilityMinutes: number,
  note: string,
): PathChangeBody {
  const trimmed = note.trim();
  return {
    expected_path_version: path.version,
    goal_version: path.goal_version,
    profile_version: path.profile_version,
    availability_minutes: availabilityMinutes,
    note: trimmed === "" ? null : trimmed.slice(0, CHANGE_NOTE_MAX_LENGTH),
  };
}

/**
 * Writes the sentence the panel announces after a preview settles.
 * @param preview The diff the server computed.
 * @returns One sentence naming what the diff would do, with no claim beyond it.
 */
function previewSentence(preview: PathChangePreview): string {
  return (
    `Previewed the change to path version ${String(preview.expected_path_version)}. It would add ` +
    `${String(preview.added.length)}, remove ${String(preview.removed.length)} and reorder ` +
    `${String(preview.reordered.length)} step keys. Nothing was written.`
  );
}

/**
 * Holds the change panel's state and the three actions the panel offers.
 *
 * The hook performs one request per learner action and never repeats one: no effect, no timer and no
 * automatic retry, so a refusal stays on screen until the learner reads it and decides.
 * @param options The path on screen, the journey, the session token and the page's two callbacks.
 * @returns The state, the announcement and the preview, approve, decline and re-read actions.
 */
export function usePathChange(options: PathChangeOptions): PathChangeController {
  const { path, journeyId, csrfToken, onCommitted, onReadRequested, onSessionExpired } = options;
  const [state, setState] = useState<PathChangeState>({ kind: "idle" });
  const [announcement, setAnnouncement] = useState("");

  const decline = useCallback((): void => {
    setState({ kind: "idle" });
    setAnnouncement(
      "You declined this change. Nothing was sent, so your path is exactly as it was.",
    );
  }, []);

  const readAgain = useCallback((): void => {
    setState({ kind: "idle" });
    setAnnouncement(
      "Reading your path again. The preview is discarded and nothing about it was applied.",
    );
    onReadRequested();
  }, [onReadRequested]);

  const preview = useCallback(
    async (availabilityMinutes: number, note: string): Promise<void> => {
      // A stale refusal is terminal for this diff: the panel offers no form while it stands, and
      // this guard keeps a programmatic call from sending anything after one.
      if (csrfToken === null || state.kind === "stale" || state.kind === "applying") {
        return;
      }
      const request = changeBodyOf(path, availabilityMinutes, note);
      const previous = state.kind === "idle" ? null : state.review;
      setState({ kind: "previewing", request, review: previous });
      setAnnouncement("Previewing the change. This writes nothing.");
      try {
        const review = await previewPathChange({ journeyId, change: request, csrfToken });
        setState({ kind: "preview", request, review });
        setAnnouncement(previewSentence(review));
      } catch (error: unknown) {
        const failure = failureFacts(error);
        if (failure.code === "STALE_VERSION") {
          setState({
            kind: "stale",
            stage: "preview",
            request,
            review: previous,
            expectedVersion: failure.expectedVersion ?? request.expected_path_version,
            actualVersion: failure.actualVersion,
            failure,
          });
          setAnnouncement("");
        } else {
          setState({ kind: "preview_failure", request, review: previous, failure });
          setAnnouncement("Your change was not previewed, so nothing was written.");
        }
        if (failure.status === 401) {
          onSessionExpired();
        }
      }
    },
    [csrfToken, journeyId, onSessionExpired, path, state],
  );

  const approve = useCallback(async (): Promise<void> => {
    // Only a reviewed diff is approvable, and only while no other call is in flight.
    if (csrfToken === null || state.kind !== "preview") {
      return;
    }
    const { request, review } = state;
    setState({ kind: "applying", request, review });
    setAnnouncement(`Approving the reviewed change to path version ${String(request.expected_path_version)}.`);
    try {
      const applied = await applyPathChange({ journeyId, change: request, csrfToken });
      setState({ kind: "applied", request, review, path: applied });
      setAnnouncement(
        `Your change was applied. Path version ${String(applied.version)} is now the stored one, ` +
          "and it is read again below.",
      );
      onCommitted(applied);
    } catch (error: unknown) {
      const failure = failureFacts(error);
      if (failure.code === "STALE_VERSION") {
        setState({
          kind: "stale",
          stage: "apply",
          request,
          review,
          expectedVersion: failure.expectedVersion ?? request.expected_path_version,
          actualVersion: failure.actualVersion,
          failure,
        });
        setAnnouncement("");
      } else {
        setState({ kind: "apply_failure", request, review, failure });
        setAnnouncement(
          "Your change was not applied, so the path is unchanged and nothing was written.",
        );
      }
      if (failure.status === 401) {
        onSessionExpired();
      }
    }
  }, [csrfToken, journeyId, onCommitted, onSessionExpired, state]);

  return {
    state,
    announcement,
    canApprove: csrfToken !== null && state.kind === "preview",
    preview,
    approve,
    decline,
    readAgain,
  };
}
