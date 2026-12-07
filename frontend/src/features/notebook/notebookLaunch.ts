/*
 * The Notebook launch: the activity one address names, the parser that reads it out of a query, and
 * the producer that writes the one address a link may carry.
 *
 * This module is the only place a launch query is read or built, so the page, the hook and a
 * producer cannot disagree about what an address means. Everything it returns is still untrusted:
 * the parser states which activity and plan version the address named, and never that the plan
 * schedules that activity, that it is assessable or that the visitor owns it. Those are the progress
 * and activities reads' decisions, taken after this parse.
 */

/** The path the launch is mounted at; the address still names no journey and no owner. */
const NOTEBOOK_PATH = "/app/journey/notebook";

/** The prefix every stored activity reference the producer writes begins with. */
const ACTIVITY_PREFIX = "activity:";

/**
 * The spelling a plan version may be written with: decimal digits only.
 *
 * A sign, a decimal point, an exponent or whitespace is refused rather than read as a number, so an
 * address the producer never writes is never quietly canonicalised into one it does.
 */
const PLAN_PATTERN = /^[0-9]+$/;

/** One requested activity launch, as the address carries it. */
export type NotebookLaunchIntent = {
  /** Stored activity identifier the link named, still unvalidated against the plan. */
  readonly activityId: string;
  /** Plan version the link was made against, still unvalidated against the report. */
  readonly planVersion: number;
};

/** The four outcomes of reading a launch out of the address. */
export type LaunchParse =
  | { readonly kind: "absent" }
  | { readonly kind: "valid"; readonly intent: NotebookLaunchIntent }
  | { readonly kind: "incomplete"; readonly missing: "activity" | "plan" }
  | { readonly kind: "malformed"; readonly parameter: "activity" | "plan" };

/**
 * Reports whether one launch parameter was written more than once.
 *
 * The producer writes each name exactly once, and honouring `get`'s first value would silently drop
 * the second activity the address names, so a repetition is refused as malformed.
 * @param searchParams Query the address carried.
 * @param name Parameter name to count.
 * @returns True when the name occurs more than once.
 */
function isRepeated(searchParams: URLSearchParams, name: string): boolean {
  return searchParams.getAll(name).length > 1;
}

/**
 * Reports whether one value names an activity reference the producer could have written.
 *
 * Only the prefix and a non-empty remainder are checked: no trimming happens, so two spellings of
 * one identifier never compare equal, and the identifier's own shape is the plan read's business.
 * @param value Decoded parameter value, still untrusted.
 * @returns True when the value carries the prefix and at least one character after it.
 */
function isActivityReference(value: string): boolean {
  return value.startsWith(ACTIVITY_PREFIX) && value.length > ACTIVITY_PREFIX.length;
}

/**
 * Reads one plan version parameter as a positive whole number.
 *
 * Leading zeros are accepted and compare numerically, because a version spelled with a zero is
 * unambiguous. Anything that is not a whole positive integer — an empty value, a sign, a decimal
 * point, an exponent, whitespace, zero, or a magnitude the numeric type cannot hold as an integer —
 * is refused rather than coerced.
 * @param value Decoded parameter value, still untrusted.
 * @returns The version as a number, or null when the value is not one.
 */
function parsePlanVersion(value: string): number | null {
  if (!PLAN_PATTERN.test(value)) {
    return null;
  }
  const version = Number(value);
  return Number.isInteger(version) && version > 0 ? version : null;
}

/**
 * Reads one launch out of a URL's query, without touching the network or storage.
 *
 * Presence is `has`, so an empty value is a stated value and refuses as malformed rather than
 * reading as absent or incomplete. The parameters are checked activity first and plan second, so a
 * defective activity is reported before a defective plan; `incomplete` is reported only when
 * exactly one name is present and that name carried a usable value. Unknown names are ignored, and
 * nothing here validates a journey, an owner, a session, an approval or an identifier's UUID shape.
 * @param searchParams Query the address carried, as the router parsed it.
 * @returns One of the four parse outcomes.
 */
export function parseNotebookLaunch(searchParams: URLSearchParams): LaunchParse {
  const hasActivity = searchParams.has("activity");
  const hasPlan = searchParams.has("plan");

  // Neither name is present, so there is nothing to read: the ordinary entry is the page.
  if (!hasActivity && !hasPlan) {
    return { kind: "absent" };
  }

  // `get` returns null only for a name that is absent, so the two readings agree on presence while
  // an empty value stays a stated value that refuses below.
  const activity = searchParams.get("activity");
  const rawPlan = searchParams.get("plan");

  // The activity is checked first, so the earlier of two defects is the one reported.
  if (hasActivity && (isRepeated(searchParams, "activity") || activity === null || !isActivityReference(activity))) {
    return { kind: "malformed", parameter: "activity" };
  }

  const planVersion = rawPlan === null ? null : parsePlanVersion(rawPlan);
  if (hasPlan && (isRepeated(searchParams, "plan") || planVersion === null)) {
    return { kind: "malformed", parameter: "plan" };
  }

  // Both present values are usable, so a missing name is the only defect left to report.
  if (activity === null) {
    return { kind: "incomplete", missing: "activity" };
  }
  if (planVersion === null) {
    return { kind: "incomplete", missing: "plan" };
  }

  return { kind: "valid", intent: { activityId: activity, planVersion } };
}

/**
 * Builds the one address a producer links to; the only place a launch query is written.
 *
 * The query is serialised rather than concatenated, so a colon in a stored reference is written as
 * `%3A` and a value with a reserved character survives the round trip. Parsing a produced path
 * returns the same intent, which the module's tests assert as a property.
 * @param activityId Stored activity identifier the link names, as the plan read published it.
 * @param planVersion Plan version the link is made against, as the progress report published it.
 * @returns The absolute in-app path carrying both parameters exactly once.
 */
export function notebookLaunchPath(activityId: string, planVersion: number): string {
  const query = new URLSearchParams({
    activity: activityId,
    plan: String(planVersion),
  });
  return `${NOTEBOOK_PATH}?${query.toString()}`;
}
