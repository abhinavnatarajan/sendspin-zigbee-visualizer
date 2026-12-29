"""Validate Music Assistant settings and derive rendering parameters."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .lamp import LampVariation


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    description: str
    default: int
    max: int
    min: int = 0


FIELDS = (
    Field(
        "angle",
        "Colour angle variation (±°)",
        "Rotation around the captured colour angle in OKLCH.",
        15,
        180,
    ),
    Field(
        "lightness",
        "Lightness variation (± points)",
        "Tint variation before setting the output brightness.",
        0,
        100,
    ),
    Field(
        "chroma",
        "Chroma variation (±%)",
        "Relative to the starting chroma. Neutral white stays neutral.",
        0,
        100,
    ),
    Field(
        "brightness",
        "Brightness variation (± points)",
        "At 30% with 10 points of variation the range is 20–40% before master scaling.",
        10,
        100,
    ),
    Field(
        "master",
        "Master brightness (%)",
        "Set to 100 to keep the original brightness centre.",
        100,
        100,
    ),
    Field(
        "latency_ms",
        "Light output lead (ms)",
        "Send frames early to compensate for lighting delay. Large values need sufficient Sendspin buffering.",
        20,
        3000,
    ),
)
LIMITS = {f.key: f for f in FIELDS}


type Values = dict[str, int | list[str]]


def _validate(data: object) -> Values:
    if not isinstance(data, dict):
        raise TypeError("Expected an object")
    for key, value in data.items():
        if key == "lights":
            if (
                not isinstance(value, list)
                or any(
                    not isinstance(v, str) or not re.fullmatch(r"light\.[a-z0-9_]+", v)
                    for v in value
                )
                or len(set(value)) != len(value)
            ):
                raise ValueError("Invalid light selection")
            continue
        field = LIMITS.get(key)
        if field is None or type(value) is not int or not field.min <= value <= field.max:
            raise ValueError("Unknown field or invalid integer range")
    return data


class Settings:
    def __init__(self, values: Values | None = None):
        self.values: Values = {f.key: f.default for f in FIELDS}
        self.values["lights"] = []
        self.apply({} if values is None else values)

    def apply(self, changes: Values) -> None:
        values = self.values | _validate(changes)
        self.values = values
        self.lights = tuple(values["lights"])
        self.variation = LampVariation(
            **{k: values[k] for k in ("angle", "lightness", "chroma", "brightness")}
        )
        self.master = values["master"] / 100
        self.lead = values["latency_ms"] * 1000
