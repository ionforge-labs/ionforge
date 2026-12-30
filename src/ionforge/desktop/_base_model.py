"""Base class of generated protocol records."""

from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationInfo, field_validator


class EngineModel(BaseModel):
    """Keeps the fields of a reply that it does not know.

    A later protocol minor may add a key to a reply, or a value to an enum
    of a reply: the key parses into ``model_extra`` and the value is kept as
    text. The generated input models override this: they refuse a key they
    do not know, as the engine does, so a misspelt or old name fails before
    it is sent.
    """

    model_config = ConfigDict(extra="allow", allow_inf_nan=False)

    @field_validator("*", mode="after")
    @classmethod
    def _check_protocol_field(cls, value: Any, info: ValidationInfo) -> Any:
        if info.field_name:
            extra = cls.model_fields[info.field_name].json_schema_extra
            if isinstance(extra, dict) and value in extra.get("x-known-tags", []):
                raise ValueError("invalid payload for a known variant")
            if value is None and isinstance(extra, dict) and extra.get("x-omit-only"):
                raise ValueError("omit this field or provide a non-null value")
        return value
