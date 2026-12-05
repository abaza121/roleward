# Synthetic distributed-systems note DST-02: the superseded protocol 1

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note preserves the superseded synthetic lease protocol 1 so a version-sensitive comparison
stays possible. Synthetic protocol 2 replaces it.

## 2. Guidance

In the superseded lease protocol 1, a holder decided that its lease was still valid by comparing the
local wall-clock time with the expiry time the coordinator had returned. The protocol had no fencing
token, so a holder paused across the expiry could resume and write after a new holder had taken the
lease. Protocol 2 replaced the local clock check with an unconditional token check at the storage
layer, and version 1 must not be combined with version 2 tokens.
