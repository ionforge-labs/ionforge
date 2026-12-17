"""Base class of the generated engine models."""

from pydantic import BaseModel, ConfigDict


class EngineModel(BaseModel):
    """Accepts camelCase or snake_case names and keeps fields it does not know.

    A newer engine may add fields to a reply; they parse into ``model_extra``
    instead of failing.
    """

    model_config = ConfigDict(populate_by_name=True, extra="allow")
