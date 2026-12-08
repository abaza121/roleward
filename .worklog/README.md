# Work log

Roleward: a job-specific, source-grounded learning workspace built in five days across eight merged
pull requests. This record explains the choices behind it, not the steps between them.

## About your build

| | |
|---|---|
| Stack | Python 3.14 engine and FastAPI API; React 19 / TypeScript / Vite web app; SQLite through SQLAlchemy 2.1 Core and Alembic, FTS5 retrieval; OpenAI-compatible Chat Completions |
| Interface | Authenticated HTTP/JSON API under `/api/v1` plus a browser app; a CLI exists only as a developer adapter |
| Coding agents | ChatGPT for research and the starter kit; Codex GPT-6.2-Sol (high) for planning and PR review; Pi with DeepSeek V4.1 Flash (effort max) as the implementation workers in Orca lanes |
| LLM used in the feature | Scripted gateway offline; DeepSeek V4.1 Flash through Deploy when live, behind a probed adapter with a $30 micro-USD ledger. GLM 5.3 Flash before that |
| Extensions built | A Pi code-intelligence extension (LSP, trigram search, AST search) used for nearly every edit, and an Orca orchestrator brief that drives four worktrees |

The `Decision:` trailer convention arrived after most of this history was published. Rewriting 1,179
commits would break the task-to-commit map, so this record carries the trailers and the convention
applies from here on; each entry names the commits that already carry its decision out.

## Decisions

### D1. Write the specification pack before any code

- **When:** day 1
- **Area:** product, specification
- **Context:** I had an idea and no implementation, in a domain with sharp rules: evidence versus completion, assistance, sourcing, who may write authoritative state.
- **Options considered:** scaffold first and specify as I go; or deliberate first and commit a starter kit (PRD, intelligence design, engine spec, research spec, technical design, backlog) with the reference curriculum skill.
- **Choice:** the starter kit, committed before a single application file.
- **Why:** those rules are cheap to state and expensive to retrofit. Trade-off: no running software on day 1, and the documents then constrain every slice.
- **Agent's role:** I deliberated the product with ChatGPT, fixed the "plan, do not implement" instruction, and edited every file before committing it.
- **Commits:** d291fa2, 3f8707f
- **Looking back:** I would put acceptance checks next to the stories, not only in the plan.

### D2. Put the agent contract and code intelligence in the repository

- **When:** day 1
- **Area:** tooling, agent setup
- **Context:** agents were about to touch every file; unstated house style made diffs noisy and weak navigation made them guess at structure.
- **Options considered:** restate the rules in each task prompt; or commit a written contract with strict typing and code intelligence (LSP, trigram search, AST search) pointed at the repository.
- **Choice:** the written contract and the tooling, in the repository's setup commit.
- **Why:** a durable contract survives context loss between lanes; a repeated prompt does not. Trade-off: maintenance, and a stale rule is worse than none.
- **Agent's role:** I wrote the rules and set the typing boundary (application code in, vendored reference material out); the agent applied them.
- **Commits:** b1f9087
- **Looking back:** I would add the "never rewrite published history" rule on day 1.

### D3. Plan with checkpoints, implement in worktree lanes, review in a fourth

- **When:** days 1–5
- **Area:** process, agent setup
- **Context:** one agent in one checkout serialised the work, and its context died mid-milestone.
- **Options considered:** one long session; or a written plan and todo, an orchestrator, three then four worktrees, owner checkpoints, one PR per milestone and a Codex review.
- **Choice:** orchestrated lanes, a fourth worktree for review and deliberation, and owner-only authority over scope and allowlists.
- **Why:** a failed lane is contained and the plan is the shared state. Trade-off: merge cost and duplicated context; four lanes is a real cap, not a default.
- **Agent's role:** the planning skill produced the plan and todo; I ran the orchestrator, verified lane diffs at checkpoints, refused a card and widened one allowlist. Codex reviewed each PR and I accepted or overruled its findings.
- **Commits:** f54702b, 9db9bb4, 6ae17a8
- **Looking back:** I would plan a smaller first slice; the plan was longer than the code needed.

### D4. Monorepo with a transport-free engine behind an enforced boundary

- **When:** day 1
- **Area:** architecture
- **Context:** FastAPI, storage and the frontend in one tree invites engine code that imports the API, which makes the core untestable and hard to replace.
- **Options considered:** separate packages or repositories; one repository with a convention; one repository with a CI-enforced import rule.
- **Choice:** one repository, engine as its own package reached only through a typed facade, with a boundary test in CI.
- **Why:** the engine is the product's value and must run without HTTP, a provider or a browser. Trade-off: one indirection on every engine-to-store path.
- **Agent's role:** I asked for the facade and the gate, and reviewed the test, which also fails on an empty scan so a moved directory cannot make it vacuous.
- **Commits:** 052da4c, 7aca99b

