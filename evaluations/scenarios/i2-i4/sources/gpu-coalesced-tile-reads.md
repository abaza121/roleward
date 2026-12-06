# Synthetic gpu note GPU-02: reading a tile through coalesced loads

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes how a synthetic graphics processor serves one memory instruction issued by a
whole thread group, and what that implies for reading a tile of an operand. It applies across
hardware generations and names no real product, vendor or part number.

## 2. Guidance

A memory instruction is served once for the whole thread group, and the cost of one issued load depends on how many distinct address segments its threads touch rather than on how many threads issue it. Consecutive threads reading consecutive elements fall inside one segment and are served together, and a line that was served once stays cached for the next thread group that asks for it. Because of that, this note's position is that a tile read this way does not need to be copied into shared memory at all: the cooperative copy costs one extra read of the same bytes for every element and adds a barrier, while the cached global reads it replaces cost one segment per contiguous run of threads. The disagreement with the staging note is about repeated use of one element, which this note does not claim to serve from the cache indefinitely.
