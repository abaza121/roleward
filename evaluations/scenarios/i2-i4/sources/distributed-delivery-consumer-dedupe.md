# Synthetic distributed-systems note DST-03: consumer-side deduplication

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes where one synthetic queue consumer removes a duplicate under at-least-once
delivery. It applies independently of any product version.

## 2. Guidance

A queue that guarantees at-least-once delivery may deliver the same message twice, so the consumer
must make handling idempotent. The usual pattern is a consumer-side deduplication key: the consumer
records the message key when it commits its effect, and a redelivery with a key it has already
recorded is acknowledged without repeating the effect. The record and the effect commit in one
transaction, otherwise a crash between them either repeats the effect or loses the message.
