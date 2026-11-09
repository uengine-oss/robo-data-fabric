"""Bounded read-only data-object metadata resolution contracts."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class ObjectReferenceRequest(BaseModel):
    key: str = Field(..., min_length=1, max_length=512)
    raw_reference: str = Field(..., min_length=1, max_length=512)
    schema_name: str = Field(default="", max_length=256)
    object_name: str = Field(..., min_length=1, max_length=256)
    database_link: str = Field(default="", max_length=256)
    case_sensitive_identifiers: bool = False
    qualified_columns: list[str] = Field(default_factory=list, max_length=1000)


class ObjectResolutionRequest(BaseModel):
    references: list[ObjectReferenceRequest] = Field(..., min_length=1, max_length=1000)
    sample_limit: int = Field(default=5, ge=0, le=50)
    concurrency: int = Field(default=5, ge=1, le=32)

    @model_validator(mode="after")
    def unique_keys(self) -> "ObjectResolutionRequest":
        keys = [reference.key for reference in self.references]
        if len(keys) != len(set(keys)):
            raise ValueError("reference keys must be unique")
        return self


class ObjectResolutionItem(BaseModel):
    key: str
    status: Literal["confirmed", "unresolved"]
    reason: str
    datasource: str
    schema_name: str = ""
    object_name: str
    physical_name: str = ""
    columns: list[dict[str, Any]] = Field(default_factory=list)
    sample_rows: list[dict[str, Any]] = Field(default_factory=list)


class ObjectResolutionResponse(BaseModel):
    datasource: str
    results: list[ObjectResolutionItem]
    metrics: dict[str, int | float]
