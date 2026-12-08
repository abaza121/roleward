# ADR-016 — Public landing page and route split

- **Status:** proposed, **blocked on the owner's visual/content reference** (owner requested
  2026-12-06; the message naming the reference was truncated)
- **Related:** ADR-006 (rendering safety), ADR-007 (data inventory), PRD US-29, Technical Design
  §7
- **Scope:** the unauthenticated entry page, the route split and the landing page's claims and
  privacy behaviour

## Context

The current `/` is a foundation-build placeholder inside the signed-in shell. It states that the
product has no analysis yet, which is no longer true, and it is not a public entry point. The owner
wants a landing page in M5.

A landing page is not only visual work. It changes the route guard, the shell's navigation, the
first paint a crawler sees, the bundle-secret scan and the accessibility surface. It also creates a
place where product claims are made, and this repository's rules forbid overstating evidence,
readiness or hiring outcomes.

## Decision

1. **`/` becomes the public landing page; the signed-in workspace moves behind `/app`.** The
   existing session guard and journey routes move under the authenticated prefix. The landing page
   reads no journey, profile or session data.
2. **The page states only what the build can prove.** Value proposition, how it works, the
   evidence-not-mastery rule, the privacy position and the current limitations. No fabricated
   testimonials, no invented user counts, no hiring-probability or certification claims, no
   "trusted by" logos.
3. **Calls to action are sign-in and register only.** No newsletter capture, no tracking pixels and
   no third-party embeds in M5; the existing local telemetry allowlist does not apply to an
   unauthenticated visitor, so the landing page emits no telemetry event at all.
4. **Accessibility, performance and security are acceptance criteria.** axe reports zero violations
   at every impact, keyboard order matches reading order, the layout works at 375 px, reduced motion
   is respected, the page has one `h1` and sequential headings, and the built bundle still passes
   the existing secret scan. No private or synthetic fixture text appears in the public page.
5. **The content and visual reference is an owner input.** The reference, copy, brand assets and any
   real screenshots are supplied before design starts. Until then this ADR stays `proposed` and the
   page is not implemented from an invented reference.

## Consequences

- Route and navigation changes touch `frontend/src/app/routes.tsx`, the shell, the session guard and
  the e2e specs; the guard's "return to the requested page" behaviour must keep working under the
  `/app` prefix.
- The public page has no session and therefore no journey context; its copy cannot render live
  product data.
- The landing page adds no backend surface and no migration. It is a web-only card.
- The existing `/` placeholder tests and the Playwright home-page assertions change; that is a
  direct boundary change, not a weakening.

## Alternatives rejected

- **Keep `/` as the signed-in home and add `/welcome`.** Rejected: the public entry point should be
  the canonical address, and a marketing detour behind auth helps nobody.
- **Add analytics or A/B copy testing on the public page.** Rejected for M5: no consent or privacy
  design exists for anonymous visitors, and the owner has not approved one.
- **Reuse the foundation placeholder as the landing page.** Rejected: its copy is false now and it
  makes no product case.

## Revisit trigger

Revisit when the owner supplies the reference, if anonymous analytics is wanted (with a privacy
design), or if the workspace route split breaks deep links the browser suite proves.
