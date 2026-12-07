/*
 * The versioned device-local draft of the onboarding rail.
 *
 * The rail keeps its unfinished answers in one `localStorage` entry, because ADR-015 §4 deliberately
 * has no server-side draft record in M5: the durable parts are the committed skill profile (step 3)
 * and the journey the review step creates. This module is the whole of that device state — one
 * reader, one writer and one clearer — so no step component has to know a storage key or a shape.
 *
 * **Only non-secret answers are held.** The draft carries the step the learner reached, the goal
 * type with its title and outcome, the chosen canonical skills with their self-reported levels, the
 * optional experience references and the availability answers. It never holds a password, a session
 * token, a CV, a job advert or a URL: the account step's credentials live in the auth form's state
 * for the duration of one request, and a CV or an advert is added on the goal page after the journey
 * exists (`IntakePage`), so the rail has none to store.
 *
 * **A draft is bounded.** Every text member is length-capped and the skill count is capped, so a
 * learner cannot grow the entry without limit and a corrupted entry fails a check instead of
 * becoming a render.
 *
 * **A bad draft is ignored, never half-restored.** The stored version is read first; an unknown
 * version, a malformed value or a step this rail does not publish discards the whole entry rather
 * than resuming the learner into a partially understood state.
 */
import type { SelfReportedLevel } from "../../api/skillProfile";
import type { GoalType } from "../../api/goal";
import type { JourneyMode } from "../../api/client";
import { isOnboardingStepId } from "./onboardingSteps";
import type { OnboardingStepId } from "./onboardingTypes";

/** Storage key of the rail's one draft entry. */
export const ONBOARDING_DRAFT_KEY = "roleward.onboarding.draft";

/** Version of the stored document; a stored draft at any other version is ignored. */
export const ONBOARDING_DRAFT_VERSION = 2;

/** Longest goal title the draft stores; the goal contract's own title ceiling. */
const GOAL_TITLE_MAX = 200;

/** Longest goal outcome statement the draft stores; the goal contract's own ceiling. */
const GOAL_OUTCOME_MAX = 1000;

/** Longest experience reference the draft stores, in characters. */
export const REFERENCE_MAX = 120;

/** Most experience references one skill may carry, so the entry stays bounded. */
export const REFERENCES_MAX = 5;

/** Longest canonical skill identifier the draft stores; the contract's own identifier ceiling. */
const SKILL_ID_MAX = 64;

/** Most skills one draft may keep, so the entry stays bounded. */
const SKILLS_MAX = 40;

/** Every level the closed self-reported vocabulary publishes. */
export const SELF_REPORTED_LEVELS: readonly SelfReportedLevel[] = [
  "never",
  "basics",
  "project_use",
  "regular_use",
];

/** The two preparation modes the journey contract publishes, in the form's own order. */
export const JOURNEY_MODES: readonly JourneyMode[] = ["career_transition", "interview_sprint"];

/**
 * One skill the learner selected, with the level they report and the references they typed.
 *
 * `skillId` is a canonical `skill:<slug>` identifier from the reviewed catalogue; the rail never
 * mints one. `level` is `null` until the learner answers, so a default is never invented on their
 * behalf: the step refuses to advance until they choose from the closed vocabulary.
 */
export type DraftSkill = {
  /** Canonical skill identifier the learner chose. */
  readonly skillId: string;
  /** The learner's own level for that skill, or `null` before they answer; never evidence. */
  readonly level: SelfReportedLevel | null;
  /**
   * Experience references the learner says support the level, each once.
   *
   * They are the learner's own words rather than the profile contract's canonical
   * `experience:<uuid7>` identifiers, so they stay in this draft and are not sent with the profile
   * commit: a canonical reference exists once the experience itself is saved on the journey.
   */
  readonly references: readonly string[];
};

/** The goal half of the draft: the closed type with the learner's own words. */
export type DraftGoal = {
  /** Closed goal kind, or `null` before the learner chose one. */
  readonly type: GoalType | null;
  /** Short title the learner typed. */
  readonly title: string;
  /** What reaching the goal looks like, as the learner stated it. */
  readonly outcome: string;
};

/** The availability half of the draft: exactly the journey constraints step 4 collects. */
export type DraftAvailability = {
  /** Which preparation mode the journey will record. */
  readonly mode: JourneyMode;
  /** Number of study weeks, as the text of the control. */
  readonly durationWeeks: string;
  /**
   * Weekly study hours, as the text of the control.
   *
   * Hours rather than minutes because the create route declares `hours_per_week` as a whole number
   * and derives each week's capacity from it; the step shows the minutes that follows from.
   */
  readonly hoursPerWeek: string;
  /** Optional hard ceiling on total study hours, as the text of the control. */
  readonly totalCapHours: string;
};

