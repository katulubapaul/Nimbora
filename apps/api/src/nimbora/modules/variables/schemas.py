from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from nimbora.core.env_names import (
    MAX_VALUE_BYTES,
    name_problem,
)


def check_name(name: str) -> str:
    problem = name_problem(name)
    if problem:
        raise ValueError(problem)
    return name


VariableName = Annotated[str, AfterValidator(check_name)]


def _value(v: str) -> str:
    if len(v.encode()) > MAX_VALUE_BYTES:
        raise ValueError("Values can be at most 32 KiB.")
    if "\x00" in v:
        raise ValueError("Values cannot contain NUL characters.")
    return v


class VariableIn(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    value: Annotated[str, StringConstraints(max_length=MAX_VALUE_BYTES), AfterValidator(_value)]
    secret: bool = False


class VariableOut(BaseModel):
    name: str
    secret: bool
    value: str | None  # always None for secrets: they are write-only
    updated_at: datetime


class VariablesOut(BaseModel):
    variables: list[VariableOut]
    secrets_enabled: bool
    needed: list[str]  # names the app's confirmed settings expect but that are not set
