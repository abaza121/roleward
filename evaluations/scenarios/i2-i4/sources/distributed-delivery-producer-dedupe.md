# Synthetic distributed-systems note DST-04: producer-side suppression

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes an alternative placement of duplicate suppression for one synthetic queue. It
applies independently of any product version.

## 2. Guidance

Duplicate suppression belongs at the producer: the producer assigns a stable message key and the
queue drops a second publish that carries a key it has already accepted. When the queue owns that
check, consumers need no deduplication table of their own and can treat every delivered message as
unique. The producer must reuse the key on retry, and the queue must keep the accepted keys for as
long as the producer may retry.
