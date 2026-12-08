# I5 story journey — screenshot package

Captured 2026-12-07 from the integration head `411a765` (F-PATH-FILE-01 merged).
Viewport 1280×800 for the desktop set, 375×812 for the phone set; full-page captures.

**How these were made.** The web build was driven by the committed I5 browser fixture
(`frontend/tests/e2e/fixtures/i5-journey.ts`), which answers the API at the HTTP boundary with
contract-shaped documents. The pages are the product's own components rendering the same
documents a fixture-mode server returns; this is a visual record, not a live-server proof.
No real person, CV, advert or provider output appears: every name, identifier and passage is
synthetic fixture text.

| File | Page | What it shows |
|---|---|---|
| `01-landing.png` | `/` | Public landing page: value proposition, how it works, evidence-not-mastery, privacy and limits. |
| `02-signin.png` | `/signin` | The one sign-in form; the session cookie is httpOnly. |
| `03-onboarding-rail.png` | `/app/onboarding` | Five-step rail: account, goal, skills, availability, review; no Save control, device-local draft. |
| `04-journey.png` | `/app/journey` | Saved journey plus the one-click **Start learning** card, with the click stated as the approval. |
| `05-goal-and-gap.png` | `/app/journey/goal` | Goal statement, employer and template targets, target removal with its uncovered consequence, advert/CV intake, and the gap grouped by basis and state (`not_covered` shown honestly). |
| `06-path-and-progress.png` | `/app/journey/path` | Derived steps with kind, prerequisites and step state; the next step and its reason; the done/shown columns kept apart; the validation skip; and the **Change this path** preview panel. |
| `07-plan.png` | `/app/journey/plan` | The eight-section plan, budget table and approval decision. |
| `08-notebook.png` | `/app/journey/notebook` | Chat-first notebook: lesson card, tutor column, and the Sources / Your notes right rail. |
| `09-progress.png` | `/app/journey/progress` | Next action, learning time, counts and stored skill states, with `needs_review` on its own row. |
| `10-export.png` | `/app/journey/export` | The rendered export with its download. |
| `11-data-and-privacy.png` | `/app/settings/data` | Data inventory and the journey/account deletion controls with typed confirmation. |
| `12-goal-and-gap-375.png` | goal | The same page at 375 px. |
| `13-path-and-progress-375.png` | path | The same page at 375 px. |
| `14-onboarding-rail-375.png` | rail | The rail at 375 px, where the 21 px radio target was found and fixed. |

## What the screenshots do not show

- A **project or new-stack goal with a plan**: the planner cannot plan either kind yet (F-I5-ASSETS-01),
  so those goals stop at goal, gap and path. L5.05 and L5.06 are parked on that finding.
- A **live provider answer**: every document is a fixture. The one opt-in live run recorded
  `provider_family: free` with `configured_family: brave`; the Brave arm is unproved.
- **Real data**: none is enabled (D-3…D-7 are owner-gated).
