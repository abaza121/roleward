/*
 * The saved journey's intake page: the presentational controls from I1.20 wired to the typed input
 * routes of I1.19/I1.23, inside the protected journey flow.
 *
 * The page is the only place a private draft becomes a request, so every rule the card states lives
 * here or in `api/i1Inputs.ts`.
 *
 * **The journey comes from the server, never from the address.** The page reads the account's own
 * journey list — a route that filters inside the session's scope — and uses the identifier that
 * answer carries. There is no journey or owner parameter in the URL, so a visitor cannot point the
 * page at a journey the server has not already proved they can see, and a journey that disappears
 * answers `NOT_FOUND`, which the page renders as its normal "no longer available" state.
 *
 * **A draft belongs to the controls.** The text and the chosen file live in `IntakeFields` state and
 * nowhere else. The page receives a draft, sends it, and reports an answer; it never writes a value
 * to storage, a cookie, a URL parameter or telemetry, and a failure clears no field. A retry is the
 * learner pressing the same button, so the content that is sent again is the content on screen.
 *
 * **One replay key per draft.** A save carries an `Idempotency-Key` minted for that draft's content:
 * the same content retried after a dropped connection, or after a refusal that stored nothing,
 * presents the same key and replays instead of writing twice; changed content gets a fresh one. A key
 * is dropped only when the server's answer settles the attempt — a commit, or a refusal that can
 * never replay — and is kept while a retry of the same draft may still commit it. The keys live in a
 * ref: this page's memory, never the browser's storage.
 *
 * **A refresh restores metadata, not a preview.** Mounting reads the input list, which the contract
 * defines as metadata only — identity, kind, title, hash, version. The exact text is read for the one
 * input the learner opens, and a PDF preview is requested only when the learner submits a file to
 * preview. Nothing on mount can rebuild a preview.
 *
 * **Refusals keep what the learner typed.** A refused locator or document becomes the controls' own
 * refusal result, so the panel that explains it, offers the paste fallback and moves focus to it is
 * the one I1.20 built. A failure that is not a content refusal (a dropped request, a rejected CSRF
 * token, a stale replay key) is announced in the page's own alert, which receives focus; the draft is
 * still on screen and the same submit button sends it again.
 *
 * **The API's published facts decide the words.** A refusal is mapped from the failure envelope's
 * `ErrorCode`, `details.field`, `details.limit` and `retryable` — the four facts the contract
 * publishes — and the server's own safe message is always rendered as the explanation. The port's
 * internal refusal kind is not part of the wire contract, so the short label is the closest
 * published member and the message is the authority.
 */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { JSX } from "react";
import { Link } from "react-router";
import shellStyles from "../../app/App.module.css";
import { ApiError, isNotFoundError, listJourneys } from "../../api/client";
import type { ApiErrorDetails, JourneySummary } from "../../api/client";
import {
  confirmCandidatePreview,
  listJourneyInputs,
  readJourneyInput,
  requestCandidatePdfPreview,
  saveCandidateText,
  saveJobText,
  saveJobUrl,
} from "../../api/i1Inputs";
import type { InputMetadata, SourcePreview } from "../../api/i1Inputs";
import { privateQueryKey } from "../../api/queryKeys";
import { LoadingState } from "../../components/LoadingState";
import { useSession } from "../auth/sessionContext";
import { IntakeFields } from "./IntakeFields";
import type {
  ExperienceDraft,
  ExperienceIntakeResult,
  IntakeDraft,
  JobDraft,
  JobIntakeResult,
  JobRefusal,
  PdfRefusal,
} from "./IntakeFields";
import fieldStyles from "./IntakeFields.module.css";
import type { PdfPreviewDocument, PreviewConfirmation } from "./PdfPreview";

/**
 * What the job half is currently showing.
 *
 * The stage is the page's own state, and the controls' closed `JobIntakeResult` is derived from it
 * rather than stored beside it, so a result and its refusal cannot disagree.
 */
type JobStage =
  | { readonly kind: "idle" }
  | { readonly kind: "pending" }
  | { readonly kind: "saved"; readonly title: string }
  | {
      readonly kind: "refused";
      readonly reason: JobRefusal;
      readonly message: string;
      readonly retryable: boolean;
    };

/**
 * What the experience half is currently showing.
 *
 * `preview` keeps the server's own preview document, not a copy: the confirmation echoes its
 * provenance and the editable document the controls render is derived from it, so an edit cannot
 * change what is asserted about the extraction.
 */
type ExperienceStage =
  | { readonly kind: "idle" }
  | { readonly kind: "pending" }
  | { readonly kind: "saved"; readonly title: string }
  | {
      readonly kind: "refused";
      readonly reason: PdfRefusal;
      readonly message: string;
      readonly retryable: boolean;
    }
  | { readonly kind: "preview"; readonly source: SourcePreview };

