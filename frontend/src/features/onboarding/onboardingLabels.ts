/*
 * The words the rail uses for the closed vocabularies it presents.
 *
 * They live in one module so the step that offers a choice and the review step that summarises it
 * cannot label the same value two different ways.
 */
import type { GoalType } from "../../api/goal";
import type { JourneyMode } from "../../api/client";
import type { SelfReportedLevel } from "../../api/skillProfile";

/** How each closed goal type is offered and summarised. */
export const GOAL_TYPE_LABELS: Readonly<Record<GoalType, string>> = {
  role: "A role I am preparing for",
  project: "A project I want to build",
  new_stack: "A technology stack I want to learn",
};

/** Every goal type the goal contract publishes, in the order the rail offers them. */
export const GOAL_TYPES: readonly GoalType[] = ["role", "project", "new_stack"];

/** How each closed self-reported level is offered; every label says whose answer it is. */
export const LEVEL_LABELS: Readonly<Record<SelfReportedLevel, string>> = {
  never: "Self-reported: never used it",
  basics: "Self-reported: know the basics",
  project_use: "Self-reported: used it in a project",
  regular_use: "Self-reported: use it regularly",
};

/** How each preparation mode is offered; the labels are the journey form's own words. */
export const MODE_LABELS: Readonly<Record<JourneyMode, string>> = {
  career_transition: "Career transition",
  interview_sprint: "Interview sprint",
};

/** Every mode the journey contract publishes, in the journey form's own order. */
export const JOURNEY_MODES: readonly JourneyMode[] = ["career_transition", "interview_sprint"];
