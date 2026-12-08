/**
 * The goal and gap page: what the learner is aiming at, where each target came from, and how far
 * accepted work covers it.
 *
 * **Everything shown is read from the server.** The page reads the journey's current goal version, the
 * reviewed goal templates and — once a goal version is known — the derived gap. It renders those
 * documents: the goal's own targets with their basis, the gap's four states with the reason the server
 * recorded, and the evidence each row cites. It derives no coverage, no count, no percentage and no
 * target, and a value the documents do not carry is not shown.
 *
 * **A template target is never an employer requirement.** The basis says which a target is: only
 * `job_requirement` is the employer's own ask; every template or learner-added target is labelled
 * inferred or the learner's own addition. When an advert is saved but its analysis has not completed,
 * the page states in words that the requirement basis is absent and shows the reviewed role template's
 * targets as inferred preparation advice — it never promotes one to a requirement and never invents a
 * target to fill the gap.
 *
 * **`not_covered` is an answer.** A goal the reviewed catalogue cannot cover is rendered as its own
 * state with what the learner can do instead, and nothing is saved on the page's own initiative. It is
 * not an error banner and not a retry loop, because no retry of the same read can change the catalogue.
 *
 * **`self_reported` is a claim, not coverage.** A self-reported row is labelled as a claim and reported
 * apart from an evidenced one; the page never calls it demonstrated, mastered or covered.
 *
 * **A stale refusal keeps every edit.** A save carries the version the page read. A `STALE_VERSION`
 * answer shows both versions, keeps the answers on screen and offers one explicit action: state the
 * same edits against the version the server now holds. Nothing is replayed or merged behind the
 * learner's back.
 *
 * **The targets themselves are editable.** `GapEditor` adds a reviewed skill or drops one target as
 * one versioned revision, and it says per basis what a removal means: an employer target's requirement
 * stays stored and becomes uncovered, while a template or learner-added target leaves none uncovered.
 * No target edit adds, changes or deletes evidence, and the revision's own sentence says so.
 *
 * **The review comes first.** A stored goal reads in one order at both widths: the goal statement, the
 * targets it asks for, the gap those targets produce, and only then the two blocks that edit them. Each
 * editing block keeps its controls behind one labelled disclosure — the intake folded, the add search
 * expanded — so a learner meets what they came to review before any form. The page offers no primary
 * control that writes: "Save this goal" is the editor's own primary action, and a target revision is a
 * secondary control.
 *
 * The page takes the journey identifier as a prop and uses no router hook, so the route table decides
 * where it is mounted (W5.09b).
 */
import { useEffect, useId, useRef, useState } from "react";
import type { JSX } from "react";
import { setGoal } from "../../api/goal";
import type { Goal, GoalRead, GoalSetOptions, GoalTarget } from "../../api/goal";
import type { GoalGap, GoalGapItem } from "../../api/goalGap";
import { EmptyState } from "../../components/EmptyState";
import { LoadingState } from "../../components/LoadingState";
import { useSession } from "../auth/sessionContext";
import { GapEditor } from "./GapEditor";
import { GoalEditor } from "./GoalEditor";
import {
  BASIS_LABELS,
  GOAL_FIELD_LABELS,
  GOAL_TYPE_LABELS,
  STATE_LABELS,
  draftFromGoal,
  evidenceAnchorId,
  groupGap,
  hasRequirementTargets,
  requirementFor,
  targetBasisGroups,
  validateDraft,
} from "./goalView";
import type { GoalDraft, GoalField } from "./goalView";
import type { PendingEdit } from "./gapEdit";
import { failureFacts, isStale } from "./goalFailure";
import type { ReadFailure } from "./goalFailure";
import { RoleIntake } from "./RoleIntake";
import type { AdvertProgressTiming } from "./useAdvertProgress";
import { useGoalGap, useGoalRead, useGoalTemplates } from "./useGoalState";
import styles from "./GoalPage.module.css";

/** Props of the goal and gap page. */
export type GoalPageProps = {
  /** Journey identifier the caller read from the account's own journey list, never from a form. */
  readonly journeyId: string;
  /**
   * Wait and attempt schedule injected into the durable advert analysis, so a test drives the poll
   * without a timer. A browser leaves it unset and the hook schedules its own bounded waits.
   */
  readonly progressTiming?: AdvertProgressTiming;
};

/** What one save attempt is currently doing. */
type SaveStage =
  | { readonly kind: "idle" }
  | { readonly kind: "saving" }
  | { readonly kind: "saved"; readonly version: number }
  | { readonly kind: "refused"; readonly failure: ReadFailure }
  | {
      readonly kind: "stale";
      /** Version the refused save asserted, or null when the refusal published none. */
      readonly expectedVersion: number | null;
      /** Version the server holds, or null when the refusal published none. */
      readonly actualVersion: number | null;
    };