/** Which input a page-level failure belongs to; empty means that half has no failure to show. */
type PageFailures = {
  readonly job: string | null;
  readonly experience: string | null;
};

/** No page-level failure on either half. */
const NO_FAILURES: PageFailures = { job: null, experience: null };

/** One half of the form, used to name a failure and to clear only that half's message. */
type PageHalf = keyof PageFailures;

/** What opening one saved input's text is currently doing. */
type OpenText =
  | { readonly kind: "loading"; readonly inputId: string }
  | { readonly kind: "loaded"; readonly inputId: string; readonly text: string }
  | { readonly kind: "failed"; readonly inputId: string; readonly message: string };

/**
 * The meaning of one failed request, before a half decides how to present it.
 *
 * `not-found` is left un-interpreted because two different things answer `NOT_FOUND`: an invisible
 * journey and a job locator this build has no copy of. Only the caller knows which request it sent,
 * and the page re-reads the journey list before it decides (see `journeyIsGone`).
 */
type FailureCause =
  | { readonly kind: "transport" }
  | { readonly kind: "expired" }
  | { readonly kind: "csrf" }
  | { readonly kind: "conflict" }
  | { readonly kind: "not-found"; readonly error: ApiError }
  | { readonly kind: "refused"; readonly error: ApiError };

/** Sentence shown when a request never reached the server, so nothing is known about the write. */
const TRANSPORT_FAILURE =
  "The request did not reach the server, so nothing is known about this save. Everything you " +
  "entered is still here; choose Save these inputs to send it again.";

/** Sentence shown when the session's CSRF token was refused; the session itself stays valid. */
const CSRF_FAILURE =
  "The server rejected this request's security token, so nothing was saved. Your session is still " +
  "valid and everything you entered is still here; try again, and sign out and in again if it keeps " +
  "failing.";

/** Sentence shown when the replay key had already committed a different submission. */
const CONFLICT_FAILURE =
  "The server had already recorded a different submission for this attempt, so nothing was saved. " +
  "Choose Save these inputs to send this draft as a new attempt.";

/**
 * Turns the job stage into the controls' closed result.
 * @param stage Current state of the job half.
 * @returns The result the controls render, or `null` before anything was sent.
 */
function jobResultOf(stage: JobStage): JobIntakeResult | null {
  switch (stage.kind) {
    case "idle":
      return null;
    case "pending":
      return { status: "pending" };
    case "saved":
      return { status: "accepted", title: stage.title };
    case "refused":
      return stage.retryable
        ? { status: "rejected", reason: stage.reason, message: stage.message }
        : { status: "needs_paste", reason: stage.reason, message: stage.message };
  }
}

/**
 * Turns the experience stage into the controls' closed result, deriving the editable preview.
 * @param stage Current state of the experience half.
 * @returns The result the controls render, or `null` before anything was sent.
 */
function experienceResultOf(stage: ExperienceStage): ExperienceIntakeResult | null {
  switch (stage.kind) {
    case "idle":
      return null;
    case "pending":
      return { status: "pending" };
    case "saved":
      return { status: "accepted", title: stage.title };
    case "refused":
      return stage.retryable
        ? { status: "rejected", reason: stage.reason, message: stage.message }
        : { status: "needs_paste", reason: stage.reason, message: stage.message };
    case "preview":
      return { status: "preview", preview: previewDocumentOf(stage.source) };
  }
}

/**
 * Represents one server preview in the shape the editable preview control renders.
 *
 * The service reports the contract's snake-case document with code-point offsets; the control takes
 * the same facts in its own camel-case props. Only field names move: the offsets, the parser and the
 * content hash are passed through unchanged, so the hash a confirmation echoes is the server's own.
 * @param source Preview document the service returned.
 * @returns The editable preview document, marked non-authoritative by the fact that it is a preview.
 */
function previewDocumentOf(source: SourcePreview): PdfPreviewDocument {
  return {
    text: source.text,
    pages: source.pages.map((page) => ({
      pageNumber: page.page_number,
      start: page.start,
      end: page.end,
    })),
    pageCount: source.page_count,
    parser: source.parser,
    contentHash: source.content_hash,
  };
}

/**
 * Reads one allowlisted string detail of a failure.
 * @param details Details the failure envelope carried; keys are limited to D-06's allowlist.
 * @param key Detail name, for example `field`.
 * @returns The value when it is a string, otherwise `undefined`.
 */
function stringDetail(details: ApiErrorDetails, key: string): string | undefined {
  const value = details[key];
  return typeof value === "string" ? value : undefined;
}

