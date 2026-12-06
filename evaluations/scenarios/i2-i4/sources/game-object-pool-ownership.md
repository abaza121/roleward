# Synthetic game note GAM-04: pooled objects and explicit ownership

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes how one synthetic engine manages the short-lived simulation objects a session
creates and releases many times per second. It applies independently of any engine version and names
no real engine, studio or product.

## 2. Guidance

A simulation object that is created and released at a high rate is taken from a pool the session allocates once and returned when the session releases it, so the steady state allocates nothing and the frame cost of a spawn is a field write instead of an allocation. Returning an object does not destroy it, so a reference kept past the return still reads that object's fields and now reads the fields of whatever took its place next. The rule that keeps this correct is that exactly one owner holds an object at a time, that ownership moves rather than copies on a hand-over, and that a released object's handle is cleared so a second release is a detectable error instead of a silent double return.
