# CP14 — I5 evidence receipts

One line per receipt in this directory. This is an index only; it changes nothing about the receipts
it names.

| Receipt | What it records |
|---|---|
| [baseline.md](baseline.md) | the pre-run gate at the I5 baseline head `d9c32de`, so a red gate afterwards is attributable to an I5 change |
| [live-journey.md](live-journey.md) + [live-journey.json](live-journey.json) | the one live provider journey: `analyse_job` committed at 7,914 micro-USD, `analyse_candidate` refused `INVALID_MODEL_OUTPUT`, so CP13 criterion 10 stays partial |
| [deploy-image.md](deploy-image.md) | the deploy-image receipt for the I5 head |
| [grounding.md](grounding.md) + [grounding.json](grounding.json) | the offline grounding benchmark: 8 metrics with their denominators, 12 reviewed / 1 pending expectation labels, 0 of 24 corpus questions reviewed, one `assessment.agreement` failure, cost and latency unmeasured with reasons |
| [live-grounding.md](live-grounding.md) + [live-grounding.json](live-grounding.json) | the one opt-in live grounding journey, recorded at `provider_family=free` (the `brave` family was configured but no credential was present in this environment, so the run says `free`): one search (10 hits, 19 dropped by the per-query cap, `mdn:malformed_response`), one extraction (16 passages, `full`, `citation_only`, `pending_review` rights), one committed answer whose 3 citations all resolved, 5,899 micro-USD for the run (probe 70 + answer 5,829), this owner's ledger remaining 29,988,896 to 29,982,997, 1 partial (`search`) with its cause, and one row per ledger owner so the milestone total is addable |
| [release-readiness.md](release-readiness.md) | the E0 release-readiness report at `ef4bb6f`: gate by gate, what was proved, what is partial and what was not attempted, each row naming its command and receipt |