/**
 * Reports whether a failure carries an allowlisted numeric detail, for example a ceiling.
 * @param details Details the failure envelope carried.
 * @param key Detail name, for example `limit`.
 * @returns True when the detail is a number.
 */
function numberDetail(details: ApiErrorDetails, key: string): boolean {
  return typeof details[key] === "number";
}

/**
 * Maps a refused job locator onto the controls' closed refusal vocabulary.
 *
 * The failure envelope publishes the D-06 code and the detail facts, not the acquisition port's own
 * reason, so each code maps to the member whose learner-facing sentence is true for it:
 * `NOT_FOUND` is the build's missing copy of the locator, `POLICY_REJECTED` covers a locator that is
 * not a public web address, `SOURCE_UNAVAILABLE` covers a page that could not be reached, and an
 * `INVALID_DOCUMENT` with a ceiling is an oversize page. The server's message always accompanies the
 * label, so the exact rule that refused is the sentence the learner reads.
 * @param error Failure the save route answered with.
 * @returns The refusal member, or `null` when the code is not a locator refusal.
 */
function jobRefusalOf(error: ApiError): JobRefusal | null {
  switch (error.code) {
    case "NOT_FOUND":
      return "unknown_locator";
    case "POLICY_REJECTED":
      return "unsafe_destination";
    case "SOURCE_UNAVAILABLE":
      return "blocked";
    case "INVALID_DOCUMENT":
      return numberDetail(error.details, "limit") ? "oversize" : null;
    default:
      return null;
  }
}

/**
 * Maps a refused PDF preview onto the controls' closed refusal vocabulary.
 *
 * The published facts are the code, the refused `field`, a `limit` when a ceiling refused the
 * document and `retryable` when another attempt may succeed. Where the field names one gate the
 * mapping is exact — a declared media type, a scan verdict, a parse that overran, a page or text
 * ceiling. Where several gates share a code and a field, the member chosen is the general one ("the
 * PDF could not be read") and the server's message names the actual gate, so the panel never claims
 * a specific repair the server did not ask for.
 * @param error Failure the preview route answered with.
 * @returns The refusal member, or `null` when the code is not a document refusal.
 */
function pdfRefusalOf(error: ApiError): PdfRefusal | null {
  const field = stringDetail(error.details, "field");
  switch (error.code) {
    case "INVALID_DOCUMENT":
      if (field === "declared_media_type") {
        return "wrong_media_type";
      }
      if (field === "pages" || numberDetail(error.details, "limit")) {
        return "oversize";
      }
      return "malformed";
    case "POLICY_REJECTED":
      return field === "scan" ? "malicious" : "active_content";
    case "SOURCE_UNAVAILABLE":
      return field === "seconds" ? "timeout" : "scan_unavailable";
    default:
      return null;
  }
}

/**
 * Classifies one rejected input request.
 * @param error Rejection reason of a call, still unknown until narrowed here.
 * @returns The cause the half-specific presentation starts from.
 */
function failureCause(error: unknown): FailureCause {
  if (!(error instanceof ApiError)) {
    return { kind: "transport" };
  }
  if (error.status === 401) {
    return { kind: "expired" };
  }
  if (error.status === 403) {
    return { kind: "csrf" };
  }
  if (error.code === "IDEMPOTENCY_CONFLICT") {
    return { kind: "conflict" };
  }
  if (error.status === 404) {
    return { kind: "not-found", error };
  }
  return { kind: "refused", error };
}

/**
 * Identifies one job draft by its content, so a retry of the same draft reuses its replay key.
 *
 * The signature includes the mode, because the same characters as a locator and as pasted text are
 * two different submissions.
 * @param job Draft the controls reported.
 * @returns A stable signature of the draft's content.
 */
function jobSignature(job: JobDraft): string {
  return job.mode === "url" ? `job:url:${job.url}` : `job:text:${job.text}`;
}

/**
 * Identifies one pasted-experience draft by its content.
 * @param text Experience text the controls reported.
 * @returns A stable signature of the text.
 */
function experienceSignature(text: string): string {
  return `experience:text:${text}`;
}

/**
 * Identifies one preview confirmation by the preview it came from and the text being saved.
 *
 * The preview hash is part of the signature, so confirming a second extraction of the same edit is a
 * different submission rather than a replay of the first.
 * @param contentHash Hash of the text as it was previewed.
 * @param text Confirmed text, edited or unchanged.
 * @returns A stable signature of the confirmation.
 */
function confirmationSignature(contentHash: string, text: string): string {
  return `experience:confirm:${contentHash}:${text}`;
}

/**
 * The saved journey's intake page.
 *
 * Reads the account's journey, then that journey's saved input metadata. The controls below own the
 * draft; this component owns the requests, the replay keys and every state the learner is shown.
 * @returns The intake page, or the waiting, missing-journey or failure state that precedes the form.
 */
