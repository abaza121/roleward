# Synthetic reliability note REL-01: retry backoff and jitter

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes the retry policy of one synthetic HTTP client. It applies independently of any
product version and names no real service or library.

## 2. Guidance

The client retries a failed request with exponential backoff and adds a random jitter to every
delay. Without jitter, instances that failed at the same instant retry at the same instant again, so
a recovering dependency receives one synchronized burst instead of a spread of attempts. Full jitter
chooses a delay uniformly between zero and the computed cap, which shortens the tail of the retry
storm at the cost of occasionally retrying sooner than the base interval.
