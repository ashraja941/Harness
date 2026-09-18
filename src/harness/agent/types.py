from pydantic import BaseModel, ConfigDict
# Pydantic needs PEP 695 named recursive aliases for JSON-like values.

type JSONPrimitive = str | int | float | bool | None
type JSONValue = JSONPrimitive | list[JSONValue] | dict[str, JSONValue]
type JSONObject = dict[str, JSONValue]


# Pydantic Baseclass to inherit from
class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
