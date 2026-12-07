/*
 * The one write the onboarding rail performs on the journey resource.
 *
 * It is a module of its own rather than a function beside the rail component, because a component
 * module that also exports values stops being a Fast Refresh boundary: the body is pure, so it can
 * live here and be proved without rendering anything.
 */
import { ApiError } from "../../api/client";
import type { JourneyCreatePayload, JourneyDetail } from "../../api/client";
import type { DraftAvailability, DraftGoal } from "./onboardingDraft";
import { MINUTES_PER_HOUR } from "./onboardingValidation";

/** What the review step's one action is doing, as one closed set. */
export type ReviewStage =
  | { readonly kind: "idle" }
  | { readonly kind: "creating" }
  | { readonly kind: "failed"; readonly message: string };

/**
 * Reads today's local calendar day as `YYYY-MM-DD`, the shape the create route requires.
 *
 * `toISOString` is deliberately not used: it converts to UTC, so west of Greenwich in the evening it
 * would report tomorrow as the journey's first study day.
 * @returns Today's local date.
 */
function todayText(): string {
  const now = new Date();
  const pad = (value: number): string => String(value).padStart(2, "0");
  return `${String(now.getFullYear())}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/**
 * Builds the request body the review step submits.
 *
 * It is the documented create body and nothing else: no owner, no journey identifier and no version
 * member, because the owner comes from the session and the identifier from the server. The goal's
 * title becomes the journey title, so the record the learner creates is the one the review named, and
 * the availability answers are sent in the units the contract freezes. The journey starts today: the
 * rail collects a duration rather than a start date, and every later plan is dated from its first
 * study day.
 * @param goal The goal answers the rail holds.
 * @param availability The availability answers the rail holds.
 * @returns The create payload.
 * @throws Error If a number is not whole, which means validation was skipped; that is a defect in the
 * rail rather than a learner error, so it fails loudly instead of sending a rounded answer.
 */
export function createPayloadOf(
  goal: DraftGoal,
  availability: DraftAvailability,
): JourneyCreatePayload {
  const weeks = Number(availability.durationWeeks.trim());
  const hoursPerWeek = Number(availability.hoursPerWeek.trim());
  if (!Number.isInteger(weeks) || !Number.isInteger(hoursPerWeek)) {
    throw new Error("the journey was built before the availability answers were validated");
  }
  const title = goal.title.trim();
  return {
    title: title === "" ? null : title,
    mode: availability.mode,
    starts_on: todayText(),
    duration_weeks: weeks,
    target_date: null,
    final_week_capacity_minutes: null,
    hours_per_week: hoursPerWeek,
    // The cap is entered and bounded in hours; the route stores minutes, so it is converted once.
    total_cap_minutes:
      availability.totalCapHours.trim() === ""
        ? null
        : Number(availability.totalCapHours.trim()) * MINUTES_PER_HOUR,
  };
}

/**
 * Reads the signature of the answers one create attempt sends.
 *
 * It decides whether a retry may replay the previous key or has to present a fresh one, so it covers
 * exactly the members the payload carries.
 * @param payload The create body the attempt will send.
 * @returns A stable signature of that body.
 */
export function payloadSignature(payload: JourneyCreatePayload): string {
  return JSON.stringify(payload);
}

/**
 * Reads the sentence the create action shows for a refusal.
 *
 * A documented failure renders the server's own allowlisted message. A transport failure says so
 * without claiming anything about the commit, because a dropped request proves nothing either way.
 * @param error Rejection reason of the create request, still unknown until narrowed here.
 * @returns The sentence to render.
 */
export function describeCreateFailure(error: unknown): string {
  if (!(error instanceof ApiError)) {
    return (
      "The request did not reach the server, so nothing is known about this journey. Every answer " +
      "you entered is still here; choose Create journey to send it again."
    );
  }
  return error.message;
}

/**
 * Reads the create action's stage from a request that is in flight or has failed.
 * @param pending True while the create request is open.
 * @param failure The failure sentence to show, or `null` when the last attempt did not fail.
 * @returns The stage the review step renders.
 */
export function reviewStageOf(pending: boolean, failure: string | null): ReviewStage {
  if (pending) {
    return { kind: "creating" };
  }
  return failure === null ? { kind: "idle" } : { kind: "failed", message: failure };
}

/**
 * Reports whether a document the create route returned names a committed journey.
 *
 * A create that answered with an envelope but no identifier has not created what the rail reports, so
 * the completion callback is not called for it.
 * @param journey The journey the create route answered with.
 * @returns True when the document carries both an identifier and a version.
 */
export function isCommittedJourney(journey: JourneyDetail): boolean {
  return journey.journey_id !== "" && journey.version >= 1;
}
