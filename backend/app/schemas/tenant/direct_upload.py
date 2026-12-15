"""No object path, actor or client-provided location at the confirmation boundary."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class DirectFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str = Field(min_length=1, max_length=255, pattern=r"^[^/\\\x00-\x1f]+$")
    size: int = Field(gt=0, le=1024**3, strict=True)
    mime_type: str = Field(max_length=100, pattern=r"^[a-z0-9.+_-]+/[a-z0-9.+_-]+$")
    etag: str = Field(pattern=r"^[A-Za-z0-9_-]{28}$")


class DirectInit(DirectFile):
    tenant_id: int | None = Field(default=None, ge=0)
    visibility: Literal["private", "public"] | None = None
    business_type: str | None = Field(default=None, max_length=50)
    business_id: int | None = Field(default=None, ge=0)


class DirectRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    upload_id: str = Field(pattern=r"^[0-9a-f]{32}$")
