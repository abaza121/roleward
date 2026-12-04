# ADR-006 — Rendering safety

- **Status:** accepted (CP1, 2026-12-04)
- **Decisions:** rendering-safety baseline confirmed in plan §9; no `D-xx` identifier
- **Source:** [plan §9–§10, §17.1](../../tasks/plan.md), [Technical Design §7](../roleward-technical-design.md)

## Context

The learner workspace renders Markdown from model output, synthetic fixtures and later authorised
library sources. All of that is untrusted input: a model can emit HTML, `javascript:` links, script
attributes or a Mermaid block with interactive directives, and a fixture can carry prompt-injection
text that looks like instructions. Rendering has to be safe by default, before any rich content
exists, because a rendering path added later is far harder to harden than one designed safe from the
start.

Two features create risk if they are rushed. Mermaid diagrams can carry `click` directives and
interactive content, and token-by-token streaming tempts a UI to announce every chunk to assistive
technology before the content is validated. The plan therefore fixes an inert Mermaid fence at I0, a strict
Mermaid policy for S4-01, and no streaming or ARIA announcement until S4-02.

Accessibility is part of the same contract. The shell must be usable with a keyboard and a screen
reader from the first commit, not retrofitted after the rendering layer is built.

## Decision

### Markdown pipeline

- `MarkdownView` uses `react-markdown` 10.1.0 with `remark-gfm` 4.0.1 and `rehype-sanitize` 6.0.0.
- **No `rehype-raw`.** Raw HTML is disabled by default, so HTML in a response is never parsed into the
  document.
- Sanitisation is an **allowlist**: `rehype-sanitize` keeps only the elements and attributes in its
  schema and removes anything outside it. Unknown or new HTML elements are dropped rather than passed
  through, so the default is denial.
- `urlTransform` restricts link and image URLs to `http`, `https`, relative targets and `mailto`.
  Everything else — including `javascript:` and `data:` URLs — is neutralised.
- External links carry `rel="noopener noreferrer"`.
- GFM tables, task lists, fenced code (rendered without evaluation and without highlighting at I0),
  blockquotes and callout-style blockquotes render.

### Citations

- `CitationAnchor` is a numeric marker with an accessible name containing the source title and
  locator.
- An unknown or unavailable citation ID renders an explicit "source unavailable" state instead of a
  dead link, so the reader is told the evidence is missing rather than misled.
- Activating a citation opens the source panel; the panel is fixture-backed at I0.

### Mermaid

- At I0 `MermaidFence` intentionally renders the fenced source as inert text with a "diagram renderer
  not enabled" note. No Mermaid library is installed (ADR-003).
- The strict render policy is fixed here and implemented in **S4-01**: only a validated Mermaid block
  is rendered, with `securityLevel: 'strict'`, size and time limits, no `click` directives and an
  iframe sandbox. Because the inert fence is the only I0 path and the strict policy replaces it
  directly, no unsafe rendering path ever exists.

### Streaming and announcements

- Streaming and token-by-token ARIA announcements are **out of scope until S4-02**. No live region
  announces in-flight content before then.
- The announcement strategy lands with streaming in S4-02, so provisional text is never presented as
  authoritative and assistive technology is not flooded with partial chunks. Final validated content
  and citations are the authoritative output.

### Shell and accessibility

- The shell has landmarks (header, navigation, main), one `h1` per route, a route-level error
  boundary, loading/empty/error states and a mode/environment badge.
- Visible focus, keyboard-operable navigation, WCAG 2.2 AA contrast, `prefers-reduced-motion`
  support and an axe smoke test in Playwright are part of the baseline, not extras.
- The client treats every response as untrusted text and routes it through this single rendering
  pipeline. No other component may emit HTML from server or model content.

## Alternatives considered

- **Enable `rehype-raw` with a sanitisation schema.** Rejected: raw HTML would be parsed before
  sanitisation, no I0 content requires HTML, and AGENTS.md requires raw HTML disabled by default. The
  allowlist is only meaningful when the dangerous parser is absent.
- **Trust fixtures and model output, and skip sanitisation.** Rejected: model output is untrusted by
  definition and a fixture can be adversarial. Sanitisation is the gate, not a formality.
- **Render Mermaid at I0 with a "trusted content" flag.** Rejected and deferred to S4-01: Mermaid is
  deliberately not installed at I0, and strict mode, size/time limits, `click` suppression and an
  iframe sandbox are a design task, not a flag. An inert fence proves the component seam safely.
- **Announce streamed tokens immediately.** Deferred to S4-02: token-level announcements flood
  assistive technology and would announce text that validation may still reject. The rule stays "no
  announcement until S4-02".
- **Render Markdown to an HTML string and inject it.** Rejected: it reintroduces the raw-HTML path
  this ADR removes. React elements from the sanitised tree are the only output.

## Consequences

- G1 and G2 can ship a usable, accessible shell before any rich content exists, and G2's XSS/GFM test
  matrix becomes the contract for later Markdown changes.
- Unknown citations are visible as unavailable rather than silently broken, which supports the
  evidence-honesty requirement later.
- The workspace shows every Mermaid fence as inert text until S4-01, which is honest at I0 rather
  than a broken or half-trusted embed.
- No syntax highlighting at I0; fenced code is plain but safe.
- Streaming UI work cannot start before S4-02, and the announcement strategy is not invented twice.
- Every new Markdown feature has to pass the allowlist and the URL scheme rule; a feature that needs
  raw HTML is a scope change.

## Status

`accepted` at CP1 on 2026-12-04 — the human review of layout, pinned versions and the green CI run. See [backlog status](../backlog-status.md).

Originally recorded from the confirmed rendering-safety baseline in plan §9 and §17.1. It is
approved at CP1 and binds G1 and G2. The strict Mermaid renderer is implemented in S4-01 and streaming
announcements in S4-02.

## Revisit trigger

- S4-01 implements the strict Mermaid renderer; the validated-block rule, `securityLevel: 'strict'`,
  limits, `click` suppression and iframe sandbox are verified before Mermaid is enabled.
- S4-02 adds streaming; the provisional-versus-authoritative boundary and the ARIA announcement
  strategy are decided there.
- A content requirement genuinely needs raw HTML. That is a new ADR with an explicit sanitisation
  schema and threat model, not an edit to this record.
- A Markdown or citation feature falls outside the current allowlist or URL schemes, for example a
  new locator shape or an embedded media type.
- The web origin's CSP and hosting are decided; they must keep this pipeline as the only path that
  turns untrusted text into rendered content.
- A reported XSS or link-injection path is found: fix the path and record the case in the XSS test
  matrix before shipping.
