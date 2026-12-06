# Synthetic game note GAM-06: frame-time reporting in build 8.0

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes the frame-time report a synthetic engine produces from build 8.0 onwards. It
does not apply to build 7.2 and names no real engine, studio or product.

## 2. Guidance

From synthetic engine build 8.0, the profiler reports the ninety-ninth percentile frame time beside the mean over the same window, and a window in which any single frame exceeded twice the mean is flagged rather than averaged away. The change came from sessions where the mean looked healthy while the player saw regular hitches, which a mean cannot represent however long the window is. The pooling report changed too: build 8.0 counts allocations for the whole session instead of resetting them per window, so a pool that grew once during a loading screen no longer disappears from the report of the play session that follows.
