---
name: frontend-testing
description: Tests the Roleward React/TypeScript web workspace with Vitest, Testing Library, MSW, Playwright and axe, and verifies live UI behaviour in a real browser. Use when building or changing UI, Markdown rendering, citations, streaming chat, Mermaid, accessibility or layout, when a browser check is requested, or before claiming a UI change works. Covers component tests, end-to-end runs, browser tooling availability and required evidence.
---

# Frontend testing

## Ground rules

- Screenshots and typing are not proof. Name the claim you are verifying, the action that exercises it,
  and the observation that confirms it (DOM/role, console, network, test output).
- This repository is specifications first. If `frontend/package.json` is missing, the A3 scaffold has
  not landed: say so and stop. Do not scaffold a second package, add a global runner, or hand-write a
  test harness that the project's own scripts do not use.
- Offline and synthetic. No real CVs, job postings or credentials in fixtures, URLs, localStorage or
  screenshots. Never paste secrets into a page, a console or a test file.
- Follow `test-driven-development` for component logic and `accessibility-engineering` when auditing.

## Commands

Run from `frontend/` unless stated otherwise.

```bash
npm ci
npm run typecheck
npm run lint
npm run test -- --run            # Vitest, jsdom, single pass
npm run test -- --run src/components/MarkdownView.test.tsx
npm run build
npm run test:e2e                 # Playwright, headless
npm run gen:api                  # after the OpenAPI contract changes
```

The Vite dev server proxies `/api` to `127.0.0.1:8000`; Playwright's `webServer` is expected to start
both sides. Report the command and the result; a build that was not run is not a passing build.

## Choose the cheapest layer that can fail

| Claim | Test |
| --- | --- |
| Model, sanitizer, formatter, reducer | Vitest unit test, no DOM |
| Component rendering, roles, focus, keyboard | Testing Library + jsdom + `userEvent` |
| Data fetching, loading/empty/error states | Testing Library + MSW handlers for `/api` |
| Accessibility regression | axe assertion on the rendered container |
| Routing, real HTTP, streaming, layout | Playwright against the built or dev app |
| "What does the user actually see right now" | Browser tooling (below), used sparingly |

MSW handlers are the default for component tests. A Playwright test that reaches the backend needs a
seeded synthetic database and a scripted model mode; never point it at a live provider.

## Roleward-specific checks

- **Markdown:** GFM renders, fenced code blocks stay intact, raw HTML stays disabled, links are safe.
  Add a case for the sanitizer allowlist, not only for a happy-path document.
- **Mermaid:** untrusted input is rendered under a strict policy; invalid or disallowed diagrams fall
  back to readable text instead of throwing or blocking the page.
- **Citations:** anchors resolve to an authorised source span; an invalid or foreign citation must not
  render as a link, and no citation is invented client-side.
- **Streaming chat:** provisional text may appear, but only validated final content and its citations
  are authoritative. Test cancellation, an error mid-stream and reconnection/retry behaviour.
- **Authorization UI:** a 401/403 renders an actionable state, not an empty shell; owner scoping is
  never implied by the client alone.
- **Accessibility:** keyboard-only path through the shell, visible focus, labelled controls, live
  region for streaming text, `prefers-reduced-motion` honoured, contrast at WCAG 2.2 AA.
- **Bundle safety:** after `npm run build`, grep `dist/` for provider keys or tokens; nothing sensitive
  is in the browser bundle or telemetry payloads.

## Browser verification

Prefer the project's Playwright suite for anything repeatable. Use a live browser for exploratory
checks, layout/visual questions and console/network evidence.

1. **Check availability first.** `.pi/mcp.json` configures two project servers with deferred exposure:
   `playwright` (25 `browser_*` tools) and `chrome-devtools` (33 tools). Their tools are not declared
   until `tool_search` loads them, so search first (tool names resolve as
   `mcp__playwright__browser_navigate` and similar). If neither server is available, do not pretend a
   browser was inspected: run `npm run test:e2e` and report that live browser verification was
   unavailable.
2. **Start the app** (`npm run dev`, or the E2E `webServer`) and confirm it is listening before
   navigating. Stop the servers you started when finished.
3. **Inspect before acting:** `browser_navigate`, then read `browser_snapshot` for roles and labels
   instead of guessing selectors. Act with `browser_click`, `browser_type`, `browser_fill_form` or
   `browser_select_option` by role and accessible name, and `browser_wait_for` for async states — never
   a fixed sleep.
4. **Collect evidence:** `browser_console_messages` and `browser_network_requests` (or
   `browser_network_request` for one call) for every flow you claim works. Failed, 4xx/5xx and
   unexpected third-party requests are findings, not noise.
5. **Visual claims** need `browser_take_screenshot` at a stated viewport (`browser_resize`); say what
   you compared and at what size. Judge layout only from the rendered page, never from source.
6. **Reach for `chrome-devtools` only for what Playwright cannot show:** `lighthouse_audit` for a
   diagnostic score, `performance_start_trace`/`performance_stop_trace` plus
   `performance_analyze_insight` for a slow interaction, `get_css_styles` for a computed-style
   question. Lighthouse is a diagnostic; the axe assertion in the Playwright suite is the a11y gate.
   Do not drive the same flow twice through both servers.
7. The browser is restricted to localhost origins. If the page needs a blocked origin, report it
   instead of loosening the restriction. `browser_run_code_unsafe` and `evaluate_script` are for
   inspection only: never use them to work around a product bug or to inject secrets.
8. Close the browser (`browser_close`) and stop the dev servers when you are done.

## Failure triage

1. Read the first error and the failing assertion; do not add retries, `test.only` or `waitForTimeout`
   to make it disappear.
2. Distinguish an implementation bug, a wrong expectation, a fixture/MWS mismatch and a flaky timing
   assumption. Only the first is a code fix.
3. Check console output for React warnings (`act`, keys, hydration) that reveal a real defect even when
   the assertion passes.
4. A flaky test is a defect in the test: make the synchronisation explicit and deterministic.
5. Do not lower axe rules, remove labels, or drop keyboard assertions to reach green.

## Evidence to report

The claim verified, the command or browser actions used, observed output (test summary, console,
network, screenshot path), files changed, and what remains unverified. State explicitly when only
component tests ran and no browser or E2E run happened.
