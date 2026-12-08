# Synthetic idempotency note IDM-01: one request key per intent

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes the key one synthetic service requires on a write that a client may retry. It
applies independently of any product version.

## 2. Guidance

A client that may retry a write sends one request key per intent, not one per attempt. The key is
chosen by the client and stays the same across every retry of the same intent, while a genuinely new
intent uses a new key. The service rejects a creating or changing request that carries no key before
it reaches the handler, so an unkeyed write never becomes a duplicate the service cannot recognise.
