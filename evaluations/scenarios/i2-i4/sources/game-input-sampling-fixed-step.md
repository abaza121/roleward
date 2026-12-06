# Synthetic game note GAM-02: sampling input inside the fixed step

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note states one synthetic studio's rule for where device input is read in a game loop that runs
a fixed simulation step. It applies to synthetic engine version 4 and later and names no real
engine, studio or product.

## 2. Guidance

Input is read once at the start of each fixed step and held in a small state block that the step reads, so every step sees one consistent set of held buttons and one accumulated pointer motion. Sampling inside the step keeps a step's result a function of its inputs, which is what makes a recorded step sequence replay identically, and it removes the possibility of two steps in one frame observing different device states. A press and a release that both arrive between two steps collapse into nothing under this rule, so an edge that a step must not lose is latched into the state block on arrival rather than polled from the device.
