# Synthetic cuda note CUD-04: flattened launches in toolkit 5.0

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note preserves the superseded launch behaviour of a synthetic compute toolkit at version 5.0
so a version-sensitive comparison stays possible. Version 6.0 replaces it.

## 2. Guidance

In the superseded synthetic compute toolkit 5.0, every kernel received the block index, the block dimension and the thread index, and composed its own global coordinate. The launcher rounded the grid up to a whole number of blocks, so the final block was routinely only partly inside the element count and each kernel carried its own comparison against that count. Version 6.0 removed both habits by composing the coordinate on the host and refusing a grid the data does not fill exactly, and a version 5.0 kernel body must not be combined with a version 6.0 launch helper.
