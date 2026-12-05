# Synthetic reliability note REL-03: circuit breaker states

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes how one synthetic client stops sending attempts to a dependency that keeps
failing. It applies independently of any product version.

## 2. Guidance

A circuit breaker stops sending attempts to a dependency that keeps failing. While the breaker is
open, calls fail immediately with the breaker's own error rather than consuming the request deadline,
and a probe request is admitted after the cool-down. Exactly one probe is admitted at a time: if it
succeeds the breaker closes, and if it fails the breaker reopens and the cool-down restarts. The
breaker does not retry on the caller's behalf.
