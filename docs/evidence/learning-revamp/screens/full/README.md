# Full signed-in experience captures

Produced by `frontend/tests/e2e/learning-revamp.spec.ts` with `E2E_CAPTURE=1` on the
`test_the_whole_signed_in_experience_is_captured_for_review` leg. Thirteen signed-in routes at
375×812 and 1280×800; every document is answered by the shared I5 fixture, so these are layout and
copy records, not live-provider or mounted-persistence evidence.

- `manifest.json` names each image, its route and its viewport, and the commit it was captured at.
- `/app/contracts` is excluded: the developer contracts preview reads `/api/v1/dev/fixtures`, which
  the shared learner fixture does not serve.
- The public landing is not captured here; LR-18 is parked on ADR-016's visual/content reference and
  the landing page is unchanged from the I5 baseline.
- No CP14/CP15 signoff or beta readiness is claimed.