### D5. SQLite with one commit path, hybrid IDs and no existence oracle

- **When:** days 1–2
- **Area:** data, architecture
- **Context:** the demo must be transactional and auditable without heavy infrastructure, and privacy requires another owner's record to look identical to a missing one.
- **Options considered:** ORM-first Postgres; SQLite through the ORM identity map; SQLite with Core selects, forward-only migrations, canonical slugs plus UUIDv7 instances and one typed error enum.
- **Choice:** the third: one commit path with an idempotency key, one error-to-status map, and a scope filter inside every query.
- **Why:** short transactions and explicit selects are auditable, and the scope rule does not depend on caller discipline. Trade-off: the ORM's conveniences are gone.
- **Agent's role:** I set the invariants and made claim identity an owner decision rather than a workaround inside the application.
- **Commits:** ce147a1, 4a345e1
- **Looking back:** I would make claim identity additive from the start instead of finding the gap at review.

### D6. The model proposes; the application validates and commits

- **When:** days 1–3
- **Area:** architecture, model behaviour
- **Context:** a model that writes records can invent skills, spans or citations, and a fixture-only suite can hide it.
- **Options considered:** let the model return final records; or typed proposals validated against the catalog, source spans and coverage, behind a scripted gateway with a versioned schema gate.
- **Choice:** proposals only. Extraction, mapping and classification become reviewable records, and review stays authoritative.
- **Why:** evidence stays honest and the suite stays offline and deterministic. Trade-off: every model surface needs a validator and a schema set.
- **Agent's role:** I set the rule and reviewed the validators: an unknown input fails closed, and one bounded repair is the only retry.
- **Commits:** 0a8fa38, 70f0be4

### D7. Runtime owns the schedule, the rubric and the evidence projection

- **When:** days 2–3
- **Area:** engine, domain
- **Context:** a plan can overbook a learner, a rubric can drift after the answer is seen, and completion is routinely mistaken for mastery.
- **Options considered:** let the planner assign weeks and a model grade overall; or let the model propose activities and criteria while pure functions pack the calendar, freeze the rubric before the attempt and project evidence from accepted evaluations.
- **Choice:** the second, with an explicit infeasibility answer instead of a silently overbooked week.
- **Why:** the same inputs must produce the same record and the claim rules stay enforceable. Trade-off: the model cannot rescue a plan that does not fit.
- **Agent's role:** I asked for the invariants as tests first, and reviewed plan output that names deferred activities and blocked dependants.
- **Commits:** d316b72, c935286, 71b5585
- **Looking back:** the infeasible-plan path still needs better learner-facing copy.

### D8. Stream provisionally, persist only the validated final turn

- **When:** day 3
- **Area:** interface, safety
- **Context:** waiting 20–60 seconds behind a spinner felt broken, but a streamed token is unvalidated and can carry a citation that does not resolve.
- **Options considered:** no streaming; stream and persist what arrived; stream as provisional UI only, then validate and persist the final turn.
- **Choice:** the third, with only the final answer announced to assistive technology and a disconnect leaving an interrupted draft.
- **Why:** perceived speed without letting the model's first draft become the record. Trade-off: two render paths and a visible settle.
- **Agent's role:** I set the contract and reviewed the stream path against it.
- **Commits:** f249cbb, bcd6fc4
- **Looking back:** I would add reconnect in the same slice rather than the next one.

### D9. Index only authorised passages; delete hard and leave a receipt

- **When:** day 3
- **Area:** data, privacy
- **Context:** retrieval over learner sources must never quote what the learner may not read, and a derived index must not outlive its content.
- **Options considered:** a vector store over everything; or lexical search over authorised passages only, rebuilt from authoritative records, with hard journey and account deletion and a hashed receipt.
- **Choice:** the second, with scope applied before the query and again before context is built.
- **Why:** derived data that survives deletion is a privacy defect, and a receipt makes deletion provable. Trade-off: no semantic recall, and a rebuild after every source change.
- **Agent's role:** I chose the boundary and reviewed the deletion transaction, which removes index rows and projections too.
- **Commits:** c4c93e5, 6ff4a23, 187c24e
- **Looking back:** retrieval quality is the next thing I would measure.

### D10. Extend to a goal-first layer additively

- **When:** days 3–4
- **Area:** product, architecture
- **Context:** the build entered only through a job advert; the owner then asked for a goal (a role, a project or a new stack), while readiness counted employer requirements only.
- **Options considered:** rewrite readiness around goals; or add goals, a skill profile, a deterministic gap and a path while keeping every existing identifier, route and contract.
- **Choice:** additive, with unknown never treated as a confirmed gap, self-reported levels never treated as evidence, and a path change requiring preview and approval.
- **Why:** the job-advert journey stays valid and the specification gains rows instead of contradictions. Trade-off: two entry paths and a graph seed that still lacks reviewed edges.
- **Agent's role:** I directed the scope and overruled relabelling goal templates as employer requirements; the agent built the closure, gap and path revision.
- **Commits:** a2db889, 87986ac, 1c524a7
- **Looking back:** authoring the reviewed edges was a content task I underestimated.

