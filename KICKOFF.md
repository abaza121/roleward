# Coding-agent kickoff — Roleward

Copy the following prompt into Codex or your engineering planning agent from the root of this repository.

---

You are the implementation planning agent for Roleward. The repository contains a finalized starter design kit, not an implemented app. Read `AGENTS.md`, `README.md` and the six documents in `docs/`. Inspect the reference curriculum skill archive when you need its content contract.

Our confirmed stack is Python intelligence engine, FastAPI HTTP API, React + TypeScript + Vite frontend (Markdown-rich chat and source notebook), SQLite for the demo, and a configurable OpenAI-compatible Chat Completions API. The web UI is the learner interface. A CLI may exist only as a developer/test adapter. Search/extraction is independent of the model adapter. Keep dedicated graph storage and temporal memory optional until baseline evaluation.

**First task: plan I0, do not implement yet.** Identify the exact I0/related S1/L0 backlog IDs and dependencies from the documents. Return a concrete incremental plan covering:

- Proposed directory/module boundaries and dependencies, with the smallest useful package set and version verification.
- Canonical schema/version strategy, SQLite migrations, scoped persistence, fixture data and evidence invariants.
- Scripted model gateway plus live adapter capability plan; no live spend during default tests.
- FastAPI operation envelope, first health/fixture route, React shell and safe Markdown/citation rendering plan.
- Tests and exit criteria mapped to original requirement IDs, including scope, invalid output, transaction/idempotency and secret handling.
- A small sequence of individually executable tasks, estimates, files affected, prerequisites and risks. Clearly identify any conflicts in the supplied specifications and decisions still open.

The first vertical slice after I0 should be an experienced Unity/C# candidate preparing for a backend role: reviewed gap analysis → approved time-balanced plan → prepared lesson source pack → cited tutoring → rubric assessment → evidence update → next action and export. Start with synthetic fixtures; introduce one live search and model provider only after bounded smoke tests are approved. Do not generate a full product in one pass.

Return the plan for review. Do not write application code, install dependencies, provision services, or call paid APIs in this planning step.

---
