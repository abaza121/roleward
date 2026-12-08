# Synthetic game note GAM-05: frame-time reporting in build 7.2

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes the frame-time measurement a synthetic engine reports for build 7.2. It does not
apply to build 8.0 and names no real engine, studio or product.

## 2. Guidance

In synthetic engine build 7.2, the profiler reports the mean frame time over a window of two hundred frames and the pool's allocation count resets at the start of every window. Because the headline figure is a mean, one long stall inside the window raises it by less than the stutter a player notices, so this build's own guidance is to read the maximum frame time alongside the mean rather than the mean alone. The pool in build 7.2 also grows by doubling when it runs dry, so a session that peaks once keeps the doubled capacity for the rest of its life and the allocator is never asked again.