/** Everything one draft stores. */
export type OnboardingDraft = {
  /** Step the learner had reached when the draft was last written. */
  readonly step: OnboardingStepId;
  /** The goal answers. */
  readonly goal: DraftGoal;
  /** The selected skills, in the order the learner chose them. */
  readonly skills: readonly DraftSkill[];
  /** The availability answers. */
  readonly availability: DraftAvailability;
};

/** A JSON object parsed from storage, before any member is trusted. */
type JsonObject = Record<string, unknown>;

/**
 * Builds the draft a first-time visitor starts from.
 *
 * Nothing is invented except the preparation mode, which is a closed control with a documented
 * default; a duration and a weekly budget are the learner's own commitments, so they start empty.
 * @returns The empty draft, on the account step.
 */
export function emptyDraft(): OnboardingDraft {
  return {
    step: "account",
    goal: { type: null, title: "", outcome: "" },
    skills: [],
    availability: {
      mode: "career_transition",
      durationWeeks: "",
      hoursPerWeek: "",
      totalCapHours: "",
    },
  };
}

/**
 * Reports whether a parsed value is a non-null JSON object.
 * @param value Value parsed from storage, still untrusted.
 * @returns True when members may be read from the value.
 */
function isRecord(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Reports whether a parsed value is a bounded string.
 * @param value Member of a parsed draft.
 * @param max Longest acceptable text, in characters.
 * @returns True when the value is a string within the bound.
 */
function isBoundedText(value: unknown, max: number): value is string {
  return typeof value === "string" && value.length <= max;
}

/**
 * Reports whether a parsed value is one of the closed goal types.
 * @param value Member of a parsed draft.
 * @returns True for `role`, `project` or `new_stack`.
 */
function isGoalType(value: unknown): value is GoalType {
  return value === "role" || value === "project" || value === "new_stack";
}

/**
 * Reports whether a parsed value is one of the closed self-reported levels.
 * @param value Member of a parsed draft.
 * @returns True for `never`, `basics`, `project_use` or `regular_use`.
 */
function isLevel(value: unknown): value is SelfReportedLevel {
  return SELF_REPORTED_LEVELS.some((level) => level === value);
}

/**
 * Reports whether a parsed value is one of the journey contract's preparation modes.
 * @param value Member of a parsed draft.
 * @returns True for `career_transition` or `interview_sprint`.
 */
function isJourneyMode(value: unknown): value is JourneyMode {
  return JOURNEY_MODES.some((mode) => mode === value);
}

/**
 * Splits one reference control into the bounded list the draft stores.
 *
 * The control is one optional text field per skill, so a note may name more than one place: the
 * text is split on commas, trimmed, emptied of blank members, capped in count and length. Applying
 * the same bound here as the draft reader means a value shown in the control is a value the draft
 * can always read back.
 * @param text Text the learner typed into one skill's reference field.
 * @returns The bounded references, each once, in the order they were typed.
 */
export function boundedReferenceList(text: string): readonly string[] {
  const seen = new Set<string>();
  for (const part of text.split(",")) {
    const entry = part.trim().slice(0, REFERENCE_MAX);
    if (entry !== "") {
      seen.add(entry);
    }
    // The draft keeps a bounded number of references, so the extra members are dropped here rather
    // than written and lost on the next read.
    if (seen.size === REFERENCES_MAX) {
      break;
    }
  }
  return [...seen];
}

/**
 * Reads one option member that may be `null` before the learner answered it.
 * @param value Member of a parsed draft.
 * @param check Predicate the answer must satisfy when it is not `null`.
 * @returns The answer, or `null` for a member that is deliberately absent.
 * @throws Error Never; a failed check returns `null` so the caller can discard the draft.
 */
function optionOf<T>(value: unknown, check: (candidate: unknown) => candidate is T): T | null {
  return check(value) ? value : null;
}

/**
 * Proves the goal half of a parsed draft.
 * @param value Member of a parsed draft, still untrusted.
 * @returns The goal answers, or `null` when any member is unreadable.
 */
function readGoal(value: unknown): DraftGoal | null {
  if (!isRecord(value)) {
    return null;
  }
  if (!isBoundedText(value.title, GOAL_TITLE_MAX) || !isBoundedText(value.outcome, GOAL_OUTCOME_MAX)) {
    return null;
  }
  // The type is the only member that may be absent, because it starts unanswered.
  if (value.type !== null && !isGoalType(value.type)) {
    return null;
  }
  return { type: optionOf(value.type, isGoalType), title: value.title, outcome: value.outcome };
}

/**
 * Proves one selected skill of a parsed draft.
 * @param value Member of a parsed draft's skill list, still untrusted.
 * @returns The selected skill, or `null` when any member is unreadable.
 */
function readSkill(value: unknown): DraftSkill | null {
  if (!isRecord(value) || !isBoundedText(value.skillId, SKILL_ID_MAX) || value.skillId === "") {
    return null;
  }
  // A level is either the learner's answer or deliberately absent; anything else is unreadable.
  if (value.level !== null && !isLevel(value.level)) {
    return null;
  }
  if (!Array.isArray(value.references) || value.references.length > REFERENCES_MAX) {
    return null;
  }
  const references = value.references.filter((entry: unknown) => isBoundedText(entry, REFERENCE_MAX));
  // A reference list that lost an entry is a draft this build cannot read, so it is refused whole.
  if (references.length !== value.references.length) {
    return null;
  }
  return {
    skillId: value.skillId,
    level: value.level === null ? null : value.level,
    references,
  };
}

/**
 * Proves the availability half of a parsed draft.
 * @param value Member of a parsed draft, still untrusted.
 * @returns The availability answers, or `null` when any member is unreadable.
 */
function readAvailability(value: unknown): DraftAvailability | null {
  if (!isRecord(value) || !isJourneyMode(value.mode)) {
    return null;
  }
  const bounded = [value.durationWeeks, value.hoursPerWeek, value.totalCapHours];
  if (!bounded.every((entry: unknown) => isBoundedText(entry, 8))) {
    return null;
  }
  return {
    mode: value.mode,
    durationWeeks: value.durationWeeks as string,
    hoursPerWeek: value.hoursPerWeek as string,
    totalCapHours: value.totalCapHours as string,
  };
}

/**
 * Proves one parsed draft document.
 * @param document Value parsed from the stored entry, still untrusted.
 * @returns The draft, or `null` when the version or any member is unreadable.
 */
function readDraft(document: unknown): OnboardingDraft | null {
  if (!isRecord(document) || document.version !== ONBOARDING_DRAFT_VERSION) {
    return null;
  }
  if (!isOnboardingStepId(document.step)) {
    return null;
  }
  const goal = readGoal(document.goal);
  const availability = readAvailability(document.availability);
  if (goal === null || availability === null || !Array.isArray(document.skills)) {
    return null;
  }
  if (document.skills.length > SKILLS_MAX) {
    return null;
  }
  const skills = document.skills.map((entry: unknown) => readSkill(entry));
  if (skills.some((entry: DraftSkill | null) => entry === null)) {
    return null;
  }
  return {
    step: document.step,
    goal,
    skills: skills.filter((entry: DraftSkill | null): entry is DraftSkill => entry !== null),
    availability,
  };
}

/**
 * Reads this browser's storage, or `null` when the environment has none or refuses access.
 *
 * A private-browsing window and a blocked third-party context both throw on the access itself, and
 * a rail that cannot keep a draft must still work: the caller treats `null` as "no draft".
 * @returns The storage object, or `null`.
 */
function deviceStorage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

/**
 * Reads the draft this browser holds.
 *
 * A corrupted entry, an entry written by another version of the rail and an entry naming a step this
 * rail does not publish are all ignored rather than half-restored: the learner starts from the empty
 * draft instead of from values no step could have produced.
 * @returns The restored draft, or `null` when nothing usable is stored.
 */
export function readOnboardingDraft(): OnboardingDraft | null {
  const storage = deviceStorage();
  if (storage === null) {
    return null;
  }
  let stored: string | null;
  try {
    stored = storage.getItem(ONBOARDING_DRAFT_KEY);
  } catch {
    return null;
  }
  if (stored === null) {
    return null;
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(stored);
  } catch {
    // A truncated or hand-edited entry is not a draft; the stored entry is dropped below.
    parsed = undefined;
  }
  const draft = readDraft(parsed);
  if (draft === null) {
    return null;
  }
  return draft;
}

/**
 * Writes the draft this browser keeps.
 *
 * The entry is the serialised value and nothing else — no marker, no second key — so a test can read
 * it back and prove what a reload restores. A storage that refuses the write (quota, private mode)
 * is reported as a failure rather than thrown, because the rail still works without a draft.
 * @param draft Draft to store.
 * @returns True when the entry was written.
 */
export function writeOnboardingDraft(draft: OnboardingDraft): boolean {
  const storage = deviceStorage();
  if (storage === null) {
    return false;
  }
  try {
    storage.setItem(
      ONBOARDING_DRAFT_KEY,
      JSON.stringify({ version: ONBOARDING_DRAFT_VERSION, ...draft }),
    );
    return true;
  } catch {
    return false;
  }
}

/**
 * Removes the draft this browser keeps.
 *
 * It is called when the rail completes and when the learner signs out, so a finished or abandoned
 * account leaves no answers behind on the device.
 */
export function clearOnboardingDraft(): void {
  const storage = deviceStorage();
  if (storage === null) {
    return;
  }
  try {
    storage.removeItem(ONBOARDING_DRAFT_KEY);
  } catch {
    // Nothing is left to do: the entry could not be read either, so no step can resume from it.
  }
}
