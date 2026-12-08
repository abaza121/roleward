# Synthetic game note GAM-03: the superseded per-frame input sample

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note preserves the superseded input rule of synthetic engine version 3 so a version-sensitive
comparison stays possible. Synthetic engine version 4 replaces it.

## 2. Guidance

In the superseded synthetic engine version 3, the recommended loop read the device once per rendered frame and let each fixed step interpolate between the two most recent frame samples. That kept a low frame rate from stalling the simulation, but a step could consume a device state that was already one frame old, and a pointer motion split across a slow frame was applied to whichever step happened to run after that frame closed. Version 4 moved the read inside the step and latches an edge on arrival, and version 3 guidance must not be combined with a version 4 step loop.
