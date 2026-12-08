---
title: Roleward — MVP Product Requirements Document
aliases:
  - Job Readiness PRD
status: Draft for product review
version: "0.3"
date: 2026-12-03
product_stage: Private beta
primary_audience: Experienced software engineers changing roles or preparing for interviews
platform: Responsive web application
owners: Product and engineering
---

# Roleward — MVP PRD

> [!note] Roleward v0.3 implementation baseline
> [[roleward-technical-design|Technical Design]] fixes the demo stack (Python engine, FastAPI, React/TypeScript/Vite, SQLite and OpenAI-compatible Chat Completions). All existing scope, story/test IDs, evidence policies and release gates remain in force. The CLI is a developer harness, not a required learner interface. Production infrastructure, search vendor and exact model/endpoint remain open.

> [!abstract] Product promise
> Turn a target job and a candidate's real experience into a **credible, time-bounded preparation journey**, then guide, assess and document progress toward the role. The product prepares users for interviews; it does not predict hiring outcomes.

**Status:** Draft 0.3 · **Date:** 3 December 2026 · **Release target:** Private beta · **Planning horizon:** Six delivery phases; see [[job-readiness-platform-delivery-backlog|Estimated Delivery Backlog v0.2.1]] for effort and capacity.

> [!note] v0.2 alignment
> The P0 learning experience is a source-grounded Learning Notebook. [[job-readiness-platform-learning-knowledge-research-spec|LKRES]] defines research, source packs, retrieval and citations; [[job-readiness-platform-intelligence-design|IDD]] and [[job-readiness-platform-intelligence-engine-spec|Engine Spec]] define shared intelligence and implementation contracts. Confirmed demo stack: Python/FastAPI, React + TypeScript + Vite, SQLite and an OpenAI-compatible Chat Completions API. See [[roleward-technical-design|Technical Design]].

## 1. Executive summary

**Problem.** Candidates can obtain generic AI study plans easily, but those plans frequently ignore transferable experience, lack verifiable progress, and do not adapt to a real interview deadline. They must manually keep track of what they have practised and whether they can actually perform required skills.

**Solution.** A web-based, job-specific learning journey that: (1) ingests a posting and résumé, (2) exposes and corrects an evidence-linked gap analysis, (3) builds a scheduled curriculum from the existing Codex-skill structure, (4) runs persistent source-grounded notebook lessons and written assessments, and (5) produces a transparent readiness report with weak areas and next steps.

**North-star behaviour:** A learner returns and completes at least one **evidence-bearing preparation activity** in a week, rather than merely opening the app or checking off a lesson.

**Main product hypothesis:** A plan grounded in both the job and the candidate, coupled with feedback and visible proof of improvement, produces higher sustained study engagement than a one-time generated roadmap.

### 1.1 Goals

1. Produce a credible plan within the user's time constraints and clearly flag infeasible targets.
2. Give candidates control over incorrect résumé/skill inferences before planning begins.
3. Allow a learner to complete at least one meaningful learning-and-assessment cycle without leaving the application.
4. Preserve structured progress and evidence across sessions and plan revisions.
5. Provide an honest readiness summary that distinguishes demonstrated ability from unknown areas.
6. Export the full journey as Obsidian-compatible Markdown with progress and Mermaid diagrams.

### 1.2 Non-goals for the MVP

- Automated job applications, employer matching, hiring probability or placement guarantees.
- LinkedIn scraping or unrestricted LinkedIn employment-history API import.
- Secure arbitrary user-code execution, continuous GitHub analysis, coding IDE, video or voice interviews.
- Certification issuing, badges/leaderboards, institutional LMS features, team management.
- General course marketplace or dynamically generated lessons for every profession.
- A defensible universal numeric readiness score or autonomous decisions about employability.

### 1.3 Scope decisions

| Decision | MVP choice | Reason |
|---|---|---|
| Audience | Individual experienced software engineers | Most measurable and familiar domain |
| Modes | Career Transition and Interview Sprint | Shared journey model, different allocation strategy |
| Target | One active journey per account (archive and restart allowed) | Keeps scope manageable |
| Inputs | Job URL **or** pasted description; résumé PDF **or** pasted experience | Reliable fallback paths |
| LinkedIn | Optional user-pasted information or exported file | Direct full-profile access restricted |
| Evaluation | Text answers, rubrics, self-submitted artefact links | No untrusted code execution |
| Progress | Distinguish activity completion and skill evidence | Avoid false mastery |
| AI providers | One initial LLM provider behind adapter interface | Manage vendor lock-in without building every integration |
| Learning notebook | Selected sources, bounded research, citations, private uploads | Ground technical teaching in inspectable material |
| Payments | Excluded from private beta; usage limits configured server-side | Validate value before pricing |

## 2. Target users and jobs-to-be-done

### 2.1 Primary persona — experienced engineer in transition

