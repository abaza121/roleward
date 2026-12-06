# Synthetic cuda note CUD-02: staging a tile in shared memory

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes why a synthetic toolkit's kernel stages a square tile of an operand in on-chip
shared memory before computing with it. It applies independently of any toolkit version and names no
real product, driver or hardware.

## 2. Guidance

A thread that reads a tile element straight from global memory pays for that element once per use, so a tile of side N costs N reads per thread when every thread multiplies a whole row by a whole column. Staging the tile in shared memory replaces those repeated global reads with one cooperative load per element and a barrier, after which every thread reads the same element from the faster store. The barrier is not optional: without it a thread can reach an element its neighbour has not stored yet and silently compute with whatever value was there, which produces a wrong result for some tile sizes and thread counts and a plausible one for the rest.
