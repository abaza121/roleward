# Synthetic game note GAM-01: the fixed step accumulator

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes how one synthetic game loop turns an irregular frame interval into whole
simulation steps. It applies independently of any engine version and names no real engine, studio or
product.

## 2. Guidance

The loop adds the measured frame interval to an accumulator, runs one simulation step for each whole step interval the accumulator holds, and keeps the remainder for the next frame. The accumulator is what keeps simulation behaviour identical on a machine that renders twice as often, because the number of steps per second depends on the elapsed time and not on the frame count. A frame that took far longer than usual, because the process was descheduled or the window was dragged, would otherwise run a burst of steps that costs more than the frame it is catching up on, so the loop clamps the interval it adds to a documented maximum and discards the excess rather than carrying it forward.
