# Synthetic distributed-systems note DST-05: monotonic elapsed time

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes which clock one synthetic process reads to measure a duration. It applies
independently of any product version.

## 2. Guidance

Elapsed time inside one process is measured with a monotonic clock, never with the wall clock. The
wall clock can jump backwards when it is corrected or forwards when a host is resynchronised, while
a monotonic clock only advances and is unaffected by those adjustments. Durations such as a lease, a
timeout or a retry interval therefore use the monotonic clock, and the wall clock is used only to
label an instant for display.
