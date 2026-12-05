"""The source library: structural checks over frozen packs, passages and citations.

LKRES §4 makes a lesson read one frozen selection of source snapshots rather than a mutable URL,
and LKRES §7 makes every committed citation resolve against exactly that selection before a
grounded answer is committed. `citations` owns the structural half of that check at I0: a citation
names its pack version, a passage exists in the citation set, the passage belongs to a selected
snapshot, its offsets address the stored text and quote exactly that slice, and the claim span lands
inside the answer.

Like `roleward.engine.contracts` and `roleward.engine.runtime`, this package exports no names
directly: import the module that owns the behaviour. An eager re-export here would create a second
public surface to keep in step as the library grows (retrieval and coverage belong to L1-02/L2), and
the package marker is docstring-ready for that without moving any symbol a caller already imports.
"""
