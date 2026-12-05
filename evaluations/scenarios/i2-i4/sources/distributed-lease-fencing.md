# Synthetic distributed-systems note DST-01: leases and fencing tokens

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes how one synthetic coordination service protects shared storage from a stale
lease holder. It applies to synthetic lease protocol 2.

## 2. Guidance

A lease holder that writes to shared storage presents a fencing token together with the write. The
token increases with every lease grant, and the storage layer rejects any write whose token is lower
than the highest token it has already accepted. A holder that was paused while its lease expired can
resume, but its stale token is below the accepted one, so the storage layer refuses the write even
though the holder still believes it leads.
