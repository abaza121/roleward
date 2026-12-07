/**
 * The goal editor: the closed goal type, a short title, the outcome that reaching it means, and the
 * provenance that decides where the goal's targets come from.
 *
 * The editor owns no request. It renders the answers, validates nothing itself and saves nothing:
 * the page validates the draft before a write and decides what a refusal means, so one rule cannot
 * disagree between the control that shows a message and the write that refused it.
 *
 * **The template picker is provenance, not decoration.** A `project` or `new_stack` goal has no
 * advert, so its targets resolve only from a reviewed template; the picker therefore offers exactly
 * the templates of the chosen type, with the template's own document version and targets shown so the
 * learner reads what the goal would ask for before saving it. A `role` goal renders no picker at all,
 * because the goal contract forbids a role goal naming a template.
 *
 * @param props The draft, the answers' messages, the templates and the type-specific control block.
 * @returns The goal editor's labelled controls.
 */
import type { JSX, ReactNode } from "react";
import type { GoalTemplate, GoalType } from "../../api/goal";
import {
  GOAL_FIELD_LABELS,
  GOAL_OUTCOME_MAX,
  GOAL_TITLE_MAX,
  GOAL_TYPE_CHOICES,
  GOAL_TYPE_LABELS,
  type GoalDraft,
  type GoalDraftError,
  type GoalField,
  templateTargets,
} from "./goalView";
import styles from "./GoalPage.module.css";

/** Props of the goal editor. */
export type GoalEditorProps = {
  /** Identifier prefix that keeps this page's controls apart from any other region's. */
  readonly prefix: string;
  /** The answers currently on screen. */
  readonly draft: GoalDraft;
  /** Messages to show, or an empty list before a save attempt. */
  readonly errors: readonly GoalDraftError[];
  /** Reviewed templates the picker may offer, or an empty list while none is readable. */
  readonly templates: readonly GoalTemplate[];
  /** Whether a save is in flight, which disables the controls but never clears them. */
  readonly busy: boolean;
  /** Applies one change to the answers. */
  readonly onChange: (draft: GoalDraft) => void;
  /** The type-specific provenance block the page composes: the picker, or the advert and CV intake. */
  readonly children?: ReactNode;
};

/**
 * The goal editor.
 * @param props The draft, its messages, the templates and the provenance block.
 * @returns The editor's fieldset, text controls and provenance block.
 */
