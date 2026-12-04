# Roleward — Starter Kit v0.3

**Prepare for what's next.**

Roleward is a job-specific, source-grounded AI learning workspace that turns a candidate's experience and target role into a feasible curriculum, guided practice and evidence-linked readiness report.

This kit is an **implementation brief**, not a runnable application. It contains the complete existing design pack, the selected technical direction, a coding-agent contract and a kickoff prompt. No newly implemented backend, frontend, database or runtime dependencies are included.

## Confirmed stack

| Area | Decision |
|---|---|
| Product / repository | Roleward / `roleward` |
| Intelligence engine | Python |
| HTTP API | FastAPI |
| User interface | React + TypeScript + Vite; browser only for learners |
| Demo database | SQLite |
| LLM API | OpenAI-compatible Chat Completions, configurable base URL/model/key |
| Document retrieval | Lexical baseline; proposed SQLite FTS5 |
| Search provider | Undecided; separate adapter |
| Graph/semantic memory | Optional experiments, not alpha dependencies |

## Read in order

1. [MVP PRD](docs/job-readiness-platform-mvp-prd.md) — product scope and acceptance criteria.
2. [Intelligence Design](docs/job-readiness-platform-intelligence-design.md) — knowledge model, evidence policy, LLM roles.
3. [Intelligence Engine Specification](docs/job-readiness-platform-intelligence-engine-spec.md) — operations, contracts, milestones, evaluations.
4. [Learning Knowledge and Research Specification](docs/job-readiness-platform-learning-knowledge-research-spec.md) — source packs, retrieval, citations, NotebookLM-style tutor.
5. [Technical Design](docs/roleward-technical-design.md) — concrete demo stack, module boundaries, persistence, API and Markdown workspace.
6. [Delivery Backlog](docs/job-readiness-platform-delivery-backlog.md) — task-level estimates and release gates.
7. [AGENTS.md](AGENTS.md) — repository instructions for coding agents.
8. [Kickoff Prompt](KICKOFF.md) — first planning handoff, no implementation until a plan is accepted.

The five inherited specification filenames are intentionally unchanged so existing Obsidian links, requirement IDs and references remain valid. Open `docs/` as a vault or copy its Markdown files into a single vault folder. The original personalised curriculum skill ZIP under `reference/` is unchanged and includes its pre-existing validator and PDF helper; it is a design reference, not a runtime dependency of Roleward.

## Getting started

1. Extract the archive into a new repository named `roleward`.
2. Open the repository in Codex or your preferred coding agent.
3. Give the agent `KICKOFF.md`; have it read the relevant documents and return an I0 implementation plan.
4. Approve the plan, then execute tasks in small increments with tests and change summaries.
5. Start with synthetic fixtures, then add an explicitly configured live model/search adapter. Never commit actual CVs, secrets or private learning records.

## Delivery assumptions

Technical alpha: 180–240 hours. Complete engine: 502 hours. Full private beta: 892 hours, or 1,071 hours including 20% contingency. These are carried-forward, unvalidated effort estimates, not fixed calendar commitments. The web UI is the learner interface; the CLI/test harness is for developers. Re-estimate after I0 and the first live provider/retrieval spike. Production infrastructure, exact model, search vendor, authentication approach, budget and dependency versions still require decisions.

## Authority

PRD governs product scope; IDD governs intelligence and evidence policy; Engine Spec governs runtime contracts and general tests; LKRES governs source-specific contracts; Technical Design governs selected stack and implementation boundaries; Delivery Backlog governs sequencing and estimates. AGENTS.md and kickoff instructions implement these, not override them. If a substantive conflict remains, record it in an ADR and seek resolution before changing a requirement. Original design pack v0.2.1 remains unchanged outside this archive.
