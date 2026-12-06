# Synthetic gpu note GPU-01: engagement scheduling on one execution unit

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes how a synthetic graphics processor schedules the instruction groups of many
resident threads onto one execution unit. It applies across hardware generations and names no real
product, vendor or part number.

## 2. Guidance

An execution unit runs a small number of instruction groups at once, and it keeps many more thread groups resident so that one group's memory wait can be covered by another group's arithmetic. When the resident groups of a unit all issue memory instructions before any of them receives data, the unit idles: the condition is a shortage of independent work, not a shortage of threads, and adding threads to a full unit does not remove it. The usual remedy is to raise the work each thread does per memory instruction, so a group issues fewer dependent loads and holds its arithmetic longer.