/** One focus request, counted so a second refusal still moves focus after its own render. */
type FocusRequest = {
  /** Which part of the page receives focus. */
  readonly target: "summary";
  /** How many requests have been made, so a repeated refusal is a new request. */
  readonly count: number;
};

/** No focus has been requested yet. */
const NO_FOCUS: FocusRequest = { target: "summary", count: 0 };

/**
 * Writes the sentence a stale refusal announces.
 *
 * The sentence names both versions only when the server published them, and it never claims the
 * learner's edits were saved, so nothing is asserted that the refusal did not establish.
 * @param expectedVersion Version the refused save asserted, or null when none was published.
 * @param actualVersion Version the server holds, or null when none was published.
 * @returns The announcement text.
 */
function staleText(expectedVersion: number | null, actualVersion: number | null): string {
  const versions =
    expectedVersion !== null && actualVersion !== null
      ? `You read version ${String(expectedVersion)} and the server now holds version ${String(
          actualVersion,
        )}.`
      : "The server holds a different version of this goal.";
  return `${versions} Nothing was saved, and every answer you typed is still on screen.`;
}

/** Props of one labelled failure notice. */
type FailureNoticeProps = {
  /** Element identifier prefix of this notice, so two notices never share a heading id. */
  readonly id: string;
  /** Heading naming what failed. */
  readonly title: string;
  /** Facts the failure reported, without the response's own text. */
  readonly failure: ReadFailure;
  /** Whether a retry control is offered beside the sentence. */
  readonly onRetry?: () => void;
};

/**
 * Renders one failed read as a labelled notice with an optional retry.
 *
 * The panel states what the page could not read and what is therefore unknown. It names the typed
 * code so a reader can quote it, and it never renders the response's own message.
 * @param props Heading, failure facts and the retry action.
 * @returns The notice region.
 */
function FailureNotice({ id, title, failure, onRetry }: FailureNoticeProps): JSX.Element {
  return (
    <section aria-labelledby={`${id}-title`} className={styles.panel}>
      <h2 className={styles.panelTitle} id={`${id}-title`}>
        {title}
      </h2>
      <p className={styles.body}>
        This page cannot show that part of your goal, so it shows nothing rather than an incomplete
        version of it.{" "}
        {failure.code === null
          ? "The request did not reach the server."
          : `The server answered ${failure.code}.`}
      </p>
      {onRetry === undefined ? null : (
        <div className={styles.actions}>
          <button className={styles.secondaryButton} onClick={onRetry} type="button">
            Try again
          </button>
        </div>
      )}
    </section>
  );
}

/** Props of one gap row. */
type GapRowProps = {
  /** The row exactly as the gap document reported it. */
  readonly item: GoalGapItem;
  /** The goal's own targets, so the requirement behind the row can be named. */
  readonly goalTargets: readonly GoalTarget[];
  /** Identifier prefix the evidence anchors are minted from. */
  readonly prefix: string;
};

/**
 * Renders one gap row: its skill, its state in words, the requirement behind it and its evidence.
 *
 * A row whose state is not `evidenced` shows no evidence link, because the contract carries no evidence
 * identifier for any other state; a row with no requirement behind it says so instead of leaving the
 * reader to assume one stands behind a template target.
 * @param props The row, the goal's targets and the anchor prefix.
 * @returns The labelled row.
 */
function GapRow({ item, goalTargets, prefix }: GapRowProps): JSX.Element {
  const requirement = requirementFor(item, goalTargets);
  const evidenced = item.state === "evidenced";
  return (
    <li className={styles.row}>
      <p className={styles.rowTitle}>{item.skill_id}</p>
      <p className={styles.rowFact}>
        <span className={styles.badge}>{STATE_LABELS[item.state]}</span>
        {item.reason}
      </p>
      <p className={styles.rowFact}>
        {requirement === null
          ? "No saved employer requirement stands behind this skill; it is a target of the goal, not a quoted ask."
          : `From requirement ${String(requirement.source_ref)} at version ${String(
              requirement.source_version,
            )}.`}
      </p>
      {evidenced && item.evidence_ids.length > 0 ? (
        <ul className={styles.evidenceList}>
          {item.evidence_ids.map((evidenceId) => (
            <li key={evidenceId}>
              <a className={styles.evidenceLink} href={`#${evidenceAnchorId(prefix, evidenceId)}`}>
                {evidenceId}
              </a>
            </li>
          ))}
        </ul>
      ) : null}
      {evidenced && item.evidence_ids.length === 0 ? (
        <p className={styles.hint}>
          The gap reports this as evidenced but names no record, so this page shows no link rather than
          one it cannot resolve.
        </p>
      ) : null}
    </li>
  );
}

