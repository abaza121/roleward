---
name: roleward-frontend
description: Implement or refine Roleward landing pages and React app UI, including Profile settings, Notebook chat, Skill gaps, responsive layouts, shared styling, accessible components, and purposeful animations. Use for UI implementation or design-to-code tasks, not backend or API redesign.
---

# Roleward frontend

Turn an approved mockup or UX task into one small, buildable React/Vite increment. The mockup guides visual hierarchy, not API behavior or accessibility.

## 1. Read and plan

- Read the nearest `AGENTS.md`, relevant product requirements, `frontend/package.json` and lockfile, and the repo's `frontend-testing` skill. Inspect the current branch, target route, existing styles/tokens, shell, shared controls, and nearest tests before proposing changes.
- Identify the task ID if available, target route, mockup, affected files, one primary user flow, responsive states, and observable acceptance checks. Follow the repo's approval gates. Do not bundle a redesign with unrelated bug fixes.
- Keep the existing React, TypeScript, Vite, Router, Query, and sanitized Markdown pipeline. Do not rewrite API contracts, generated clients, or authoritative evidence state to match a mockup. If a proposed interaction has no backing behavior, name it as a concept or defer it.

## 2. Use the smallest appropriate building block

| Need | Default |
| --- | --- |
| Page and component styling | Extend existing CSS custom properties and I0 styling conventions. Use CSS Modules where appropriate; no blanket migration or second theme system. |
| Buttons, fields, forms, tables, disclosure | Prefer semantic HTML, existing components, and native controls. Build shared wrappers only for demonstrated reuse. |
| Keyboard-heavy tabs, modal citation drawer, menu | Reuse an existing primitive first. Otherwise propose the specific Radix primitive, add only when approved, and wrap it with Roleward styles. |
| Hover, focus, state changes | CSS transitions or immediate changes. Keep feedback local to the interaction. |
| Coordinated mount/exit that CSS makes brittle | If approved after explaining why, use Motion from `motion/react`. Enable `MotionConfig reducedMotion="user"` and explicitly suppress remaining nonessential motion in reduced-motion mode. |
| UI review | Use the existing browser/test stack. Add Storybook with `@storybook/react-vite` only if isolated component review becomes a repeated need. |

Do not install parallel component libraries, add a router or server-rendering framework, introduce an icon/font package solely for a mockup, or change the lockfile without dependency approval. If approved, use the repo's package manager and pin versions consistent with the lockfile.

## 3. Design system and screen rules

- Palette seed only: canvas `#F7F1E6`, sidebar `#EFE6D9`, ink `#331621`, action `#A53529`. Map to semantic variables for surfaces, text, border, focus, action, states, spacing, and motion. Measure the actual foreground/background contrast, including small text. Use a serif for display headings and a readable sans for controls and dense content. No purple gradients, ornamental effects, or arbitrary shadows.
- Share the app shell and base controls across routes. Let marketing and app layouts differ without duplicating tokens. On mobile, stack the hero, show one preview tab at a time, and keep primary controls reachable. Avoid displaying a desktop screenshot as the live interface.
- Landing: split hero, real HTML product preview, and a clearly labeled synthetic Unity-to-.NET walkthrough lower on the page. Never present fabricated metrics or customer outcomes.
- Profile settings: group account and learning preferences; for study-time changes, show the plan impact before applying it if supported by the actual product. Keep form errors, dirty state, and save feedback clear.
- Notebook: keep readable conversation width and the composer stable; desktop source rail and mobile drawer or inline disclosure. Opening and closing a citation must preserve reading position and restore focus. Only authorized, validated source passages are authoritative; never invent a link. No token-by-token entrance animation, forced scroll while reading, or per-token screen-reader announcements.
- Skill gaps: distinguish documented, self-reported, inferred transfer, and unknown evidence. Missing evidence is not missing skill. Use the synthetic `backend-01` fixture if present on the branch. Preserve review actions, source provenance, and saved decisions; report existing persistence bugs instead of masking them with client-only state.

## 4. Motion contract

- Give each animation one job: acknowledge an action, show where a panel came from, or clarify a state change. Start with ~120 ms for controls, ~180 ms for panels; adjust only when justified. Prefer opacity and small transforms; avoid animating layout dimensions on a busy view.
- No scroll hijacking, route-wide entrances, autoplay, loading shimmer in reduced-motion mode, or motion that delays access to controls. For CSS use `prefers-reduced-motion`; for JS check the preference explicitly where needed. Reduced mode must preserve the same result, focus order, and interactions.

## 5. Prove the change

- Before editing, record the current UI and baseline behavior where possible. Then verify the changed route in an actual browser at nominal 390 px and 1440 px widths; also check the repo's narrow-width gate if different. Test light theme unless another theme already exists. Inspect overflow, focus, reading order, contrast, and console errors.
- Verify one happy path plus relevant loading, empty, error, save/dirty, or streaming states. Use keyboard-only interaction and visible focus; test Escape and return focus for modal drawers. Check reduced-motion behavior with browser emulation and use the repo's axe checks. Automated checks do not replace manual keyboard and responsive checks.
- Prefer focused Vitest/Testing Library assertions for behavior, and Playwright screenshots for stable visual regression with synthetic data, fixed fonts/viewport, and animations disabled for captures. Test motion separately. For saving/regeneration or citation resolution, exercise the actual synthetic fixture API where supported; a stub proves rendering, not persistence or authorization.
- Run the relevant scripts from `frontend/` after inspecting package configuration: `npm run typecheck`, `npm run lint`, `npm run test -- --run`, `npm run build`, and targeted `npm run test:e2e -- <spec>`. Follow any existing serialization constraints for build and bundle checks.
- Report changed files, screenshots or observed desktop/mobile behavior, commands and results actually run, dependencies added with reasons, and unverified behavior. Never claim a screenshot or stub proves backend behavior.

## First task example

Implement one bounded slice: introduce shared theme tokens in the current style entry point and apply them to the existing Skill gaps review screen without changing its contracts. Preserve data states and keyboard behavior. Capture mobile and desktop screenshots using synthetic data and run focused tests. Propose any missing API behavior as a separate task. Do not restyle the rest of the app in this change.

## Official references

- [Vite CSS Modules](https://vite.dev/guide/features#css-modules)
- [Radix Primitives](https://www.radix-ui.com/primitives/docs/overview/introduction)
- [Motion accessibility](https://motion.dev/docs/react-accessibility)
- [Playwright visual comparisons](https://playwright.dev/docs/test-snapshots)
- [Storybook React/Vite](https://storybook.js.org/docs/get-started/frameworks/react-vite)
