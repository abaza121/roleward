# Synthetic dependency-injection note DI-03: captive dependencies

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes what happens when a long-lived service holds a shorter-lived dependency. It
applies to the synthetic framework's 8.0 and 9.0 lifetime semantics.

## 2. Guidance

A singleton that holds a reference to a scoped service creates a captive dependency: the first
request's scoped instance is captured for the container's lifetime, and every later request reads it
through the singleton. The captured instance outlives the scope that should have disposed it, so
request data leaks between requests and disposal never runs at the right time. Register the
singleton with a factory that creates a scope per call, or move the scoped dependency into a scoped
service.
