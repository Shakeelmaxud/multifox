"""Request bodies for the RPA template API.

Step-level validation lives in
:mod:`src.services.automation.templates` (strict: unknown step types,
unknown fields and bad parameters are rejected); these models only guard
the top-level shape of the request.
"""

from pydantic import BaseModel, ConfigDict, Field


class TemplateCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="Template name; also used as its file name")
    description: str = Field(default="", max_length=500)
    steps: list[dict] = Field(description="Ordered steps; each has a 'type' and that type's fields")


class TemplateRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: str = Field(description="Name of the running profile to run against")