export function IntakePage(): JSX.Element {
  const { expireSession, session } = useSession();
  const queryClient = useQueryClient();
  const [jobStage, setJobStage] = useState<JobStage>({ kind: "idle" });
  const [experienceStage, setExperienceStage] = useState<ExperienceStage>({ kind: "idle" });
  const [failures, setFailures] = useState<PageFailures>(NO_FAILURES);
  const [journeyGone, setJourneyGone] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [openText, setOpenText] = useState<OpenText | null>(null);

  // Replay keys per draft signature. Memory only: nothing here is ever written to storage.
  const pendingKeys = useRef<Map<string, string>>(new Map());
  // Set once the session is known to be over, so no further unsafe request is sent with a token the
  // server has already refused.
  const sessionEnded = useRef(false);
  const failureRef = useRef<HTMLDivElement>(null);
  const savedTextRef = useRef<HTMLDivElement>(null);

  /**
   * Ends the in-memory session and stops further writes from this page.
   *
   * The guard is a ref rather than the context value because an in-flight submit holds the old
   * token: without it the second half of a draft would send one more request the server is certain
   * to refuse.
   */
  const endSession = useCallback((): void => {
    sessionEnded.current = true;
    expireSession();
  }, [expireSession]);

  const ownerId = session?.owner_id ?? null;
  const csrfToken = session?.csrf_token ?? null;
  const journeysKey = useMemo(() => [...privateQueryKey(ownerId), "journeys"], [ownerId]);
  const listKey = useMemo(() => [...journeysKey, "list"], [journeysKey]);

  const journeys = useQuery({
    queryKey: listKey,
    queryFn: listJourneys,
    enabled: ownerId !== null,
  });
  const journey: JourneySummary | null = journeys.data?.[0] ?? null;
  const journeyId = journey?.journey_id ?? null;

  const inputsKey = useMemo(
    () => [...journeysKey, "detail", journeyId, "inputs"],
    [journeysKey, journeyId],
  );
  const inputs = useQuery({
    queryKey: inputsKey,
    // The identifier is the one the list proved, so a disabled read never invents a journey path.
    queryFn: () =>
      journeyId === null ? Promise.resolve<readonly InputMetadata[]>([]) : listJourneyInputs(journeyId),
    enabled: ownerId !== null && journeyId !== null,
  });

  const readFailure = journeys.error ?? inputs.error;

  // A 401 from either read ends the in-memory session; the route guard then redirects and explains.
  useEffect(() => {
    if (readFailure instanceof ApiError && readFailure.status === 401) {
      endSession();
    }
  }, [readFailure, endSession]);

  // A failure the form did not itself announce is announced here, and focus follows it so a keyboard
  // user reads the reason before returning to the draft.
  useEffect(() => {
    if (failures.job !== null || failures.experience !== null) {
      failureRef.current?.focus();
    }
  }, [failures]);

  // The saved text is private content that appeared on request, so focus moves to it once it is
  // readable instead of leaving the reader at a button whose panel filled in somewhere below.
  useEffect(() => {
    if (openText?.kind === "loaded") {
      savedTextRef.current?.focus();
    }
  }, [openText]);

  /**
   * Returns the replay key of one draft, minting it for the first attempt.
   * @param signature Content signature of the draft the attempt will send.
   * @returns The key this draft's attempts present.
   */
  const keyFor = useCallback((signature: string): string => {
    const remembered = pendingKeys.current.get(signature);
    if (remembered !== undefined) {
      return remembered;
    }
    const key = crypto.randomUUID();
    pendingKeys.current.set(signature, key);
    return key;
  }, []);

  /**
   * Records one page-level failure for one half of the form.
   * @param half Half the failure belongs to.
   * @param message Sentence the learner reads, already naming what to do next.
   */
  const failHalf = useCallback((half: PageHalf, message: string): void => {
    setFailures((previous) =>
      half === "job" ? { ...previous, job: message } : { ...previous, experience: message },
    );
  }, []);

  /**
   * Reports whether the journey the page was saving for has disappeared from the account's list.
   *
   * The re-read is what tells a journey that is no longer visible from a job locator the build has no
   * copy of, because both answer the identical `NOT_FOUND`. A failed re-read proves nothing about the
   * journey, so it reports "still there" and the original failure is shown instead of inventing a
   * not-found page.
   * @returns True only when the server listed the account's journeys and this one was absent.
   */
  const journeyIsGone = useCallback(async (): Promise<boolean> => {
    if (journeyId === null) {
      return true;
    }
    try {
      const listed = await listJourneys();
      return !listed.some((entry) => entry.journey_id === journeyId);
    } catch {
      return false;
    }
  }, [journeyId]);

  /**
   * Applies the failure causes every input request shares.
   *
   * The caller has already restated or cleared its own stage; this function reports whether it
   * handled the cause, and drops a replay key only where the server's answer settles the attempt.
   * @param cause Classified failure.
   * @param signature Replay key owner of the attempt, or `null` for a request that carries none.
   * @param half Half the failure belongs to.
   * @returns True when the cause was handled here.
   */
  const settleCommonFailure = useCallback(
    (cause: FailureCause, signature: string | null, half: PageHalf): boolean => {
      if (cause.kind === "expired") {
        endSession();
        return true;
      }
      if (signature !== null && (cause.kind === "csrf" || cause.kind === "conflict")) {
        // A refused token stored nothing, and a conflicting key can never replay this draft, so the
        // next attempt mints a fresh key.
        pendingKeys.current.delete(signature);
      }
      if (cause.kind === "csrf") {
        failHalf(half, CSRF_FAILURE);
        return true;
      }
      if (cause.kind === "conflict") {
        failHalf(half, CONFLICT_FAILURE);
        return true;
      }
      if (cause.kind === "transport") {
        failHalf(half, TRANSPORT_FAILURE);
        return true;
      }
      return false;
    },
    [endSession, failHalf],
  );

  /**
   * Presents a failed job save without clearing the draft or dropping a replay key a retry needs.
   *
   * A locator refusal keeps the key: nothing was stored, so the same draft may present the same key
   * again. A vanished journey, a refused token and a conflicting key are settled answers.
   * @param error Rejection reason of the save.
   * @param signature Replay key signature of the draft that was sent.
   * @param usedUrl True when the draft was a locator, the only job draft the service refuses.
   */
  const settleJobFailure = useCallback(
    async (error: unknown, signature: string, usedUrl: boolean): Promise<void> => {
      const cause = failureCause(error);
      setJobStage({ kind: "idle" });
      if (cause.kind === "not-found") {
        pendingKeys.current.delete(signature);
        if (await journeyIsGone()) {
          setJourneyGone(true);
          return;
        }
        // The journey is still listed, so a locator produced this answer and the paste path may work.
        if (usedUrl) {
          setJobStage({
            kind: "refused",
            reason: "unknown_locator",
            message: cause.error.message,
            retryable: false,
          });
          return;
        }
        failHalf("job", cause.error.message);
        return;
      }
      if (cause.kind === "refused" && usedUrl) {
        const reason = jobRefusalOf(cause.error);
        if (reason !== null) {
          setJobStage({
            kind: "refused",
            reason,
            message: cause.error.message,
            retryable: cause.error.retryable,
          });
          return;
        }
      }
      if (settleCommonFailure(cause, signature, "job")) {
        return;
      }
      if (cause.kind === "refused") {
        failHalf("job", cause.error.message);
      }
    },
    [failHalf, journeyIsGone, settleCommonFailure],
  );

  /**
   * Presents a failed experience request.
   *
   * A refused preview keeps its replay key story simple — a preview stores nothing and carries no key
   * — while a refused text save is a failed request rather than a document refusal, because the
   * controls' PDF vocabulary would misdescribe a pasted text.
   * @param error Rejection reason of the request.
   * @param signature Replay key signature of the save, or `null` for a preview.
   * @param previewing True when the failed request was a preview of a chosen PDF.
   */
  const settleExperienceFailure = useCallback(
    async (error: unknown, signature: string | null, previewing: boolean): Promise<void> => {
      const cause = failureCause(error);
      setExperienceStage({ kind: "idle" });
      if (cause.kind === "not-found") {
        if (signature !== null) {
          pendingKeys.current.delete(signature);
        }
        if (await journeyIsGone()) {
          setJourneyGone(true);
          return;
        }
        failHalf("experience", cause.error.message);
        return;
      }
      if (previewing && cause.kind === "refused") {
        const reason = pdfRefusalOf(cause.error);
        if (reason !== null) {
          setExperienceStage({
            kind: "refused",
            reason,
            message: cause.error.message,
            retryable: cause.error.retryable,
          });
          return;
        }
      }
      if (settleCommonFailure(cause, signature, "experience")) {
        return;
      }
      if (cause.kind === "refused") {
        failHalf("experience", cause.error.message);
      }
    },
    [failHalf, journeyIsGone, settleCommonFailure],
  );

  /**
   * Saves the job half of one draft with the key its content owns.
   * @param activeJourneyId Journey the list proved, passed explicitly so the call cannot drift.
   * @param token Session CSRF token for this unsafe call.
   * @param job Job draft exactly as the controls reported it.
   */
  const saveJob = useCallback(
    async (activeJourneyId: string, token: string, job: JobDraft): Promise<void> => {
      const signature = jobSignature(job);
      const idempotencyKey = keyFor(signature);
      setJobStage({ kind: "pending" });
      try {
        const saved =
          job.mode === "url"
            ? await saveJobUrl({
                journeyId: activeJourneyId,
                csrfToken: token,
                idempotencyKey,
                url: job.url,
              })
            : await saveJobText({
                journeyId: activeJourneyId,
                csrfToken: token,
                idempotencyKey,
                text: job.text,
              });
        // The server answered the commit, so the key has done its work and a later save of the same
        // text is a new intent rather than a replay of this one.
        pendingKeys.current.delete(signature);
        setJobStage({ kind: "saved", title: saved.title });
        void queryClient.invalidateQueries({ queryKey: inputsKey });
      } catch (error: unknown) {
        await settleJobFailure(error, signature, job.mode === "url");
      }
    },
    [inputsKey, keyFor, queryClient, settleJobFailure],
  );

  /**
   * Saves — or previews — the experience half of one draft.
   *
   * Pasted experience is a save; a chosen PDF is first sent to the preview route, which stores
   * nothing, and only the learner's explicit confirmation in the preview control commits text.
   * @param activeJourneyId Journey the list proved.
   * @param token Session CSRF token for this unsafe call.
   * @param experience Experience draft exactly as the controls reported it.
   */
  const saveExperience = useCallback(
    async (
      activeJourneyId: string,
      token: string,
      experience: ExperienceDraft,
    ): Promise<void> => {
      setExperienceStage({ kind: "pending" });
      if (experience.mode === "text") {
        const signature = experienceSignature(experience.text);
        try {
          const saved = await saveCandidateText({
            journeyId: activeJourneyId,
            csrfToken: token,
            idempotencyKey: keyFor(signature),
            text: experience.text,
          });
          pendingKeys.current.delete(signature);
          setExperienceStage({ kind: "saved", title: saved.title });
          void queryClient.invalidateQueries({ queryKey: inputsKey });
        } catch (error: unknown) {
          await settleExperienceFailure(error, signature, false);
        }
        return;
      }
      try {
        const preview = await requestCandidatePdfPreview({
          journeyId: activeJourneyId,
          csrfToken: token,
          file: experience.file,
        });
        setExperienceStage({ kind: "preview", source: preview });
      } catch (error: unknown) {
        await settleExperienceFailure(error, null, true);
      }
    },
    [inputsKey, keyFor, queryClient, settleExperienceFailure],
  );

  /**
   * Sends one complete draft: the job half first, then the experience half.
   *
   * The halves are independent inputs, so a refused job advert still lets an accepted experience text
   * be saved and each keeps its own answer and replay key.
   * @param draft Draft the controls reported; it is the only copy of the entered content.
   */
  const sendDraft = useCallback(
    async (draft: IntakeDraft): Promise<void> => {
      if (journeyId === null || csrfToken === null) {
        return;
      }
      setFailures(NO_FAILURES);
      setJourneyGone(false);
      await saveJob(journeyId, csrfToken, draft.job);
      if (sessionEnded.current) {
        return;
      }
      await saveExperience(journeyId, csrfToken, draft.experience);
    },
    [csrfToken, journeyId, saveExperience, saveJob],
  );

  /**
   * Commits the text the learner confirmed in the preview control.
   *
   * The preview stays mounted while the save is in flight and after a failure, so an edited buffer is
   * never discarded; a retry of the same confirmation presents the same replay key.
   * @param confirmation Text the learner left in place and the provenance it came from.
   */
  const confirmPreview = useCallback(
    async (confirmation: PreviewConfirmation): Promise<void> => {
      if (journeyId === null || csrfToken === null || experienceStage.kind !== "preview") {
        return;
      }
      const source = experienceStage.source;
      const signature = confirmationSignature(source.content_hash, confirmation.text);
      setFailures((previous) => ({ ...previous, experience: null }));
      setConfirming(true);
      try {
        const saved = await confirmCandidatePreview({
          journeyId,
          csrfToken,
          idempotencyKey: keyFor(signature),
          text: confirmation.text,
          preview: source,
        });
        pendingKeys.current.delete(signature);
        setExperienceStage({ kind: "saved", title: saved.title });
        void queryClient.invalidateQueries({ queryKey: inputsKey });
      } catch (error: unknown) {
        const cause = failureCause(error);
        if (cause.kind === "not-found") {
          pendingKeys.current.delete(signature);
          if (await journeyIsGone()) {
            setJourneyGone(true);
            return;
          }
          failHalf("experience", cause.error.message);
          return;
        }
        if (cause.kind === "refused") {
          failHalf("experience", cause.error.message);
          return;
        }
        settleCommonFailure(cause, signature, "experience");
      } finally {
        setConfirming(false);
      }
    },
    [
      csrfToken,
      experienceStage,
      failHalf,
      inputsKey,
      journeyId,
      journeyIsGone,
      keyFor,
      queryClient,
      settleCommonFailure,
    ],
  );

  /**
   * Reads one saved input's exact text, in response to the learner asking for it.
   * @param inputId Identifier from the metadata list.
   */
  const showSavedText = useCallback(
    async (inputId: string): Promise<void> => {
      if (journeyId === null) {
        return;
      }
      setOpenText({ kind: "loading", inputId });
      try {
        const stored = await readJourneyInput({ journeyId, inputId });
        setOpenText({ kind: "loaded", inputId, text: stored.text });
      } catch (error: unknown) {
        if (error instanceof ApiError && error.status === 401) {
          endSession();
          return;
        }
        setOpenText({
          kind: "failed",
          inputId,
          message: error instanceof ApiError ? error.message : TRANSPORT_FAILURE,
        });
      }
    },
    [endSession, journeyId],
  );

  const jobResult = jobResultOf(jobStage);
  const experienceResult = experienceResultOf(experienceStage);
  const journeyMissing =
    journeyGone || (journeyId !== null && isNotFoundError(inputs.error));

  /**
   * Renders the alert for a failure that is not a content refusal.
   * @returns The focused alert, or `null` when neither half failed.
   */
  const failurePanel = (): JSX.Element | null => {
    if (failures.job === null && failures.experience === null) {
      return null;
    }
    return (
      <div className={fieldStyles.resultRejected} ref={failureRef} role="alert" tabIndex={-1}>
        <p className={fieldStyles.resultTitle}>These inputs were not saved</p>
        {failures.job === null ? null : (
          <p className={fieldStyles.resultText}>Job input: {failures.job}</p>
        )}
        {failures.experience === null ? null : (
          <p className={fieldStyles.resultText}>Experience input: {failures.experience}</p>
        )}
      </div>
    );
  };

  /**
   * Renders the state for a journey the server no longer lists for this session.
   * @returns The alert with the way back to the journey page.
   */
  const missingJourneyPanel = (): JSX.Element => (
    <div className={fieldStyles.resultRejected} role="alert">
      <p className={fieldStyles.resultTitle}>The journey is no longer available</p>
      <p className={fieldStyles.resultText}>
        This page saves inputs for the one journey your account holds, and the server no longer
        reports that journey for this session. Nothing was saved here.
      </p>
      <p>
        <Link className={shellStyles.textLink} to="/app/journey">
          Open your journey
        </Link>
      </p>
    </div>
  );

  /**
   * Renders the retry panel for a failed read of the journey list or the saved inputs.
   * @param title Heading naming what could not be read.
   * @param retry Repeats the read that failed.
   * @returns The alert with its retry action.
   */
  const readFailurePanel = (title: string, retry: () => void): JSX.Element => (
    <div className={fieldStyles.resultRejected} role="alert">
      <p className={fieldStyles.resultTitle}>{title}</p>
      <p className={fieldStyles.resultText}>
        Nothing has been changed. Try again; if it keeps failing, the service is unavailable.
      </p>
      <div className={fieldStyles.actions}>
        <button className={fieldStyles.button} onClick={retry} type="button">
          Try again
        </button>
      </div>
    </div>
  );

  /**
   * Renders the text panel of one saved input, in the state the last read left it.
   * @param input The metadata entry whose text was requested.
   * @param open The read state, which belongs to this input.
   * @returns The panel with the loading, failure or loaded text.
   */
  const savedTextPanel = (input: InputMetadata, open: OpenText): JSX.Element => (
    // The panel is a focus target (`tabIndex={-1}`) so the read text, once it arrives, is where the
    // reader is, rather than somewhere below the button they just pressed.
    <div className={fieldStyles.preview} id={`${input.input_id}-text`} ref={savedTextRef} tabIndex={-1}>
      <h4 className={fieldStyles.previewTitle}>Saved text</h4>
      {open.kind === "loading" ? <LoadingState label="Reading the saved text" /> : null}
      {open.kind === "failed" ? <p className={fieldStyles.error}>{open.message}</p> : null}
      {open.kind === "loaded" ? (
        <div className={fieldStyles.field}>
          <label className={fieldStyles.label} htmlFor={`${input.input_id}-text-value`}>
            The exact stored text of {input.title}
          </label>
          <textarea
            className={fieldStyles.previewText}
            id={`${input.input_id}-text-value`}
            readOnly
            rows={12}
            value={open.text}
          />
          <p className={fieldStyles.hint}>
            This is the authoritative text the snapshot recorded, re-checked against its content
            hash by the server. It is not extracted, summarised or regenerated here.
          </p>
        </div>
      ) : null}
    </div>
  );

  /**
   * Renders one saved input's metadata and the way to read its text.
   * @param input Metadata entry the list reported.
   * @returns The list item with its identity, hash, version and text control.
   */
  const savedInputItem = (input: InputMetadata): JSX.Element => {
    const open = openText !== null && openText.inputId === input.input_id ? openText : null;
    return (
      <li key={input.input_id}>
        <h3 className={fieldStyles.previewTitle}>{input.title}</h3>
        <p className={fieldStyles.hint}>
          Kind <code>{input.kind}</code>; version {input.version}; {input.byte_count} bytes; scope{" "}
          <code>{input.visibility}</code>; saved {input.created_at}
        </p>
        {input.publisher === null ? null : (
          <p className={fieldStyles.hint}>Publisher {input.publisher}</p>
        )}
        <p className={fieldStyles.hint}>
          Content hash <code>{input.content_hash}</code>
        </p>
        <div className={fieldStyles.actions}>
          <button
            aria-expanded={open !== null}
            className={fieldStyles.secondaryButton}
            onClick={() => {
              void showSavedText(input.input_id);
            }}
            type="button"
          >
            Show the saved text
          </button>
        </div>
        {open === null ? null : savedTextPanel(input, open)}
      </li>
    );
  };

  /**
   * Renders the authoritative metadata of every saved input.
   * @returns The named section, its loading, empty, failure or list states.
   */
  const savedInputsSection = (): JSX.Element => (
    <section aria-labelledby="saved-inputs-title">
      <h2 className={fieldStyles.title} id="saved-inputs-title">
        Saved inputs
      </h2>
      <p className={fieldStyles.lede}>
        This is what the server holds for this journey: kinds, titles, hashes and versions. The text
        itself is read only when you ask for it, and a PDF is never extracted again without a new
        preview.
      </p>
      {inputs.status === "pending" ? <LoadingState label="Loading the saved inputs" /> : null}
      {inputs.status === "error" && !journeyMissing
        ? readFailurePanel("The saved inputs could not be loaded", () => {
            void inputs.refetch();
          })
        : null}
      {inputs.status === "success" && (inputs.data ?? []).length === 0 ? (
        <p className={fieldStyles.hint}>No input is saved for this journey yet.</p>
      ) : null}
      {(inputs.data ?? []).length === 0 ? null : (
        <ul className={fieldStyles.summaryList}>{(inputs.data ?? []).map(savedInputItem)}</ul>
      )}
    </section>
  );

  /**
   * Renders the state that precedes the form: the journey read, a missing journey or no journey.
   * @returns The waiting, failure, missing or form element.
   */
  const body = ((): JSX.Element => {
    if (journeys.status === "pending") {
      return <LoadingState label="Loading your journey" />;
    }
    if (journeys.status === "error") {
      return readFailurePanel("Your journey could not be loaded", () => {
        void journeys.refetch();
      });
    }
    if (journeyMissing) {
      return missingJourneyPanel();
    }
    if (journey === null) {
      return (
        <div className={fieldStyles.resultRejected}>
          <p className={fieldStyles.resultTitle}>Save a journey first</p>
          <p className={fieldStyles.resultText}>
            Inputs belong to the one journey your account holds, and this account has none yet.
          </p>
          <p>
            <Link className={shellStyles.textLink} to="/app/journey">
              Set up your journey
            </Link>
          </p>
        </div>
      );
    }
    return (
      <>
        {failurePanel()}
        {confirming ? (
          <p className={fieldStyles.status} role="status">
            Saving the confirmed text…
          </p>
        ) : null}
        <IntakeFields
          draftOwner={ownerId ?? ""}
          experienceResult={experienceResult}
          jobResult={jobResult}
          onCancelPreview={() => {
            // Only the transient preview is discarded; the chosen file stays in the controls.
            setExperienceStage({ kind: "idle" });
          }}
          onConfirmPreview={(confirmation) => {
            void confirmPreview(confirmation);
          }}
          onSubmit={(draft) => {
            void sendDraft(draft);
          }}
        />
        {savedInputsSection()}
      </>
    );
  })();

  return (
    <section className={fieldStyles.section} aria-labelledby="intake-title">
      <h1 className={fieldStyles.title} id="intake-title">
        Job and experience
      </h1>
      <p className={fieldStyles.lede}>
        Save the job you are targeting and the experience you want considered. Both stay private to
        this journey: a job address is resolved by the server, a PDF is previewed first, and nothing
        is stored until you save it.
      </p>
      {body}
    </section>
  );
}