### D11. Make analysis a durable operation instead of a longer spinner

- **When:** days 4–5
- **Area:** interface, architecture
- **Context:** a synchronous analysis outlived the browser and the proxy, and a reload lost the work.
- **Options considered:** raise client and proxy timeouts; or commit a queued operation, answer `202` with a run id and let one worker finish it while the synchronous routes keep their contract.
- **Choice:** the durable operation, added beside the existing route: one journey-scoped work item per unit, parent and child rows, retries, and one run per replay intent.
- **Why:** progress survives reloads, a double activation starts nothing twice, and cost is reserved before dispatch. Trade-off: a state machine, a poller and more failure modes.
- **Agent's role:** I set "additive only, no contract break" and reviewed the new routes against the unchanged synchronous contract.
- **Commits:** 076e99f, d290596, b81a6c7
- **Looking back:** I would build the status document before the first version of the UI.

### D12. One shared step rail and one measured finish estimate

- **When:** day 5
- **Area:** interface
- **Context:** onboarding, goal intake and review each had their own layout, and an unbounded inference left the learner guessing whether anything was happening.
- **Options considered:** keep three layouts and a generic spinner; or one rail with committed-gesture answers, plus a server-published estimate calibrated offline from vetted runs with held-out gates.
- **Choice:** the shared rail and a scoped finish estimate that is omitted when no profile matches the exact fingerprint, never guessed.
- **Why:** one interaction model to test for keyboard, IME, focus and reduced motion, and an honest countdown. Trade-off: a calibration artifact and a strict match.
- **Agent's role:** I set the rule that the estimate comes from stored facts, and reviewed the calibration's held-out gates.
- **Commits:** 2c40fe7, ed9e111, bfa0409

### D13. Default live mode to DeepSeek V4.1 Flash and price every call per model

- **When:** day 5
- **Area:** operations, cost
- **Context:** the default was not the model the provider served well, one price table charged the wrong model, and a reasoning model spent a generic 60-second budget thinking.
- **Options considered:** keep the old default and timeout; or resolve an official-host default to DeepSeek V4.1 Flash, price each call by the model it names, and give that model alone 300 seconds.
- **Choice:** the second, with the longer timeout scoped to that model and an explicit timeout still winning.
- **Why:** cost must be attributable and a reasoning channel is part of a model's latency. Trade-off: provider-specific defaults, kept scoped to official hosts.
- **Agent's role:** I set the budget and the rule that no other provider or model inherits the default; I reviewed the probe and the pricing.
- **Commits:** e9e35bf
- **Looking back:** per-model pricing should have existed with the first live call.

### D14. Evaluate prompt variants offline instead of looping a judge inside the budget

- **When:** days 1–2 and 5
- **Area:** testing, prompt optimization
- **Context:** prompt changes are easy to make and hard to justify, and a live judge loop would spend the whole budget deciding for itself.
- **Options considered:** hand-tuned prompts with anecdotes; or frozen scenarios with gold labels, a locked pairing split, deterministic scoring and only then a bounded live experiment.
- **Choice:** the second: labels unreachable from the runtime, offline variant scoring, and a ten-pair journey evaluation that produces candidates without changing what is pinned.
- **Why:** the suite stays offline and promotion becomes evidence-based. Trade-off: labels are expensive and a small corpus proves less than it looks.
- **Agent's role:** I specified the split and the no-judge rule, and checked that labels stayed outside the runtime and that a failed group reported figures, not an estimate.
- **Commits:** e8ab6df, 6a50179, f3a74cb
- **Looking back:** I would start the frontend and UX test loops as early as this one.

## Anything else

- **Shortcuts taken:** synthetic data only; no deployed purge, backup expiry or human-reviewed export;
  live provider tests are opt-in with a bounded budget; retrieval is lexical; the graph seed still has
  no reviewed prerequisite edges, which limits goal-first path quality.
- **Known defects left in view:** the sign-in throttle is per process, the main bundle is over its size
  advisory, and the calibration thresholds ship marked experimental.
- **Review coverage:** Codex reviewed every PR but hit its usage limit on PRs 6 and 7, so those two
  changes relied on the in-repo gates and my own browser checks.
- **What I would build next:** the reviewed skill graph edges, reconnect for the streamed tutor turn,
  and a semantic retrieval experiment measured against the lexical baseline rather than replacing it.
