"""Drive the IonForge desktop app from Python, without its window.

The desktop app runs as an *engine*: a child process on one library folder
that answers calls over its standard input and output. :class:`Engine` starts
and stops it and exposes the library through ``engine.projects``,
``engine.models``, ``engine.runs`` and
``engine.particle_lists``::

    from ionforge.desktop import Engine

    with Engine("/path/to/library") as engine:
        project = engine.projects.create(name="Lens study")

Every value is SI: metres, radians, volts, electronvolts, seconds. The
constants ``mm``, ``um``, ``deg`` and ``mrad`` make a value readable
(``5 * mm``). The beam of a model is built with :mod:`ionforge.desktop.beam`.
The generated data models of every engine procedure are in
:mod:`ionforge.desktop.types`. This module needs no extra dependencies.

This version speaks engine protocol 2.2: it needs IonForge desktop
0.2.0-pre.15 or later.
"""

from ._connection import EngineEvent
from ._discovery import ENV_VAR, default_locations, find_engine
from ._engine import SUPPORTED_PROTOCOLS, Engine, EngineInfo
from ._exceptions import (
    ConflictError,
    EngineCallError,
    EngineError,
    EngineExited,
    EngineNotFound,
    EngineTimeout,
    ForbiddenError,
    InternalError,
    InvalidError,
    LibraryBusy,
    NotFoundError,
    ProtocolError,
    ProtocolMismatch,
    ResultDeleted,
    ResultMissing,
    ResultNotRequested,
    RevisionConflict,
    RunFailed,
    UnusableResult,
)
from ._handles import (
    USABLE_STATES,
    Model,
    ModelWithCounts,
    Result,
    Run,
    RunDetail,
    RunListEntry,
)
from ._resources import (
    Models,
    Page,
    ParticleLists,
    Projects,
    Runs,
)
from ._timeouts import DEFAULT
from .units import deg, mm, mrad, um

__all__ = [
    # Engine
    "Engine",
    "EngineInfo",
    "EngineEvent",
    "SUPPORTED_PROTOCOLS",
    "DEFAULT",
    "ENV_VAR",
    "find_engine",
    "default_locations",
    # Resources
    "Projects",
    "Models",
    "Runs",
    "ParticleLists",
    "Page",
    # Models, runs and results with methods
    "Model",
    "ModelWithCounts",
    "Run",
    "RunDetail",
    "RunListEntry",
    "Result",
    "USABLE_STATES",
    # Unit constants
    "mm",
    "um",
    "deg",
    "mrad",
    # Exceptions
    "EngineError",
    "EngineNotFound",
    "EngineExited",
    "LibraryBusy",
    "ProtocolError",
    "ProtocolMismatch",
    "EngineTimeout",
    "RunFailed",
    "UnusableResult",
    "EngineCallError",
    "InvalidError",
    "NotFoundError",
    "ConflictError",
    "ForbiddenError",
    "InternalError",
    "RevisionConflict",
    "ResultNotRequested",
    "ResultDeleted",
    "ResultMissing",
]
