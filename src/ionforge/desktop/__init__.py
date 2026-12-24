"""Drive the IonForge desktop app from Python, without its window.

The desktop app runs as an *engine*: a child process on one library folder
that answers calls over its standard input and output. :class:`Engine` starts
and stops it and exposes the library through ``engine.projects``,
``engine.geometries``, ``engine.models``, ``engine.runs`` and
``engine.particle_lists``::

    from ionforge.desktop import Engine

    with Engine("/path/to/library") as engine:
        project = engine.projects.create(name="Lens study")

The beam of a model is built with :mod:`ionforge.desktop.beam`. The generated
data models of every engine procedure are in :mod:`ionforge.desktop.types`.
This module needs no extra dependencies.
"""

from ._connection import EngineEvent
from ._discovery import ENV_VAR, default_locations, find_engine
from ._engine import SUPPORTED_PROTOCOLS, Engine, EngineInfo
from ._exceptions import (
    BadRequestError,
    ConflictError,
    EngineCallError,
    EngineError,
    EngineExited,
    EngineNotFound,
    EngineTimeout,
    ForbiddenError,
    InternalServerError,
    LibraryBusy,
    NotFoundError,
    ProtocolError,
    ProtocolMismatch,
    RevisionConflict,
    RunFailed,
)
from ._handles import (
    Model,
    ModelWithCounts,
    Run,
    RunDetail,
    RunListEntry,
    RunListItem,
)
from ._resources import (
    Geometries,
    ModelRuns,
    Models,
    Page,
    ParticleLists,
    Projects,
    RunResults,
    Runs,
)
from ._timeouts import DEFAULT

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
    "Geometries",
    "Models",
    "ModelRuns",
    "Runs",
    "RunResults",
    "ParticleLists",
    "Page",
    # Models and runs with methods
    "Model",
    "ModelWithCounts",
    "Run",
    "RunDetail",
    "RunListEntry",
    "RunListItem",
    # Exceptions
    "EngineError",
    "EngineNotFound",
    "EngineExited",
    "LibraryBusy",
    "ProtocolError",
    "ProtocolMismatch",
    "EngineTimeout",
    "RunFailed",
    "EngineCallError",
    "BadRequestError",
    "ForbiddenError",
    "NotFoundError",
    "ConflictError",
    "RevisionConflict",
    "InternalServerError",
]
