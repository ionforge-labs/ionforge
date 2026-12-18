"""Base class of the generated engine models."""

from pydantic import BaseModel, ConfigDict


class EngineModel(BaseModel):
    """Accepts camelCase or snake_case names and keeps fields it does not know.

    A newer engine may add fields to a reply; they parse into ``model_extra``
    instead of failing. The parameter models (``BeamParams``, ``SolverParams``,
    ...) override this and refuse a field they do not know, as the engine does,
    so a misspelt or renamed parameter fails before it is sent.
    """

    model_config = ConfigDict(populate_by_name=True, extra="allow")
