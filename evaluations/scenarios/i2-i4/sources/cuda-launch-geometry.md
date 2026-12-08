# Synthetic cuda note CUD-01: launch geometry and thread coordinates

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes how a synthetic data-parallel toolkit derives a thread coordinate from the
launch primitives it hands to a kernel. It applies independently of any toolkit version and names no
real product, driver or hardware.

## 2. Guidance

A thread does not receive its global coordinate; it receives a block index, a thread index and the block dimension the launch was configured with, and it composes the coordinate itself by multiplying the block index by the block dimension and adding the thread index. The composition is per axis, so a kernel that flattens a multi-axis grid into one coordinate must choose the same axis order at the launch site and inside the kernel. A bounds check compares the composed coordinate against the element count rather than against the launch primitives, because the primitives describe the configured grid and the grid is usually rounded up from the data.
