# Synthetic cuda note CUD-03: flattened launches in toolkit 6.0

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes a launch-helper change that a synthetic compute toolkit introduced at version
6.0. It does not apply to version 5.0 and names no real product, driver or hardware.

## 2. Guidance

In the synthetic compute toolkit 6.0, the flattened launch helper composes the global coordinate on the host and passes it to the kernel as one index, so the kernel no longer receives block and thread indices separately. The helper also rejects a launch whose configured grid is not exactly the element count, which removes the rounded-up grid that version 5.0 kernels relied on for their bounds checks. A kernel written for version 5.0 that reads the separate indices, or that assumes the last block is partially filled, must be rewritten before it will compile against the version 6.0 helper.
