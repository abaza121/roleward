# Synthetic reliability note REL-02: request deadlines across retries

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes how one synthetic HTTP client bounds the total time a call may spend, including
every retry. It applies independently of any product version.

## 2. Guidance

Every request carries an absolute deadline that the caller sets once and every hop propagates
unchanged. Each attempt computes the time it may still spend from that deadline instead of starting
a fresh timeout, so two retries cannot outlive the caller's patience. When the remaining time is
shorter than the smallest useful attempt, the client fails fast with a deadline error and does not
open a connection that it would have to abandon.