export function GoalEditor({
  prefix,
  draft,
  errors,
  templates,
  busy,
  onChange,
  children,
}: GoalEditorProps): JSX.Element {
  /**
   * Reads the message of one control.
   * @param field Control the message belongs to.
   * @returns The message, or `undefined` when the control is valid.
   */
  const errorOf = (field: GoalField): string | undefined =>
    errors.find((entry) => entry.field === field)?.message;

  /**
   * Builds the identifier of one control.
   * @param field Control whose element is addressed.
   * @returns The element identifier, which the error summary links to.
   */
  const idOf = (field: GoalField): string => `${prefix}-${field}`;

  const invalid = (field: GoalField): boolean => errorOf(field) !== undefined;
  const typeHintId = `${prefix}-type-hint`;
  const templateHintId = `${prefix}-template-hint`;
  const offered = templates.filter((template) => template.type === draft.type);
  const chosen = offered.find((template) => template.slug === draft.templateSlug) ?? null;

  return (
    <>
      {/* A plain group rather than a `form`: saving is the page's own control, so there is no
          implicit submission to intercept and Enter in a text field cannot save a half-filled goal. */}
      <div className={styles.stack}>
        <fieldset aria-describedby={typeHintId} className={styles.fieldset}>
          <legend className={styles.legend}>What kind of goal is this?</legend>
          <p className={styles.hint} id={typeHintId}>
            A role goal can use a job advert. A project or new-stack goal is built from a reviewed
            template and needs no advert. The kind decides how the preparation is aimed, not how
            hard it is.
          </p>
          {GOAL_TYPE_CHOICES.map((type: GoalType, index) => {
            const id = index === 0 ? idOf("type") : `${idOf("type")}-${type}`;
            return (
              <div className={styles.choiceRow} key={type}>
                <input
                  aria-describedby={typeHintId}
                  aria-invalid={invalid("type")}
                  checked={draft.type === type}
                  className={styles.choice}
                  id={id}
                  name={`${prefix}-goal-type`}
                  onChange={() => {
                    // A template of the previous type would be provenance the new type forbids, so
                    // the choice is dropped with the type rather than carried across.
                    onChange({ ...draft, type, templateSlug: null });
                  }}
                  type="radio"
                  value={type}
                />
                <label className={styles.choiceLabel} htmlFor={id}>
                  {GOAL_TYPE_LABELS[type]}
                </label>
              </div>
            );
          })}
          {errorOf("type") === undefined ? null : (
            <p className={styles.error}>{errorOf("type")}</p>
          )}
        </fieldset>

        <div className={styles.field}>
          <label className={styles.label} htmlFor={idOf("title")}>
            {GOAL_FIELD_LABELS.title}
          </label>
          <input
            aria-invalid={invalid("title")}
            className={styles.input}
            disabled={busy}
            id={idOf("title")}
            maxLength={GOAL_TITLE_MAX}
            onChange={(event) => {
              onChange({ ...draft, title: event.target.value });
            }}
            type="text"
            value={draft.title}
          />
          {errorOf("title") === undefined ? null : (
            <p className={styles.error}>{errorOf("title")}</p>
          )}
        </div>

        <div className={styles.field}>
          <label className={styles.label} htmlFor={idOf("outcome")}>
            {GOAL_FIELD_LABELS.outcome}
          </label>
          <textarea
            aria-invalid={invalid("outcome")}
            className={styles.textarea}
            disabled={busy}
            id={idOf("outcome")}
            maxLength={GOAL_OUTCOME_MAX}
            onChange={(event) => {
              onChange({ ...draft, outcome: event.target.value });
            }}
            rows={4}
            value={draft.outcome}
          />
          {errorOf("outcome") === undefined ? null : (
            <p className={styles.error}>{errorOf("outcome")}</p>
          )}
        </div>

        {draft.type === "project" || draft.type === "new_stack" ? (
          <div className={styles.field}>
            <label className={styles.label} htmlFor={idOf("template")}>
              {GOAL_FIELD_LABELS.template}
            </label>
            <p className={styles.hint} id={templateHintId}>
              {offered.length === 0
                ? "No reviewed template is readable for this kind of goal, so it cannot be saved " +
                  "yet. Nothing is invented to stand in for one."
                : "A reviewed template supplies this goal's targets. Its targets are inferred " +
                  "preparation advice, not something an employer asked for."}
            </p>
            <select
              aria-describedby={templateHintId}
              aria-invalid={invalid("template")}
              className={styles.select}
              disabled={busy || offered.length === 0}
              id={idOf("template")}
              onChange={(event) => {
                const slug = event.target.value;
                onChange({ ...draft, templateSlug: slug === "" ? null : slug });
              }}
              value={draft.templateSlug ?? ""}
            >
              <option value="">Choose a reviewed template</option>
              {offered.map((template) => (
                <option key={template.slug} value={template.slug}>
                  {template.title}
                </option>
              ))}
            </select>
            {errorOf("template") === undefined ? null : (
              <p className={styles.error}>{errorOf("template")}</p>
            )}
            {chosen === null ? null : (
              <>
                <p className={styles.hint}>
                  {chosen.summary} Document version {chosen.document_version}.
                </p>
                <h3 className={styles.subheading}>What this template asks for</h3>
                <ul className={styles.list}>
                  {templateTargets(chosen).map((target) => (
                    <li className={styles.row} key={target.skillId}>
                      <p className={styles.rowTitle}>{target.skillId}</p>
                      <p className={styles.rowFact}>
                        {target.priority}, at the depth {target.depth}.
                      </p>
                      <p className={styles.rowFact}>{target.rationale}</p>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </div>
        ) : null}

        {children}
      </div>
    </>
  );
}
