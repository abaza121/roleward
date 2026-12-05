# Synthetic dependency-injection note DI-02: changes in framework 9.0

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes lifetime behaviour that a synthetic dependency-injection framework changed at
version 9.0. It does not apply to version 8.0. No real framework or package is named.

## 2. Guidance

In the synthetic dependency-injection framework 9.0 and later, the lifetimes keep their names but
scope validation is on by default: resolving a scoped service from the root provider throws instead
of silently creating a root-scoped instance. Keyed registrations also let one service type be
registered under several keys with independent lifetimes, so code that relied on the root provider
returning a scoped instance in 8.0 must create a scope or move the dependency first.
