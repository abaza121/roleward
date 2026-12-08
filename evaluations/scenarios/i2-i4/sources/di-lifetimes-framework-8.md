# Synthetic dependency-injection note DI-01: lifetimes in framework 8.0

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes the three service lifetimes of a synthetic dependency-injection framework at
version 8.0. No real framework or package is named.

## 2. Guidance

In the synthetic dependency-injection framework 8.0, AddSingleton resolves one instance for the
container's lifetime, AddScoped resolves one instance per request scope, and AddTransient resolves a
new instance for every resolution. A scope is created once per request and disposed at the end of
that request, so a scoped service may hold request data. A transient service may be created many
times inside one request and is never shared between two requests.
