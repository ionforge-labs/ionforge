"""Generated data models of the engine protocol.

One model per procedure input and output (``ProjectsCreateInput``,
``RunDetail``, ...), the shared parameter models (``IonOpticsParams``,
``BeamGroups``, ``SolverParams``, ...), and the event payloads. A union of
the protocol is one class per case, named after the union and the case
(``GroupSourceDistribution``, ``GroupSourceParticleList``), plus an alias for
the union (``GroupSource``). Replies parse
with unknown extra fields kept in ``model_extra``.

The classes of the same name in :mod:`ionforge.desktop` (``Model``, ``Run``,
...) are these models plus methods.
"""

from ._generated import *  # noqa: F403
from ._generated import __all__ as __all__