/** Props of the gap report. */
type GapReportProps = {
  /** The derived gap, exactly as the route published it. */
  readonly gap: GoalGap;
  /** The goal's own targets, so a requirement behind a row can be named. */
  readonly goalTargets: readonly GoalTarget[];
  /** Identifier prefix the evidence anchors are minted from. */
  readonly prefix: string;
  /** Identifier of the section heading, which names the region. */
  readonly titleId: string;
};

/**
 * Renders the gap grouped by basis and then by state, with one register for the evidence it cites.
 *
 * The four states stay apart, so a self-reported row never stands in for an evidenced one, and the
 * register is derived from the rows on screen rather than remembered from an earlier render.
 * @param props The gap, the goal's targets, the anchor prefix and the heading identifier.
 * @returns The gap's regions.
 */
function GapReport({ gap, goalTargets, prefix, titleId }: GapReportProps): JSX.Element {
  const groups = groupGap(gap);
  const cited = gap.items.flatMap((item) => (item.state === "evidenced" ? item.evidence_ids : []));
  const uniqueCited = [...new Set(cited)];

  return (
    <section aria-labelledby={titleId} className={styles.panel}>
      <h2 className={styles.panelTitle} id={titleId}>
        The gap for this goal
      </h2>
      <p className={styles.body}>
        The goal's targets and their prerequisites, less the accepted work that covers each one at the
        depth it asks for. Every skill is in exactly one state, the four are never merged, and a
        self-reported claim is reported on its own because it is not evidence.
      </p>
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Goal version</dt>
          <dd className={styles.factValue}>{gap.goal_version}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Skill profile version</dt>
          <dd className={styles.factValue}>{gap.profile_version}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Reviewed graph version</dt>
          <dd className={styles.factValue}>{gap.graph_version}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Evidence policy version</dt>
          <dd className={styles.factValue}>{gap.policy_version}</dd>
        </div>
      </dl>

      {groups.length === 0 ? (
        <EmptyState title="This gap reports no skill">
          The gap read answered with an empty report. Nothing is added here: the page lists the skills
          the server reported and never one it expected.
        </EmptyState>
      ) : (
        <div className={styles.groups}>
          {groups.map((group) => (
            <div className={styles.group} key={group.basis}>
              <h3 className={styles.groupTitle}>{group.label}</h3>
              <p className={styles.hint}>{group.note}</p>
              {group.states.map((stateGroup) => (
                <div className={styles.stateGroup} key={stateGroup.state}>
                  <h4 className={styles.stateTitle}>
                    {STATE_LABELS[stateGroup.state]}: {stateGroup.items.length}{" "}
                    {stateGroup.items.length === 1 ? "skill" : "skills"}
                  </h4>
                  <p className={styles.hint}>{stateGroup.note}</p>
                  <ul className={styles.list}>
                    {stateGroup.items.map((item) => (
                      <GapRow
                        goalTargets={goalTargets}
                        item={item}
                        key={item.skill_id}
                        prefix={prefix}
                      />
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          ))}
        </div>
      )}

      <div className={styles.stateGroup}>
        <h3 className={styles.groupTitle}>Evidence cited on this page</h3>
        {uniqueCited.length === 0 ? (
          <p className={styles.hint}>
            No row of this gap cites an evidence record, so there is nothing to link here.
          </p>
        ) : (
          <ul className={styles.list}>
            {uniqueCited.map((evidenceId) => (
              <li className={styles.row} id={evidenceAnchorId(prefix, evidenceId)} key={evidenceId}>
                <p className={styles.rowTitle}>{evidenceId}</p>
                <p className={styles.rowFact}>
                  Cited by:{" "}
                  {gap.items
                    .filter((item) => item.evidence_ids.includes(evidenceId))
                    .map((item) => item.skill_id)
                    .join(", ")}
                </p>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

/** Props of the advert-and-experience disclosure. */
type IntakeDisclosureProps = {
  /** Identifier prefix of the page's controls, so the disclosure's heading identifier is unique. */
  readonly prefix: string;
  /** The journey's own intake forms, rendered unchanged inside the disclosure. */
  readonly children: JSX.Element;
};

/**
 * Renders the advert and experience intake as one labelled, collapsible disclosure.
 *
 * Both forms stay exactly as they were — same routes, same controls, same copy — but they no longer
 * stand between the goal and its gap. The summary is the native disclosure control: Enter and Space
 * toggle it, the folded content is out of the tab order, and opening it moves no focus. The heading
 * inside the summary keeps this region in the document outline and in a screen reader's heading list
 * while it is folded, so the region is named whether it is open or closed.
 *
 * **One duplication is recorded, not removed.** When a role goal carries no employer requirement,
 * `RoleIntake` also lists a reviewed role template's suggested targets under "Inferred targets from a
 * reviewed role template, without a requirement basis". Those are targets of the template, not of the
 * goal, and the goal's own target list stays the authoritative one; the suggestion block stays inside
 * the intake, so a reader can meet the same inferred target twice. Neither place ever calls one an
 * employer requirement.
 * @param props The page's identifier prefix and the intake forms the disclosure holds.
 * @returns The labelled region holding the folded intake.
 */
function IntakeDisclosure({ prefix, children }: IntakeDisclosureProps): JSX.Element {
  return (
    <section aria-labelledby={`${prefix}-advert-title`} className={styles.panel}>
      <details className={styles.disclosure}>
        <summary className={styles.disclosureSummary}>
          <h2 className={styles.panelTitle} id={`${prefix}-advert-title`}>
            Your advert and experience
          </h2>
        </summary>
        <div className={styles.disclosureBody}>
          <p className={styles.body}>
            The advert and your own experience text are saved through this journey's own input
            routes. The analysis of the advert is what gives the goal employer requirements; until it
            completes, the requirement basis is absent and nothing stands in for it.
          </p>
          {children}
        </div>
      </details>
    </section>
  );
}

/** Props of the goal editor panel, which the page renders in one place for both cases. */
type EditorPanelProps = {
  /** Heading of the panel, which says whether the goal is being stated or edited. */
  readonly title: string;
  /** Answers on screen. */
  readonly draft: GoalDraft;
  /** Messages to show, or an empty list before a save attempt. */
  readonly errors: readonly import("./goalView").GoalDraftError[];
  /** Reviewed templates the picker offers. */
  readonly templates: readonly import("../../api/goal").GoalTemplate[];
  /** Whether a save is in flight. */
  readonly busy: boolean;
  /** Applies one change to the answers. */
  readonly onChange: (draft: GoalDraft) => void;
  /** States the goal. */
  readonly onSave: () => void;
  /** Leaves the editor without saving, when there is a stored goal to return to. */
  readonly onCancel?: () => void;
  /** The type-specific provenance block. */
  readonly children: JSX.Element | null;
  /** Identifier prefix of the page's controls. */
  readonly prefix: string;
  /** Panel heading identifier. */
  readonly titleId: string;
};

/**
 * Renders one goal editor panel with its save control.
 * @param props Heading, answers, messages and the save action.
 * @returns The editor's labelled region.
 */
function EditorPanel({
  title,
  draft,
  errors,
  templates,
  busy,
  onChange,
  onSave,
  onCancel,
  children,
  prefix,
  titleId,
}: EditorPanelProps): JSX.Element {
  return (
    <section aria-labelledby={titleId} className={styles.panel}>
      <h2 className={styles.panelTitle} id={titleId}>
        {title}
      </h2>
      <GoalEditor
        busy={busy}
        draft={draft}
        errors={errors}
        onChange={onChange}
        prefix={prefix}
        templates={templates}
      >
        {children}
      </GoalEditor>
      <div className={styles.actions}>
        <button className={styles.button} disabled={busy} onClick={onSave} type="button">
          Save this goal
        </button>
        {onCancel === undefined ? null : (
          <button className={styles.secondaryButton} onClick={onCancel} type="button">
            Stop editing
          </button>
        )}
      </div>
    </section>
  );
}

/**
 * The goal and gap page.
 * @param props The journey whose goal this page reads and states.
 * @returns The page's editor, target list and gap report, or the state that precedes them.
 */
export function GoalPage({ journeyId, progressTiming }: GoalPageProps): JSX.Element {
  const { expireSession, session } = useSession();
  const csrfToken = session?.csrf_token ?? null;
  const prefix = useId();
  const titleId = `${prefix}-page-title`;
  const summaryRef = useRef<HTMLDivElement>(null);

  const goalRead = useGoalRead(journeyId);
  const templates = useGoalTemplates();
  const storedGoal: Goal | null = goalRead.state.kind === "ready" ? goalRead.state.goal : null;
  const goalVersion = storedGoal === null ? null : storedGoal.version;
  const gapRead = useGoalGap(journeyId, goalVersion);

  const [edited, setEdited] = useState<GoalDraft | null>(null);
  const [showErrors, setShowErrors] = useState(false);
  const [save, setSave] = useState<SaveStage>({ kind: "idle" });
  const [announcement, setAnnouncement] = useState("");
  const [editing, setEditing] = useState(false);
  const [focusRequest, setFocusRequest] = useState<FocusRequest>(NO_FOCUS);
  // The version a save asserts: the one the page read, unless the learner has explicitly chosen to
  // state the same edits against the version a stale refusal reported.
  const [asserted, setAsserted] = useState<number | null | undefined>(undefined);
  // Employer targets a revision removed. The goal no longer asks for their skills, so the gap cannot
  // list them; they are held here so the page can say the requirement survives and stands uncovered.
  const [removedEmployerTargets, setRemovedEmployerTargets] = useState<readonly GoalTarget[]>([]);
  const expectedVersion = asserted === undefined ? goalVersion : asserted;
  // Answers the learner typed win over the stored document, so a refusal never clears them.
  const draft = edited ?? draftFromGoal(storedGoal);
  const knownTemplates = templates.state.kind === "ready" ? templates.state.templates : [];
  const errors = validateDraft(draft, knownTemplates);
  const visibleErrors = showErrors ? errors : [];
  const busy = save.kind === "saving";

  // Focus moves after the render that inserted its target, so the summary exists when it is focused.
  // Without this, a refused save would leave focus on the save control with no explanation on screen.
  useEffect(() => {
    if (focusRequest.count === 0) {
      return;
    }
    summaryRef.current?.focus();
  }, [focusRequest]);

  /**
   * Applies one change to the answers and clears the previous answer's message.
   * @param next Answers after the change.
   */
  const changeDraft = (next: GoalDraft): void => {
    setEdited(next);
    setSave({ kind: "idle" });
  };

  /**
   * Moves focus to the control one summary entry is about.
   *
   * The fragment link stays on the anchor so it still works without script, and focusing the element
   * as well means a browser that only scrolls to the fragment still hands the caret over.
   * @param field Control the entry is about.
   */
  const focusField = (field: GoalField): void => {
    const element = document.getElementById(`${prefix}-${field}`);
    if (element === null) {
      summaryRef.current?.focus();
      return;
    }
    element.focus();
  };

  /**
   * States the goal as a new immutable version at one expected version.
   *
   * The draft is not cleared on any answer: a success keeps the answers because the next save states a
   * new version of them, and a refusal keeps them because they are what the learner typed.
   * @param version Version the write asserts, or null for a journey's first goal.
   */
  const saveGoal = async (version: number | null): Promise<void> => {
    if (csrfToken === null) {
      expireSession();
      return;
    }
    if (draft.type === null) {
      return;
    }
    const type = draft.type;
    const templateSlug = draft.templateSlug;
    const chosenTemplate = knownTemplates.find((candidate) => candidate.slug === templateSlug);
    setSave({ kind: "saving" });
    setAnnouncement("Saving your goal.");
    try {
      // The body carries the provenance this goal's own type allows: the saved snapshot for a role
      // goal, the pinned template pair for a template goal. Nothing else is sent.
      const options: GoalSetOptions =
        type === "role"
          ? {
              journeyId,
              expectedVersion: version,
              csrfToken,
              goal: {
                type: "role",
                title: draft.title.trim(),
                outcome: draft.outcome.trim(),
                jobSnapshotRef: draft.jobSnapshotRef,
              },
            }
          : {
              journeyId,
              expectedVersion: version,
              csrfToken,
              goal: {
                type,
                title: draft.title.trim(),
                outcome: draft.outcome.trim(),
                templateSlug: chosenTemplate?.slug ?? "",
                templateVersion: chosenTemplate?.document_version ?? 0,
              },
            };
      const read = await setGoal(options);
      setAsserted(undefined);
      if (read.kind === "not_covered") {
        setSave({ kind: "idle" });
        setAnnouncement(
          "The goal was saved, and the reviewed catalogue cannot cover its targets. Nothing was " +
            "invented to stand in for them.",
        );
        setEditing(false);
        goalRead.retry();
        return;
      }
      setSave({ kind: "saved", version: read.goal.version });
      setAnnouncement(`Your goal was saved as version ${String(read.goal.version)}.`);
      setShowErrors(false);
      setEditing(false);
      // The stored document is now the source the page shows, so the typed answers give way to it.
      setEdited(null);
      goalRead.retry();
    } catch (error: unknown) {
      if (isStale(error)) {
        const facts = failureFacts(error);
        setSave({
          kind: "stale",
          expectedVersion: facts.expectedVersion,
          actualVersion: facts.actualVersion,
        });
        setAnnouncement(staleText(facts.expectedVersion, facts.actualVersion));
        return;
      }
      const facts = failureFacts(error);
      setSave({ kind: "refused", failure: facts });
      setAnnouncement("Your goal was not saved. Every answer you typed is still on screen.");
      if (facts.status === 401) {
        expireSession();
      }
    }
  };

  /**
   * Validates the answers and, when they are complete, states the goal.
   *
   * An incomplete draft moves focus to the error summary instead of sending a request the server would
   * refuse, which is the same order the onboarding rail uses.
   */
  const onSubmit = (): void => {
    setShowErrors(true);
    if (validateDraft(draft, knownTemplates).length > 0) {
      setAnnouncement("Your goal needs an answer before it can be saved.");
      setFocusRequest((previous) => ({ target: "summary", count: previous.count + 1 }));
      return;
    }
    void saveGoal(expectedVersion);
  };

  /**
   * Renders the provenance block of the current goal type.
   * @returns The role goal's intake controls, or nothing for a template-built goal.
   */
  const provenance = (): JSX.Element | null =>
    draft.type === "role" ? (
      <RoleIntake
        busy={busy}
        csrfToken={csrfToken}
        inferredTargetsVisible={!hasRequirementTargets(storedGoal)}
        journeyId={journeyId}
        onAdvertSaved={(sourceId: string | null) => {
          setEdited({ ...draft, jobSnapshotRef: sourceId });
        }}
        prefix={prefix}
        progressTiming={progressTiming}
        roleTemplates={knownTemplates.filter((template) => template.type === "role")}
        savedAdvertId={draft.jobSnapshotRef}
      />
    ) : null;

  const showEditor =
    goalRead.state.kind === "no_goal" ||
    (editing && (goalRead.state.kind === "ready" || goalRead.state.kind === "not_covered"));

  return (
    <section aria-labelledby={titleId} className={styles.page}>
      <h1 className={styles.title} id={titleId}>
        Goal and gap
      </h1>
      <p className={styles.lede}>
        State what you are aiming at, then read what it needs and how far your accepted work covers it.
        Nothing here is generated for you: this page reads your goal, its targets and the derived gap.
      </p>
      <p aria-live="polite" className={styles.status} role="status">
        {announcement}
      </p>

      {visibleErrors.length > 0 ? (
        <div className={styles.summary} ref={summaryRef} role="alert" tabIndex={-1}>
          <p className={styles.summaryTitle}>Your goal was not saved: check these answers</p>
          <ul className={styles.summaryList}>
            {visibleErrors.map((entry) => (
              <li key={entry.field}>
                <a
                  className={styles.summaryLink}
                  href={`#${prefix}-${entry.field}`}
                  onClick={(event) => {
                    event.preventDefault();
                    focusField(entry.field);
                  }}
                >
                  {GOAL_FIELD_LABELS[entry.field]}: {entry.message}
                </a>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {save.kind === "refused" ? (
        <div className={styles.alert} role="alert">
          <p className={styles.alertTitle}>Your goal was not saved</p>
          <p>
            {save.failure.code === null
              ? "The request did not reach the server."
              : `The server answered ${save.failure.code}.`}{" "}
            Every answer you typed is still here.
          </p>
        </div>
      ) : null}

      {save.kind === "stale" ? (
        <div className={styles.alert}>
          <p className={styles.alertTitle}>This goal moved on while you were editing it</p>
          <p>{staleText(save.expectedVersion, save.actualVersion)}</p>
          {save.actualVersion === null ? (
            <p>
              The server did not publish the version it holds, so this page cannot offer to state your
              edits against it.
            </p>
          ) : (
            <div className={styles.actions}>
              <button
                className={styles.secondaryButton}
                onClick={() => {
                  setAsserted(save.actualVersion);
                  void saveGoal(save.actualVersion);
                }}
                type="button"
              >
                State these edits against version {save.actualVersion}
              </button>
            </div>
          )}
        </div>
      ) : null}

      {goalRead.state.kind === "loading" ? <LoadingState label="Reading your goal" /> : null}

      {goalRead.state.kind === "refused" ? (
        <section aria-labelledby={`${prefix}-refused-title`} className={styles.panel}>
          <h2 className={styles.panelTitle} id={`${prefix}-refused-title`}>
            Your session ended
          </h2>
          <p className={styles.body}>
            This page cannot read your goal without a session. Sign in again; nothing on this page was
            changed.
          </p>
        </section>
      ) : null}

      {goalRead.state.kind === "failed" ? (
        <FailureNotice
          failure={goalRead.state.failure}
          id={`${prefix}-goal-failure`}
          onRetry={goalRead.retry}
          title="Your goal could not be read"
        />
      ) : null}

      {goalRead.state.kind === "not_covered" && !showEditor ? (
        <section aria-labelledby={`${prefix}-not-covered-title`} className={styles.panel}>
          <h2 className={styles.panelTitle} id={`${prefix}-not-covered-title`}>
            The reviewed catalogue does not cover this goal
          </h2>
          <p className={styles.body}>
            {goalRead.state.reason ??
              "This goal asks for something the reviewed material does not hold, so the server " +
                "answered that it is not covered."}
          </p>
          <p className={styles.body}>
            No target was invented for it and no gap was derived, because a report over knowledge the
            catalogue does not hold would claim coverage nobody reviewed. You can state a goal the
            reviewed material does cover, and the gap is derived again from what the server stores then.
          </p>
          <div className={styles.actions}>
            <button
              className={styles.secondaryButton}
              onClick={() => {
                setEditing(true);
              }}
              type="button"
            >
              Change this goal
            </button>
          </div>
        </section>
      ) : null}

      {showEditor ? (
        <EditorPanel
          busy={busy}
          draft={draft}
          errors={visibleErrors}
          onCancel={
            goalRead.state.kind === "no_goal"
              ? undefined
              : () => {
                  setEditing(false);
                  setEdited(null);
                  setShowErrors(false);
                }
          }
          onChange={changeDraft}
          onSave={onSubmit}
          prefix={prefix}
          templates={knownTemplates}
          title={
            goalRead.state.kind === "no_goal" ? "State your goal" : "Change your goal"
          }
          titleId={`${prefix}-edit-title`}
        >
          {provenance()}
        </EditorPanel>
      ) : null}

      {goalRead.state.kind === "ready" && !showEditor ? (
        <>
          <section aria-labelledby={`${prefix}-goal-title`} className={styles.panel}>
            <h2 className={styles.panelTitle} id={`${prefix}-goal-title`}>
              Your goal
            </h2>
            <p className={styles.body}>
              <span className={styles.badge}>{GOAL_TYPE_LABELS[goalRead.state.goal.type]}</span>
              Version {goalRead.state.goal.version}. Saving states a new version; earlier versions stay
              readable, so a plan or a gap derived from this one keeps reading it.
            </p>
            <dl className={styles.facts}>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Title</dt>
                <dd className={styles.factValue}>{goalRead.state.goal.title}</dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>What reaching it looks like</dt>
                <dd className={styles.factValue}>{goalRead.state.goal.outcome}</dd>
              </div>
            </dl>
            <div className={styles.actions}>
              <button
                className={styles.secondaryButton}
                onClick={() => {
                  setEditing(true);
                }}
                type="button"
              >
                Edit this goal
              </button>
            </div>
          </section>

          <section aria-labelledby={`${prefix}-targets-title`} className={styles.panel}>
            <h2 className={styles.panelTitle} id={`${prefix}-targets-title`}>
              What this goal asks for
            </h2>
            {goalRead.state.goal.targets.length === 0 ? (
              <>
                <p className={styles.body}>
                  This goal version carries no target. A role goal whose advert has not been analysed
                  yet has no employer requirement to derive one from, and nothing is invented to fill
                  the gap.
                </p>
                <p className={styles.hint}>
                  Save an advert beside this goal and analyse it; the next saved goal derives its
                  targets from the requirements that analysis commits.
                </p>
              </>
            ) : (
              targetBasisGroups(goalRead.state.goal.targets).map((group) => (
                <div className={styles.stateGroup} key={group.basis}>
                  <h3 className={styles.groupTitle}>{BASIS_LABELS[group.basis]}</h3>
                  <ul className={styles.list}>
                    {group.targets.map((target) => (
                      <li className={styles.row} key={target.skill_id}>
                        <p className={styles.rowTitle}>{target.skill_id}</p>
                        <p className={styles.rowFact}>
                          {target.priority}, at the depth {target.depth}.
                        </p>
                        {/*
                          Only an employer requirement names the record behind it: a template or
                          learner-added target is not a quoted ask, so the weakest honest sentence is
                          the one the gap row already uses rather than an implied requirement.
                        */}
                        {target.basis === "job_requirement" && target.source_ref !== null ? (
                          <p className={styles.rowFact}>
                            From requirement {target.source_ref} at version{" "}
                            {String(target.source_version)}.
                          </p>
                        ) : null}
                        {target.learner_action === null ? null : (
                          <p className={styles.rowFact}>{target.learner_action}</p>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              ))
            )}
          </section>

          {/*
            The review precedes every editing block: the gap is what the learner came to read, so the
            goal, its targets and the gap come first and the two blocks that change them follow. The
            target revision keeps its removal list in the open and folds only its search behind one
            labelled disclosure; the intake folds both forms behind another.
          */}
          {gapRead.state.kind === "loading" || gapRead.state.kind === "idle" ? (
            <LoadingState label="Reading the gap for this goal" />
          ) : null}

          {gapRead.state.kind === "refused" ? (
            <section aria-labelledby={`${prefix}-gap-refused-title`} className={styles.panel}>
              <h2 className={styles.panelTitle} id={`${prefix}-gap-refused-title`}>
                The gap could not be read
              </h2>
              <p className={styles.body}>
                Your session ended, so this page cannot report the gap. Your goal is unchanged and
                nothing was derived twice.
              </p>
            </section>
          ) : null}

          {gapRead.state.kind === "no_goal" ? (
            <section aria-labelledby={`${prefix}-gap-empty-title`} className={styles.panel}>
              <h2 className={styles.panelTitle} id={`${prefix}-gap-empty-title`}>
                This journey reports no gap
              </h2>
              <p className={styles.body}>
                The gap route answered that this journey holds nothing to report on, so no gap is shown
                and nothing is filled in its place.
              </p>
            </section>
          ) : null}

          {gapRead.state.kind === "failed" ? (
            <FailureNotice
              failure={gapRead.state.failure}
              id={`${prefix}-gap-failure`}
              onRetry={gapRead.read}
              title="The gap could not be read"
            />
          ) : null}

          {gapRead.state.kind === "ready" ? (
            <GapReport
              gap={gapRead.state.gap}
              goalTargets={goalRead.state.goal.targets}
              prefix={prefix}
              titleId={`${prefix}-gap-title`}
            />
          ) : null}

          {/*
            A requirement this goal no longer asks for is not in the gap: the gap is derived from the
            goal's own targets, so it lists only the skills the goal still asks for. Leaving that
            unsaid would read as the requirement having been deleted with the target, which is the one
            thing a target revision never does.
          */}
          {removedEmployerTargets.length === 0 ? null : (
            <section aria-labelledby={`${prefix}-uncovered-title`} className={styles.panel}>
              <h2 className={styles.panelTitle} id={`${prefix}-uncovered-title`}>
                Requirements this goal no longer asks for
              </h2>
              <p className={styles.body}>
                Removing a target writes a new goal version without it and keeps the requirement the
                target pointed at. The requirement is still stored, it is still the employer&apos;s ask,
                and this goal now asks for no skill against it, so it stands uncovered by the goal
                rather than by any evidence of yours. No evidence was deleted, and every earlier goal
                version still names the target it carried.
              </p>
              <ul className={styles.list}>
                {removedEmployerTargets.map((target) => (
                  <li className={styles.row} key={target.skill_id}>
                    <p className={styles.rowTitle}>{target.skill_id}</p>
                    <p className={styles.rowFact}>
                      <span className={styles.badge}>Uncovered by this goal</span>
                      {target.source_ref === null
                        ? "The employer requirement behind it is still stored."
                        : `Requirement ${target.source_ref} at version ${String(
                            target.source_version ?? "unknown",
                          )} is still stored.`}
                    </p>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {/* The gap editor follows the gap it changes, so a learner reads what a target costs before
              they alter it; the removal list stays in the open and only the search is folded. */}
          <GapEditor
            csrfToken={csrfToken}
            goal={goalRead.state.goal}
            journeyId={journeyId}
            onAnnounce={setAnnouncement}
            onCommitted={(read: GoalRead, edit: PendingEdit) => {
              // A removal of an employer target is remembered so the page can state, after the
              // revision, which requirement the goal no longer asks for. Adding a target, or removing
              // one that carried no employer requirement, leaves the list as it was.
              if (edit.kind === "remove" && edit.target.basis === "job_requirement") {
                setRemovedEmployerTargets((previous) =>
                  previous.some((target) => target.skill_id === edit.target.skill_id)
                    ? previous
                    : [...previous, edit.target],
                );
              }
              // The gap is keyed on the goal version, so rendering the committed version re-derives
              // the report for it; a `not_covered` answer is rendered as its own state by the read.
              goalRead.accept(read);
            }}
            onStale={() => {
              // The gap is keyed on the goal version, so reading the goal again re-derives it for
              // whichever version the server now holds; one read covers both documents. It is the
              // quiet read, because unmounting the editor would discard the change the learner chose.
              goalRead.reload();
            }}
            prefix={`${prefix}-gap-editor`}
          />

          {goalRead.state.goal.type === "role" ? (
            <IntakeDisclosure prefix={prefix}>
              <RoleIntake
                busy={busy}
                csrfToken={csrfToken}
                inferredTargetsVisible={!hasRequirementTargets(goalRead.state.goal)}
                journeyId={journeyId}
                onAdvertSaved={(sourceId: string | null) => {
                  setEdited({ ...draft, jobSnapshotRef: sourceId });
                }}
                prefix={`${prefix}-advert`}
                progressTiming={progressTiming}
                roleTemplates={knownTemplates.filter((template) => template.type === "role")}
                savedAdvertId={draft.jobSnapshotRef}
              />
            </IntakeDisclosure>
          ) : null}
        </>
      ) : null}

      {templates.state.kind === "failed" ? (
        <FailureNotice
          failure={templates.state.failure}
          id={`${prefix}-templates-failure`}
          onRetry={templates.retry}
          title="The reviewed goal templates could not be read"
        />
      ) : null}

      {save.kind === "saved" ? (
        <p className={styles.status}>
          Saved as version {save.version}. The targets and the gap above are read from the server after
          that save.
        </p>
      ) : null}
    </section>
  );
}