An engineer with substantial experience in one stack (e.g., Unity/C#) targeting another (e.g., senior .NET backend). They need an assessment of transferable skills, realistic gap-filling, hands-on exercises and evidence they can explain to interviewers.

> **JTBD:** “When I find a role I want, help me decide what to practise with the time I have, without making me relearn things I already know.”

### 2.2 Secondary persona — interview in the near future

An engineer who has applied or has an interview booked. They value short diagnostics, mock technical answers, prioritised revision and rehearsal of past project stories over foundational coursework.

> **JTBD:** “Given my interview date and background, show me the highest-value preparation I can realistically complete.”

### 2.3 Eligibility and assumptions

- English-language UI and English-language target jobs in the beta.
- Desktop and mobile responsive; longer written/code exercises may be more usable on desktop.
- Users 18+ for beta; accessibility requirements apply to both modes.
- The beta will use invited participants and explicit product feedback consent.
- At least one valid job description and a minimal experience profile are required to generate a personalised plan.

## 3. Experience architecture and workflows

### 3.1 Primary journey

**M5 goal-first entry (owner-directed 2026-12-06).** Onboarding starts from a **goal** — a role, a
project or a new stack — plus a **skill profile**, not from an employer advert. A role goal may use a
job advert; project and new-stack goals do not. The gap and the learning path derive from the
reviewed skill graph. See [ADR-014](decisions/ADR-014-goal-first-profile-gap-and-path.md),
[ADR-015](decisions/ADR-015-onboarding-rail-and-skill-profile.md) and US-24–US-28.

```mermaid
flowchart TD
  A[Create account] --> B[Set goal and skill profile]
  B --> C{Goal type}
  C -->|Role| D[Optional job advert and CV]
  C -->|Project or new stack| E[Reviewed goal template]
  D --> F[Derive the goal gap from the skill graph]
  E --> F
  F --> G[Review, add or remove target skills]
  G --> H[Show the learning path]
  H --> I[Set availability and build the plan]
  I --> J[User approves plan]
  J --> N[Prepare lesson source pack]
  N --> K[Source-grounded notebook lesson and practice]
  K --> L[Rubric-based assessment]
  L --> M[Record activity and skill evidence]
  M --> O[Progress check and readiness report]
  O --> P{Next step}
  P -->|Continue| K
  P -->|Goal, profile or time changed| H
```

### 3.2 Flow A — onboarding and plan generation

**The onboarding rail (M5).** Onboarding is a five-step rail with no explicit save; each step
validates before Continue and never discards earlier answers. The skill profile is committed at the
end of step 3 and the journey at the end of step 5. See US-25 and
[ADR-015](decisions/ADR-015-onboarding-rail-and-skill-profile.md).

1. User creates an account and signs in (step 1).
2. User sets a **goal** (step 2): a role, a project or a new stack, with a short title and a target
   outcome. A role goal may add a job URL/description and a résumé PDF or experience text; project
   and new-stack goals use a reviewed goal template and need no advert.
3. User records **skills, levels and experience** (step 3): canonical skills from the reviewed
   catalogue, a self-reported level for each, and optional source-backed experience. The profile is
   saved owner-scoped; levels are labelled self-reported and never read as evidence.
4. User sets **availability** (step 4): Career Transition or Interview Sprint, duration (weeks or
   interview date), hours/week or explicit weekly minutes, and focus preferences.
5. User reviews the goal, target-skill count, assumptions and time budget and creates the journey
   (step 5). Nothing is generated or activated by the rail.
6. System derives the **goal gap** from the reviewed skill graph: target skills plus their
   prerequisites, minus accepted evidence. A job advert, when present, adds exact employer
   requirements; template targets stay labelled inferred (US-26).
7. User reviews the gap and may add a canonical skill or remove any target. A removed employer
   requirement is still shown as uncovered, never deleted.
8. System shows the **learning path**: a deterministic prerequisite order with learn, practise,
   assess and validate steps (US-27). The learner may then generate and approve a time-bounded plan
   from that path (US-08/US-09).

**Alternative paths:** Unsupported/scanned PDF: ask for pasted text. No verified job text: request
paste. A goal outside the reviewed catalogue: show an explicit `not_covered` state and request
review, never invent a skill. Unrealistic time budget: clearly mark uncovered objectives and offer
a narrowed preparation. Research unavailable: label resources as unverified rather than inventing
citations. Generation fails: retry with bounded attempts; inputs remain saved.

### 3.3 Flow B — learning session and evaluation

1. Dashboard displays one recommended next task, its duration, and why it matters.
2. User opens a lesson in the notebook; the engine prepares or reuses a versioned source pack, researches missing coverage within budget, and shows sources, exclusions and limitations. The tutor receives scoped journey context, relevant evidence, activity objective and retrieved passages. The learner can add permitted PDF/text/URL sources and inspect citations.
3. Tutor explains, asks questions and presents an exercise; user may request a hint or sample answer.
4. User submits a written explanation, pasted code or external repository URL. No server-side execution of submitted code.
5. Evaluation compares submission against visible rubric and records **feedback**, **assessment state** and **evidence links**.
6. User reviews feedback, challenges an incorrect judgement, and retries.
7. Dashboard updates activity progress; skill status changes only according to explicit evidence rules.

**Alternative paths:** Tutor unavailable: preserve draft; show safe retry. Unclear answer: “insufficient evidence” with targeted follow-up. User disputes evaluation: retain both original and revised evaluations. Request to skip activity: record as skipped, not demonstrated.

### 3.4 Flow C — weekly review, replanning and readiness

1. System summarises completed and missed work, remaining study-hour capacity and skill evidence.
2. Learner adjusts hours/week, target date or priorities.
3. Planner proposes changes with reasons (not silent plan mutation) and displays before/after impact.
4. User accepts a new plan version; previous plan, submissions and evidence remain intact.
5. User opens readiness report containing role requirement coverage, demonstrated examples, unknowns, risks and targeted interview prompts.
6. User exports Obsidian Markdown or deletes the journey/account.

### 3.5 Information architecture

- **Landing:** public value proposition, how it works, the evidence-not-mastery rule, privacy position and sign-in/register calls to action (US-29).
- **Onboarding rail:** goal, skill profile, availability and review, in five resumable steps (US-25).
- **My Journey / Dashboard:** goal and mode, next path step, remaining time, activity progress, evidenced-skill counts.
- **Goal & Skills:** the goal, its target skills with basis (job requirement, template or added by you), self-reported levels, the derived gap, and add/remove actions.
- **Learning Path:** ordered steps with learn/practise/assess/validate kinds, prerequisites, step state, next step and change previews.
- **Requirements & Skills:** source-linked job requirements, candidate evidence, confidence, disputes and diagnostics (role goals with an advert).
- **Roadmap:** weeks, effort budget, dependencies, lessons and plan version history.
- **Learning Notebook / Study Workspace:** Sources, Tutor, Progress; source selection and coverage, inline citations, persistent dialogue, exercise, submission, rubric, feedback and notes. Studio artefacts are P1.
- **Readiness Report:** grouped requirement statuses, evidence, unresolved gaps and interview prep.
- **Settings & Data:** profile, privacy, exports, deletion, LLM processing disclosure.

## 4. Functional requirements and user stories

**Priority definitions:** **P0 / Must** = cannot launch a credible private beta without it. **P1 / Should** = build if P0 is secure and stable; otherwise next release. **P2 / Later** = explicitly deferred.

### Epic A — account and journey setup

**M5 note:** first-run onboarding is the five-step rail in US-25; US-01 and US-04 describe the same
account and constraints the rail collects, and the existing journey form remains the later edit
surface.

**US-01 · P0 · Register and resume a journey.** As a learner, I want an account and saved journey so my work persists.
- **AC:** Given a new account, when I sign in, I can create one active journey and return to its last saved state.
- **AC:** A different signed-in user cannot fetch the journey, files or submissions by guessing identifiers.
- **AC:** A clear loading/error state appears for authentication or network failure.

**US-02 · P0 · Supply a target job.** As a learner, I want to paste a job description or URL so the system can assess a real role.
- **AC:** Pasted text works without a URL; supplied URL remains linked to a saved content snapshot and retrieval date.
- **AC:** If URL fetching fails, the form offers manual paste while preserving other fields.
- **AC:** The extraction identifies must-have and nice-to-have claims or labels uncertain priority.

**US-03 · P0 · Supply experience safely.** As a learner, I want to upload a PDF résumé or paste experience so the system uses my background.
- **AC:** Up to 10 MB PDF accepted after MIME/size validation and malware-scanning gate; extracted text preview is editable.
- **AC:** Unreadable or scanned PDFs receive a graceful paste-text fallback.
- **AC:** Files are private to the user; upload/delete actions are auditable.

**US-04 · P0 · Choose preparation constraints.** As a learner, I want to set duration, hours/week and mode.
- **AC:** Positive weekly hours and target date/duration are validated; dates in the past cannot be selected.
- **AC:** Every plan shows available total hours and scheduled hours per week.
- **AC:** If the constraints cannot cover all required work, the system marks what is deferred and asks for approval.

### Epic B — skill assessment

**US-05 · P0 · Inspect requirements.** As a learner, I want to know exactly which job statements generated each requirement.
- **AC:** Each requirement has a stable ID, wording, priority, and reference to the saved job snapshot or an explicit “inferred” tag.
- **AC:** Duplicate requirements are merged without losing source references; vague phrases are not promoted to hard requirements.

**US-06 · P0 · Review candidate evidence.** As a learner, I want to see transferable experience rather than a keyword-only comparison.
- **AC:** Findings distinguish **documented**, **self-reported**, **demonstrated by assessment**, and **unassessed**.
- **AC:** Missing résumé mentions are not automatically labelled as a lack of competency.
- **AC:** User can confirm, correct or remove a mapping; corrections are retained for future plan versions.

**US-07 · P1 · Perform a targeted baseline diagnostic.** As a learner, I want a short challenge to clarify uncertain skills.

**M5 note:** this diagnostic is the implementation of a self-reported skill's `validate` step in the
US-27 path. A diagnostic result is evidence, never mastery (US-27/US-28).

- **AC:** A diagnostic targets no more than three high-impact gaps per session and is skippable.
- **AC:** Feedback references a published rubric; skipping is not equivalent to failing.
- **AC:** Diagnostic results are stored as evidence, with method and timestamp.

### Epic C — curriculum and roadmap

**US-08 · P0 · Generate a personalised plan.** As a learner, I want a structured weekly programme based on my experience and availability.
- **AC:** Plan contains all eight canonical sections: preparation strategy, weekly roadmap, main project, certification strategy, resources, interview practice, progress tracking and personalised priorities.
- **AC:** Weekly activities contain objectives, effort estimates, prerequisites, evidence criteria and objective-linked resource references when available, with unresolved source coverage clearly labelled; detailed packs prepared on demand.
- **AC:** Sum of scheduled activity hours is within the declared time budget for every week; infeasible deadlines are flagged, not hidden.
- **AC:** Existing demonstrated competencies are accelerated or validated, not blindly retaught.

**US-09 · P0 · Approve and view a plan.** As a learner, I want a readable roadmap before committing.
- **AC:** User can review weeks and select **Activate**; generation alone does not mark anything completed.
- **AC:** Roadmap shows completed, in-progress, skipped and upcoming activities distinctly.
- **AC:** The latest approved plan version remains stable until the user approves a revision.

**US-10 · P1 · Replan when circumstances change.** As a learner, I want a new schedule when I lose time or change a deadline.

**M5 note:** the goal path's change preview and approval are P0 in US-28. US-10 remains the full
plan-revision workflow for an approved timed plan; the two must share one diff/approval mechanism
rather than growing two. P1 is being delivered ahead of M5, so US-28 imports the P.04/P.07 diff and
review rather than rebuilding it.
- **AC:** Changing hours or date produces a preview, rationale and impact on postponed skills.
- **AC:** Original assessment evidence and completed exercises remain attached to stable IDs after replan.
- **AC:** User can decline the change without altering the active plan.

### Epic D — AI study workspace

**US-11 · P0 · Continue contextual lessons.** As a learner, I want a tutor that knows my objective and previous mistakes.
- **AC:** Tutor uses active plan, relevant candidate strengths and recent evidence summaries.
- **AC:** On reload, last completed exchange, exercise and draft are accessible.
- **AC:** Tutor offers hints and explanation rather than always revealing the answer; user may explicitly request a full solution.
- **AC:** In Interview Sprint mode, the tutor can ask a timed text-based mock interview question and capture a rubric-reviewed response.

**US-12 · P0 · Submit an exercise.** As a learner, I want practical answers evaluated against clear criteria.
- **AC:** Supports text, code snippets as text and optional links; stores time, attempt number and activity association.
- **AC:** Rubric is visible before submission and feedback identifies supported successes and concrete improvements.
- **AC:** Results show **met**, **partially met**, **not met** or **insufficient evidence**, never an invented “hiring chance”.

**US-13 · P0 · Retry and contest feedback.** As a learner, I want to correct misunderstandings and demonstrate improvement.
- **AC:** Reattempts preserve older submissions, feedback and timestamps.
- **AC:** Learner may mark AI feedback inaccurate and supply a correction; the original result is not silently overwritten.
- **AC:** Skill status updates respect the assessment rubric and preserve provenance.

**US-19 · P0 · Prepare and inspect lesson sources.** As a learner, I want a trustworthy source pack so I can learn from relevant technical material.
- **AC:** Opening an activity reuses an adequate versioned pack; if coverage is missing, bounded automatic research finds eligible sources or reports uncovered facets and a recoverable limited/blocked state.
- **AC:** Source panel displays title, publisher, URL/locator, applicable version, retrieval status and coverage; the learner can select/exclude sources and use selected-only mode.
- **AC:** PDF/text/URL learning materials can be added privately with safe extraction and paste fallback; deletion/exclusion prevents future retrieval and does not erase unrelated progress.
- **AC:** Research does not disclose CVs, private notes or answers in public queries; no access bypass or unsupported full-text reuse.

**US-20 · P0 · Learn with inspectable citations.** As a learner, I want NotebookLM-style dialogue grounded in my selected sources.

**M5 note:** the notebook presents the lesson as a collapsible card and may hide inline lesson reference markers; every validated source remains available in the Sources rail and inspector, and the tutor's claim citations remain visible. The grounding rule is unchanged.

- **AC:** Material factual claims cite authorised retrieved passages, or are explicitly qualified/omitted when support is insufficient; citations resolve to the exact version and passage/locator.
- **AC:** Tutor reuses existing material before live search and respects source exclusions, selected-only mode and research budgets.
- **AC:** On source or provider failure, drafts, conversation and attempts survive; no fabricated references or automatic mastery.
- **AC:** New pack revisions preserve historical lesson/rubric references; generated examples are labelled and do not masquerade as source text.

### Epic E — progress, readiness and portability

**US-14 · P0 · View truthful progress.** As a learner, I want to separate completed activities from proven skills.
- **AC:** Dashboard displays learning time, tasks completed and skill evidence as separate metrics.
- **AC:** Skill status values are **not assessed**, **familiar**, **practising**, **demonstrated**, and **needs review**.
- **AC:** Every “demonstrated” competency links to a specific assessment/artefact and rubric outcome.

**US-15 · P0 · Read a readiness report.** As a learner, I want to see what to practise before an interview.
- **AC:** Report groups requirements by demonstrated, partially evidenced and unassessed/weak.
- **AC:** Each recommendation explains why it appears and links to relevant practice or evidence.
- **AC:** Report states that readiness is preparation evidence, not a hiring prediction.

**US-16 · P0 · Export my work.** As a learner, I want to take my plan and progress to Obsidian.
- **AC:** Generates UTF-8 `obsidian.md` with YAML front matter, eight canonical curriculum sections, readable tables, checkboxes and Mermaid diagrams.
- **AC:** Export contains assessment summaries, objective-linked source manifest (versions, verification status and gaps), books and a standalone tutor prompt; excludes private upload bytes, unauthorised excerpts and secrets, and opens as normal Markdown.
- **AC:** Export is available even when no paid feature exists.

**US-17 · P0 · Control and delete data.** As a learner, I want to understand and control how my data is used.
- **AC:** Privacy notice identifies LLM processing and third-party providers, retention approach and export/deletion controls.
- **AC:** Users can delete résumé, individual journey or account and receive an actionable status confirmation; backup purge is governed by documented policy.
- **AC:** Telemetry contains no raw résumé, answers, CV text or other unnecessary identifiers.

**US-18 · P0 · Recover from AI failures.** As a learner, I want the product to fail safely.
- **AC:** If model calls fail or output violates schema, system retries within a configured bound and displays a recoverable error.
- **AC:** Job text, résumé, draft answers and approved plan survive failed generation.
- **AC:** No partial generated plan is silently committed as an approved plan.

### M5 — Goal-first preparation (owner-directed 2026-12-06)

These stories are **P0 for M5**. They extend Epics A, B, C and E; no existing story is withdrawn and
no existing ID is renumbered. The design is recorded in ADR-014–ADR-016.

**US-24 · P0 · Record my skills, levels and goal.** As a learner, I want my skills, experience and goal saved so the product can plan around me.
- **AC:** The account holds one durable, versioned skill profile: canonical skills each with a closed self-reported level, optional source-backed experience, and the learner's corrections.
- **AC:** The skill profile is separate from the reviewed CV claims: a CV-derived claim and a self-report are labelled differently, and neither is an assessment.
- **AC:** A self-reported level is labelled self-reported everywhere and is never shown as assessed, demonstrated or evidence; it can prioritise but never satisfy a prerequisite.
- **AC:** A goal has a closed type — **role**, **project** or **new stack** — a short title and a target outcome; a role goal accepts a job URL/description and a CV, while project and new-stack goals do not require an advert.
- **AC:** A goal target is a canonical skill from the reviewed catalogue. A target outside the catalogue yields an explicit `not_covered` state with a review request; the system never invents a skill, template or edge.

**US-25 · P0 · Onboard in guided steps.** As a new learner, I want a step-by-step start that does not make me save a form.
- **AC:** Onboarding is a five-step rail (account → goal → skills and experience → availability → review and create) with no explicit Save control and no per-step Continue; a deliberate choice activation, or a changed and valid text or number answer committed on Enter or by leaving the field, advances once the step is valid, and exhaustion of traversal, defaults, draft hydration or focus never advances.
- **AC:** A pending write finishes before the step changes; a refused or invalid answer keeps the input, focuses its explained error and offers retry. A text area preserves newlines, supports Ctrl/Command+Enter and ignores IME composition. The skills list ends on an explicit **Done adding skills** or **Skip skills**, and the journey is still created by one explicit review-step action.
- **AC:** The rail is one ordered navigation representation, keyboard operable, with `aria-current="step"`, completed and current states that do not rely on colour, one focused destination heading per step change, polite step announcements, 44 px targets, short labels at 375 px without horizontal scroll, and reduced motion that changes steps immediately.
- **AC:** The review step shows the goal, target-skill count, self-report assumptions and time budget before one explicit create; no plan is generated or activated without a separate approval.
- **AC:** Going Back and changing an earlier step preserves later answers; the committed skill profile survives an abandoned rail and prefills the next visit.

**US-26 · P0 · See an editable gap for my goal, from the skill graph.** As a learner, I want to know which skills I am missing and correct the list.
- **AC:** The gap lists missing skills for the goal from the reviewed skill graph, each with its target basis: job requirement with an exact span, reviewed goal template, or added by the learner.
- **AC:** Evidence only removes a skill from the gap at the target's stated depth and scope; narrow, partial or assisted evidence leaves it in the gap.
- **AC:** The learner can add any canonical skill from the reviewed catalogue and remove any target; both actions are versioned and auditable, and the gap states the consequence of a removal.
- **AC:** Removing an employer-derived target never deletes the requirement; the gap and readiness report show that requirement as uncovered by the learner's choice.
- **AC:** A self-reported skill is shown as self-reported/unvalidated, not as evidenced, and a missing résumé mention is never inferred as a missing competency.
- **AC:** The gap states unknown and insufficient evidence explicitly and never fabricates a source or a requirement.

**US-27 · P0 · Follow a learning path.** As a learner, I want an ordered path that takes me from where I am to the goal.
- **AC:** The path orders the target skills by explicit `HAS_PREREQUISITE` edges from the reviewed graph and shows each step's kind (learn, practise, assess, validate), objectives, prerequisites and commitment.
- **AC:** A skill the learner self-reports as known receives a validation step, not a silent skip; an unvalidated self-report stays labelled.
- **AC:** The path is deterministic and versioned by goal, graph, profile and policy versions; rebuilding at the same versions produces the same path.
- **AC:** A cycle, a missing prerequisite or an out-of-catalogue skill is refused or shown as an explicit limitation; nothing is silently dropped or expanded.

**US-28 · P0 · Check progress and see what a path change does.** As a learner, I want to know when a step is done, what comes next and what changes if my goal or time changes.
- **AC:** Each step shows **not started**, **in progress**, **done**, **skipped** or **blocked**; `done` is defined by the step kind, and no step state upgrades a skill by itself.
- **AC:** The check names the next step and why, with the evidence and prerequisites it follows from; step completion and projected skill state are shown as separate metrics.
- **AC:** Changing the goal, profile or availability produces a preview of added, removed and reordered steps, the time delta, and the affected evidence and rubrics; nothing is written until the learner approves.
- **AC:** Approving a change preserves the previous path, plan and evidence versions; declining leaves the active path untouched.

**US-29 · P0 · Understand the product before signing in.** As a visitor, I want a public page that explains what Roleward does and does not claim.
- **AC:** The unauthenticated landing page states the value proposition, how it works, the evidence-not-mastery rule, the privacy position and the current limitations, with sign-in and register calls to action.
- **AC:** It makes no fabricated testimonial, user-count, hiring-probability, certification or “trusted by” claim; only reviewed copy and real product facts appear.
- **AC:** It is keyboard operable, has one `h1` and sequential headings, reports axe zero violations at every impact, works at 375 px and respects reduced motion; it reads no journey, profile or session data.
- **AC:** The built bundle contains no secret, no private fixture text and no anonymous tracking pixel or third-party embed.
- **AC:** The signed-in workspace stays behind the session guard; `/` is public and the workspace moves to an authenticated route.
- **Reference pending:** the owner supplies the visual/content reference and brand assets before design starts (ADR-016).

### Explicitly deferred stories

- **US-19 · P2:** GitHub OAuth and repository-based objective checks.
- **US-20 · P2:** Safe compilation/execution of candidate-submitted code.
- **US-21 · P2:** Live voice mock interviews with speech analysis.
- **US-22 · P2:** Direct LinkedIn employment-history integration or job application automation.
- **US-23 · P2:** Payments, credits, team plans and certificates.

## 5. Assessment and adaptation rules

> [!important] Fundamental invariant
> **Activity completion ≠ competency demonstrated.** Reading, attending a session or checking a box can update activity progress, but never alone advances a skill to “demonstrated”.

1. Skills and job requirements have stable IDs. Assessment attempts have immutable provenance (rubric version, prompt/model version, timestamp, submission and any evaluator override).
2. “Documented” experience can seed an assumption of familiarity or priority, but is not equivalent to observed ability.
3. A skill becomes “demonstrated” only when a relevant rubric meets its published threshold with a linked piece of evidence; AI-only subjective grades are labelled as such.
4. Weak or contradictory evidence triggers “needs review” or a requested follow-up, never a hidden numeric penalty.
5. Replanning uses approved skill states, time budget, must-have importance and remaining deadlines. It proposes a **diff** and seeks consent to apply it.
6. Readiness is a **coverage summary** (requirements with adequate evidence, partial evidence, missing evidence) and an actionable practice list. Never a percentage probability of receiving a job offer.
7. **Self-report is not evidence.** A self-reported skill level sets a starting point and priority only. It never satisfies a prerequisite, never removes a path step and never appears as a projected skill state.
8. **Goal targets carry provenance.** A target is an employer requirement with an exact snapshot span, a reviewed goal template, or a learner addition. Template and learner targets are labelled inferred and never counted as employer requirements.
9. **Step completion is not skill state.** A path step may be done, skipped or blocked; only an accepted assessment under the evidence policy can change what a skill is demonstrated at.

### Example evaluation rubric

For “Explain and implement ASP.NET Core exception-handling middleware”:

| Criterion | Observable evidence |
|---|---|
| Correct pipeline placement | Explains relationship to downstream middleware and exception handling |
| Functional structure | Presents viable request delegate, try/catch and response flow |
| Error handling | Avoids leaking internal implementation details in API responses |
| Architectural reasoning | Explains centralisation, testing and trade-offs |

Assessment results: `met`, `partially_met`, `not_met`, `insufficient_evidence`, with a short rationale and suggested next step.

## 6. Non-functional requirements and platform constraints

| Area | Private-beta acceptance gate |
|---|---|
| Security | Authentication and per-journey authorisation tested, including IDOR/cross-user access |
| Document safety | PDF content-type/size checks, malware gate, private storage; block active/executable content |
| Prompt injection | Treat job postings, résumé text, URLs and user submissions as untrusted data; restrict tool permissions and validate tool results |
| URL ingestion safety | Prevent SSRF (block private IPs, unsafe schemes and redirect escapes), enforce size/time limits and respect applicable site access restrictions |
| Source grounding | Exact authorised citation locators; limited mode on insufficient coverage; source/version selection and deletion tests; search and reuse policies per LKRES |
| Content rendering | Sanitise Markdown/HTML and external links before rendering LLM or user-supplied text to prevent XSS |
| Reliability | Persist user inputs and drafts before AI calls; bounded retry, idempotent jobs, safe partial-failure handling |
| AI correctness | Schema-validated structured outputs plus business-rule validation and manual review of generated requirements |
| Cost safety | Per-user quotas, maximum tokens/cost per generation, visible provider failure and rate-limit strategy |
| Accessibility | Design and test toward WCAG 2.2 AA for core web journeys; keyboard and screen-reader usability |
| Privacy | Document lawful basis, minimisation, retention schedule, deletion and processor/subprocessor terms before beta |
| Observability | Errors, latency, token counts, cost, flow completion; no sensitive payloads in ordinary logs |
| Performance | Normal API calls target p95 < 1.5 s excluding background LLM tasks; async status for slower generation |
| Data portability | Export UTF-8 Markdown from structured records; no reliance on raw chat history for progress |
| Availability | Recoverable failures and clear maintenance messages; no numeric uptime guarantee in the beta |

**LinkedIn dependency:** Standard LinkedIn sign-in permission does not expose unrestricted career history. Beta accepts user-provided text/export, not profile scraping.

**LLM use:** Start with one provider implementation behind `ILLMProvider`. Require strict output schemas, bounded retries, tracing IDs, prompt and rubric versioning. Future providers may be added without changing business data.

**Technology choices:** Python intelligence engine and FastAPI HTTP API; React + TypeScript + Vite browser UI; SQLite for the demo; configurable OpenAI-compatible Chat Completions API. See [[roleward-technical-design|Technical Design]]. Require authenticated scoped persistence, private file storage, recoverable execution and separate search/extraction/retrieval adapters. Production persistence and hosting remain open.

## 7. Minimal logical data model

```mermaid
erDiagram
    USER ||--o{ JOURNEY : owns
    USER ||--o{ CANDIDATE_PROFILE_VERSION : has
    USER ||--o{ SKILL_PROFILE_VERSION : records
    JOURNEY ||--|| GOAL : sets
    GOAL ||--o{ GOAL_TARGET : includes
    GOAL_TARGET }o--|| SKILL : targets
    GOAL ||--o{ SKILL_PATH_VERSION : derives
    SKILL_PATH_VERSION ||--o{ PATH_STEP : orders
    PATH_STEP ||--o{ PROGRESS_CHECK : tracks
    JOURNEY ||--|| JOB_SNAPSHOT : targets
    JOURNEY ||--o{ REQUIREMENT : includes
    JOURNEY ||--o{ PLAN_VERSION : has
    PLAN_VERSION ||--o{ ACTIVITY : schedules
    ACTIVITY ||--o{ PATH_STEP : advances
    JOURNEY ||--|| LEARNING_NOTEBOOK : owns
    LEARNING_NOTEBOOK ||--o{ SOURCE_PACK : contains
    ACTIVITY ||--o{ SOURCE_PACK : selects
    SOURCE_PACK ||--o{ PACK_SOURCE : includes
    SOURCE_SNAPSHOT ||--o{ PACK_SOURCE : referenced_by
    SOURCE_SNAPSHOT ||--o{ SOURCE_SPAN : contains
    STUDY_SESSION ||--o{ CITATION : displays
    SOURCE_SPAN ||--o{ CITATION : supports
    ACTIVITY ||--o{ STUDY_SESSION : opens
    ACTIVITY ||--o{ SUBMISSION : receives
    SUBMISSION ||--o{ EVALUATION : evaluated_by
    REQUIREMENT ||--o{ SKILL_EVIDENCE : supported_by
    EVALUATION ||--o{ SKILL_EVIDENCE : generates
    JOURNEY ||--o{ READINESS_REPORT : produces
```

Prerequisite edges (`HAS_PREREQUISITE`) are typed relations between skills, omitted from the diagram
to keep it readable; they are what the path orders and they must be acyclic.

**Minimum fields:**

- `Journey`: id, ownerId, mode, status, selectedProfileVersionId, selectedJobSnapshotId, targetDate, hoursPerWeek, timezone.
- `CandidateProfileVersion`: id, source types, extracted claims, corrections, createdAt.
- `JobSnapshot`: id, source URL (optional), text, retrievalAt, provenance, extractionStatus.
- `Requirement`: id, priority, role text excerpt, source location, inferred flag, mapped skill IDs.
- `PlanVersion`: id, revision, approvedAt, rationale, hours budget, status.
- `Activity`: id, planVersionId, stable skill IDs, week, estimateHours, objective, content, rubricId, status.
- `LearningNotebook`, `SourceSnapshot`, `SourcePack`, `SourceSpan`, `Citation`: scoped selection, exact versions, coverage, rights, locators and validated claim references; see LKRES.
- `StudySession`: id, activityId, messages and compact context summary, time/usage metadata.
- `Submission` and `Evaluation`: attempts, rubricVersion, result, rationale, evaluator provenance.
- `SkillEvidence`: id, skillId, source/evaluation, state, confidence descriptor, timestamp, supersededBy.
- `ReadinessReport`: id, planVersionId, requirements coverage and recommendations.
- `SkillProfileVersion` (M5): owner, version, skills (skillId, closed self-reported level, optional experience refs), experience summaries and corrections; durable across journeys and deleted with the account.
- `Goal` (M5): journey, closed type (role/project/new stack), title, target outcome, optional job snapshot, optional reviewed template, version and status.
- `GoalTarget` (M5): goal, skillId, basis (job requirement, role/project/stack template, learner addition), priority, depth, learner add/remove action, source ref and version.
- `SkillPathVersion` (M5): goal version, graph version, profile version, policy version, ordered steps and content hash; derived and reproducible.
- `PathStep` (M5): skill, kind (learn/practise/assess/validate), prerequisite step refs, objective refs, optional activity ref, minutes, state and evidence refs.
- `ProgressCheck` (M5): watermark, per-step state, nextStepId and reason; separate from the skill projection.
- `FileAsset` and `AuditEvent`: storage IDs, ownership, deletion and access actions.

**Versioning invariant:** New plan versions reference stable activities/skills and may supersede scheduling, but never delete past submissions or evidence.

### Suggested API surface (illustrative, not frozen)

| Verb | Route | Purpose |
|---|---|---|
| POST | `/api/journeys` | Create target journey |
| POST | `/api/journeys/{id}/job` | Supply job URL/text and create snapshot |
| POST | `/api/profiles/resume` | Upload résumé and extract text |
| POST | `/api/journeys/{id}/analyse` | Start structured analysis job |
| PATCH | `/api/journeys/{id}/skills` | Accept/correct skill mapping |
| PUT | `/api/v1/skill-profile` | Save the owner-scoped, versioned skill profile |
| POST | `/api/v1/journeys/{id}/goal` | Set the journey goal and its type |
| GET | `/api/v1/journeys/{id}/goal-gap` | Read the derived goal gap |
| PUT | `/api/v1/journeys/{id}/goal-targets` | Add or remove target skills |
| GET | `/api/v1/journeys/{id}/path` | Read the versioned learning path |
| GET | `/api/v1/journeys/{id}/progress` | Read step progress and the next step |
| POST | `/api/v1/journeys/{id}/path/preview-change` | Preview a goal/profile/availability change |
| POST | `/api/v1/journeys/{id}/path/apply-change` | Approve and apply the previewed change |
| POST | `/api/journeys/{id}/plans` | Generate draft plan |
| POST | `/api/plans/{id}/activate` | Approve version |
| GET | `/api/journeys/{id}/notebook/sources` | Inspect notebook sources and coverage |
| POST | `/api/journeys/{id}/notebook/sources` | Add permitted source or selection revision |
| POST | `/api/activities/{id}/research` | Prepare or refresh bounded source pack |
| POST | `/api/activities/{id}/sessions` | Start study session |
| POST | `/api/activities/{id}/submissions` | Submit assessment attempt |
| GET | `/api/journeys/{id}/readiness` | Read readiness report |
| GET | `/api/journeys/{id}/export` | Download Obsidian Markdown |
| DELETE | `/api/journeys/{id}` | Delete a journey |

Long-running operations return a job ID, status and polling endpoint; they must not hold an HTTP request open indefinitely.

## 8. Metrics, hypotheses and instrumentation

**North-star metric:** *Weekly Evidence-Active Learners (WEAL)* = unique active-journey learners who complete at least one rubric-reviewed exercise or diagnostic in a calendar week. A chat response or page view does not count.

| Funnel stage | Metric | Provisional private-beta target |
|---|---|---|
| Setup | % who reach reviewed skill analysis after starting onboarding | ≥ 70% |
| Activation | % of activated journeys starting a first lesson within 72 h | ≥ 60% |
| First value | % of activated journeys submitting an assessed exercise within 7 days | ≥ 50% |
| Engagement | % of first-week evidence-active learners evidence-active in week 2 | ≥ 35% |
| Plan quality | % of respondents rating plan specificity at least 4/5 | ≥ 75% |
| Skill assessment | % of users reporting a materially incorrect must-have gap | < 20% |
| Generation reliability | % of successful jobs yielding schema- and budget-valid plans | ≥ 95% |
| Grounding quality | Audited claim/citation support and citation resolution | ≥90% supported pairs; 100% authorised resolvable committed citations |
| Research economics | Search calls, extraction cost, pack reuse and latency | Measure median/p95; configure caps before beta |
| AI economics | Median and p95 model spend per journey and assessed session | Measure first; set caps before public launch |
| Learning outcomes | Change on comparable baseline and follow-up rubric | Positive direction; sample and method reported |

> [!note] Targets are hypotheses, not forecasts
> In a beta with 10–20 participants, funnel percentages are noisy. Record numerator/denominator, interviews and qualitative failures. Do not infer hiring impact or mastery from small samples.

**Core events (no CV text or answers):** `journey_created`, `input_saved`, `job_extraction_failed`, `profile_reviewed`, `gap_corrected`, `plan_generated`, `plan_activated`, `lesson_started`, `source_pack_prepared`, `research_limited`, `citation_validation_failed`, `assessment_submitted`, `evaluation_saved`, `plan_revision_approved`, `readiness_viewed`, `export_created`, `journey_deleted`.

**Properties:** pseudonymous user/journey ID, mode, elapsed time, duration bucket, plan version, skill count, outcome status, request/job correlation ID, token and cost totals. No raw personal documents or answer bodies in event payloads.

**Research plan:** Interview 5 developers before beta about current process; run 10–20-person private beta across both modes; conduct 30-minute exit interviews; compare first plan vs corrections and first vs later assessment answers; manually audit 20 generated skill claims, 20 rubric judgements and all high-severity incidents.

## 9. Sprint backlog and release plan

**Delivery model (v0.2.1 estimate):** Six dependency-ordered delivery phases retaining S1–S6 task IDs. Base effort 892 developer-hours (502 engine/research + 390 incremental web); 1,071 hours with 20% reserve. These phases are not fixed two-week sprints. See [[job-readiness-platform-delivery-backlog|Estimated Delivery Backlog]] for per-task estimates, overlap rules, capacity and a narrow alpha. Each phase ends with a demonstrable vertical slice.

### Delivery phase 1 — Foundation and secure journey

| ID | Priority | Deliverable / task | Exit evidence |
|---|---|---|---|
| S1-01 | P0 | Repository, CI, frontend/backend skeleton, environments | Build/test/deploy succeeds |
| S1-02 | P0 | Auth, user isolation, account and journey tables | Cross-user access test denied |
| S1-03 | P0 | Create-journey screen and mode/constraints | Journey persists across login |
| S1-04 | P0 | Basic privacy policy/data inventory, retention decisions | Sign-off before upload |
| S1-05 | P0 | Instrument onboarding funnel and error tracing | Events visible without raw PII |

**Sprint demo:** Create, save and reopen a secure empty journey.

### Delivery phase 2 — Input ingestion and human review

| ID | Priority | Deliverable / task | Exit evidence |
|---|---|---|---|
| S2-01 | P0 | Job URL fetch + paste fallback, snapshot storage | Blocked URL degrades cleanly |
| S2-02 | P0 | Private PDF upload, scanning, text extraction/preview | Safe sample + malformed PDF tests |
| S2-03 | P0 | Structured role extraction and source-backed claims | Schema checked and inspectable |
| S2-04 | P0 | Experience evidence extraction, transferable mapping | Supported vs unknown distinction |
| S2-05 | P0 | Human skill-gap review and correction screen | Corrections survive regeneration |
| S2-07 | P0 | Source registry, safe search/extraction adapter and rights metadata (L0/L1) | Fixture and bounded live acquisition checks |
| S2-06 | P1 | Baseline diagnostic prototype | One rubric evaluated end-to-end |

**Sprint demo:** Upload a résumé, paste a job and correct a gap assessment.

### Delivery phase 3 — Curriculum generation and roadmap

| ID | Priority | Deliverable / task | Exit evidence |
|---|---|---|---|
| S3-01 | P0 | Port Codex skill's eight-section logic into versioned prompt/schema | Plan schema validation tests pass |
| S3-02 | P0 | Hours/week and deadline scheduling logic | Every week obeys budget |
| S3-03 | P0 | Plan approval, draft/active versions and roadmap view | Draft cannot alter active plan |
| S3-04 | P0 | Generation jobs, retries, tokens and cost caps | Failure leaves inputs intact |
| S3-05 | P0 | Objective/source mapping, coverage and source-pack lifecycle (L2) | Missing facets visible, no fabricated verified links |

**Sprint demo:** Generate and approve a realistic, budget-balanced personalised roadmap.

### Delivery phase 4 — Tutor and study sessions

| ID | Priority | Deliverable / task | Exit evidence |
|---|---|---|---|
| S4-01 | P0 | Session UI: content, chat, hints, draft and navigation | Resume after reload |
| S4-02 | P0 | Tutor orchestration with relevant context window | Tutor references correct skill/plan |
| S4-03 | P0 | Rubric display and submission capture | Attempt stored with stable IDs |
| S4-04 | P0 | Rate limiting and recoverable provider errors | Failed calls preserve draft |
| S4-06 | P0 | Notebook source panel, private uploads, selection, scoped retrieval (L3-01) | LK-01/08/09/14 pass |
| S4-07 | P0 | Grounded tutor, citation validation and limited mode (L3-02) | LK-04/05/07/10 pass |
| S4-05 | P1 | Tutor pedagogical modes (hint-first/full answer) | User choice respected |

**Sprint demo:** Start a lesson, ask the tutor, submit a written exercise.

### Delivery phase 5 — Evaluation, evidence and progress

| ID | Priority | Deliverable / task | Exit evidence |
|---|---|---|---|
| S5-01 | P0 | Schema-validated assessment and feedback | Four possible rubric outcomes |
| S5-02 | P0 | Immutable attempts, user dispute, evidence provenance | Historical attempts preserved |
| S5-03 | P0 | Dashboard: study activity vs proven skills | Skipping does not imply mastery |
| S5-04 | P0 | Readiness coverage computation | Traced to job requirements |
| S5-06 | P0 | Freeze technical reference versions with assessment (L4-01) | Refresh does not change prior rubric judgement |
| S5-05 | P1 | Proposed replanning with explicit approve/reject | No silent changes to active plan |

**Sprint demo:** Submit, retry, receive feedback and inspect linked skill evidence.

### Delivery phase 6 — Portability, safety and private beta

| ID | Priority | Deliverable / task | Exit evidence |
|---|---|---|---|
| S6-01 | P0 | Readiness report UI with gaps and interview prompts | Every judgement references evidence |
| S6-02 | P0 | `obsidian.md` export: YAML, diagrams, checkboxes, 8 sections | Markdown validates and opens |
| S6-03 | P0 | Journey/account deletion, file cleanup and retention jobs | Deletion integration tests pass |
| S6-04 | P0 | Security, accessibility, prompt-injection and regression tests | No release-blocking findings |
| S6-05 | P0 | Beta analytics, tester feedback, operational runbook | Invite-only rollout and rollback ready |
| S6-07 | P0 | Source manifest, deletion propagation and grounding benchmark (L4/L5) | LK invariants and live smoke test pass |
| S6-06 | P1 | One-click plan revision and diagnostic polish | Ship only if P0 exit gates pass |

**Sprint demo:** A complete end-to-end journey, exported and deletable, with readiness summary.

### M5 — Goal-first onboarding and skill path (owner-directed 2026-12-06)

This milestone adds US-24–US-29 ahead of the beta rows. It reuses the existing engine rather than
replacing it: the goal gap and path are deterministic projections over the reviewed skill graph, the
existing plan stays the timed schedule, and the existing evidence policy is unchanged.

| Area | Deliverable | Exit evidence |
|---|---|---|
| Engine | Goal, skill profile, goal gap, path and progress contracts and operations (I6-01–I6-04) | T31–T36; reproducible path; self-report never evidence |
| Knowledge | Reviewed `HAS_PREREQUISITE`/`IS_SPECIALISATION_OF` edges and role/project/stack goal templates (L6-01) | Reviewed seed manifest; cycle test; goal templates resolve to canonical skills only |
| Web | Landing page, onboarding rail, skill profile/gap editor, path/progress view, path-change preview (S7-01–S7-05) | axe 0, keyboard, 375 px, no secret in the bundle |
| Gate | Gap and path truthful for a role, a project and a new-stack goal | Criterion 10 |

Estimates and dependencies live in the Delivery Backlog §10. This milestone is additive to the beta
remainder; it is not a substitute for L5-01, deployment, retention or privacy closure.

### Scope cut order if delivery slips

1. Cut auto-replanning (P1); retain manual adjustment and explicit plan regeneration.
2. Cut standalone diagnostics (P1); keep assessment inside lessons.
3. Cut Studio artefacts and enhanced resource/book enrichment (P1); retain P0 source discovery, coverage, source selection and validated citations.
4. Cut non-essential UI polish and additional AI providers.
5. **Do not cut** account isolation, candidate review/corrections, time-budget validation, recorded evidence, data deletion or honest readiness communication.

## 10. Definition of Done and launch gates

### Story-level DoD

- Acceptance criteria passing in automated tests or recorded manual QA.
- Server-side authorisation and input validation implemented; error and loading states tested.
- Structured LLM output schema and business rules verified, with handling for refusal, truncation and timeout.
- Accessible keyboard path and core screen-reader labels checked.
- Analytics event emitted without sensitive content; metrics and logging available.
- Privacy impact and source handling reviewed when data or providers change.

### Private-beta release gates

1. Tester can complete the onboarding rail (goal → skills → availability) and, for a role goal, **job + résumé → correction → approved roadmap → tutor exercise → assessment → readiness → export**; for a project or new-stack goal, **goal → gap → path → plan → assessment → progress**.
2. Every displayed claim of demonstrated skill links to evidence, and every unverified claim is labelled.
3. No cross-account file/journey access, unsafe code execution or prompt-driven external action.
4. AI request limits and model spend budgets are configurable and observed.
5. Generated plans validate structurally and do not overbook weekly hours.
6. User can delete data and can understand processing/retention policy.
7. Representative browser/mobile, keyboard and accessibility checks completed, including the public landing page and the onboarding rail.
8. Incident response and rollback plan exist, and tester support channel is staffed.
9. A learner completes a cited notebook lesson using a reusable source pack; a missing-source scenario exercises bounded live research or honest limited mode; all LKRES critical safety/citation invariants pass. Search and indexing cost limits and source deletion are verified.
10. The goal layer is truthful: a self-reported level never appears as evidence; a removed employer target stays uncovered; the path is reproducible from its pinned versions and a path change is previewed and approved before it applies.

## 11. Risks, dependencies and unresolved decisions

| Risk / decision | Likelihood / impact | Mitigation or next decision |
|---|---|---|
| Job URL blocked or removed | High / Medium | User-pasted content and snapshot timestamp |
| LLM infers unsupported skills | High / High | Source-linked review, correction and evaluation audit |
| AI grading varies across runs | High / High | Stable rubric versions, bounded prompts, disputes and calibrations |
| Time plans unrealistic | Medium / High | Deterministic hour budgets, explicit deferred topics |
| Uploaded text contains prompt injection | Medium / High | Treat all external text as untrusted; no privileged tool calls from it |
| Sensitive CV information leaks in telemetry | Medium / High | PII filtering, private storage, strict logging allowlists |
| Model cost spikes | Medium / High | Limits per account/action, cached summaries and monitoring |
| MVP too broad for solo delivery | High / Medium | Vertical slices, explicit cut order, P0 release gates |
| Incorrect or stale technical teaching | Medium / High | Versioned source packs, coverage and claim-level citation review |
| Research costs and reuse restrictions | Medium / High | Bounded acquisition, permitted indexing only, explicit limited mode |
| Subjective readiness overclaims | Medium / High | Explain evidence quality; no hiring probabilities |
| A self-reported level is read as evidence | High / High | A closed self-reported vocabulary, a separate profile record, and tests that prove it never satisfies a prerequisite or a skill state (ADR-014) |
| The reviewed seed has no prerequisite edges or goal templates | High / High | L6-01 authors and reviews them before the gap/path screens ship; until then an out-of-catalogue goal answers `not_covered`, never an invented path |
| Goal-first scope delays the beta evidence and deployment work | High / Medium | Two M5 gates: the goal layer first, then E0 evidence, deployment and privacy; the plan states the split instead of hiding it |

**Decisions to resolve during discovery:**

1. Expected solo-development capacity and whether an external UI/QA collaborator is available.
2. Preferred LLM, search/extraction and retrieval adapters (privacy, rights, cost and rate limits); production hosting deferred.
3. Maximum résumé lifetime and precise deletion/backups policy after legal review.
4. Whether baseline diagnostics are included in first private beta or activated after initial usage.
5. Beta invite criteria (career transition vs interview sprint mix) and accessible test devices.
6. Initial pricing experiment only after evidence of recurrent value and inference-cost measurements.

## 12. Verification references

These are implementation and compliance references, not substitutes for a legal/privacy review:

- ICO — Data protection by design/default: https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/accountability-and-governance/guide-to-accountability-and-governance/data-protection-by-design-and-by-default/
- ICO — Storage limitation: https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/data-protection-principles/a-guide-to-the-data-protection-principles/storage-limitation/
- LinkedIn — Getting access to APIs: https://learn.microsoft.com/en-us/linkedin/shared/authentication/getting-access
- W3C — WCAG 2.2: https://www.w3.org/TR/wcag/
- OWASP — LLM Top 10 2026: https://genai.owasp.org/top-10-for-llm-applications-2026/
- OpenAI — Structured model outputs: https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=responses

---

> [!summary] Product review recommendation
> Approve the **job-specific, developer-first, evidence-based MVP** with one active journey, one LLM provider, human-correctable skills, a time-bounded curriculum, source-grounded notebook practice, persisted assessments and a readable readiness report. Treat automatic replanning, direct integrations and live interviewing as post-MVP enhancements until the core preparation loop demonstrates repeat use.
