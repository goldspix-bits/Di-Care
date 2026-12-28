"""The figures of one centre as plain data, so that they can be stored."""

import json
from collections import Counter
from dataclasses import fields
from functools import cache
from typing import Any, TypeVar, cast, get_args, get_type_hints

from pydantic import BaseModel, TypeAdapter

from app.network.capacity import Capacity

T = TypeVar("T")
# These have two words as a key, which JSON does not know.
_PAIRS = ("money", "used", "causes")
_CAPACITY: TypeAdapter[Capacity] = TypeAdapter(Capacity)
_PERSONS = ("people", "people_missed")


# The same for every centre, and slow to find out.
@cache
def _hints(kind: Any) -> dict[str, Any]:
    return get_type_hints(kind)


@cache
def _fields(kind: Any) -> Any:
    return fields(kind)


def pack(one: Any) -> dict[str, Any]:
    if isinstance(one, Capacity):
        found: dict[str, Any] = _CAPACITY.dump_python(one, mode="json")
        return found
    found = {}
    for name, value in vars(one).items():
        if name in _PERSONS:
            if value:
                raise ValueError("A patient is never part of a stored figure")
        elif name in _PAIRS:
            found[name] = [[*key, str(amount)] for key, amount in value.items()]
        else:
            found[name] = value if isinstance(value, int) else str(value)
    return found


def unpack(kind: type[T], stored: dict[str, Any]) -> T:
    if kind is Capacity:
        return cast(T, _CAPACITY.validate_python(stored))
    one = kind()
    for field in _fields(cast(Any, kind)):
        if field.name in _PERSONS:
            continue
        value, kept = stored[field.name], getattr(one, field.name)
        if field.name in _PAIRS:
            number = int if isinstance(kept, Counter) else kept.default_factory
            for first, second, amount in value:
                kept[first, second] = number(amount)
        else:
            setattr(one, field.name, type(kept)(value))
    return one


def store(part: Any) -> dict[str, Any]:
    """The part of one centre for one page, as JSON knows it."""
    return {name: _plain(value) for name, value in vars(part).items()}


def _plain(value: Any) -> Any:
    if isinstance(value, list):
        return [_plain(one) for one in value]
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return pack(value)


def load(kind: type[T], stored: dict[str, Any]) -> T:
    return kind(
        **{
            name: _typed(hint, stored[name])
            for name, hint in _hints(cast(Any, kind)).items()
        }
    )


def _typed(hint: Any, value: Any) -> Any:
    if isinstance(value, list):
        (each,) = get_args(hint)
        return [_typed(each, one) for one in value]
    if issubclass(hint, BaseModel):
        return hint.model_validate_json(json.dumps(value))
    return unpack(hint, value)
