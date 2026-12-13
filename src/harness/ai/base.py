"""The base class shared by all messages, events and tool descriptions."""

from pydantic import BaseModel, ConfigDict


class DataModel(BaseModel):
    """Base for plain data that can be saved or sent as JSON.

    Unknown fields are rejected so typos fail loudly. Fields cannot be reassigned,
    because history should only grow, never change.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
