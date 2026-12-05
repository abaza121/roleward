# CP6 walkthrough evidence

Two scripted runs recorded on 2026-12-04 against a locally migrated database and the built web app. All
data is synthetic: the account addresses use the reserved `example.test` domain and every journey belongs
to a throwaway database in a temporary directory. No real personal data, credential or provider call is
involved.

| File | What it records |
|---|---|
| `backend-walkthrough.json` | The API-level run: register, empty list, create and read, restart the server process over the same SQLite file and resume with the same cookie, sign out and confirm the old cookie is refused, sign in again, a second account's list and its byte-identical `NOT_FOUND` for the first account's journey, and the telemetry allowlist count. |
| `ui-walkthrough.json` | The browser run through the Vite proxy: register, create a journey, autosave to version 2, reload and resume, sign out, sign in and resume — with a clean console and no unexpected HTTP errors. |
| `ui-walkthrough.png` | The screenshot the browser run captured at the resumed journey. |

Reproducing them needs a migrated database, the API on `127.0.0.1:8000` and the Vite dev server; the
scripts are orchestrator-local tooling and are not part of the test suite. The equivalent behaviour is
covered by the committed suites: `backend/tests/security/`, `backend/tests/api/test_journeys.py`,
`backend/tests/invariants/test_journey_scope.py` and the Playwright smoke suite.

These are evidence for the CP6 criteria 1, 2 and 5 review in
[backlog status](../../backlog-status.md). They are not a privacy sign-off: criteria 3 depends on the
owner decisions in the [sign-off checklist](../../privacy/sign-off-checklist.md), which remain open.
