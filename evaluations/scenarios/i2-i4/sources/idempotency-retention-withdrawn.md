# Synthetic idempotency note IDM-04: the withdrawn retention rule

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note preserves the superseded synthetic guidance on request-key retention so the conflict case
stays visible. It is not the selected guidance.

## 2. Guidance

An earlier revision of this guidance, since withdrawn, fixed the retention window at a flat 24
hours: a key older than one day was discarded and a later request was handled as a new intent. The
revision was withdrawn because a client that backs off for longer than a day loses its original
outcome without ever receiving a replay. The current guidance leaves the window to the product, so
the two statements cannot both be applied.
