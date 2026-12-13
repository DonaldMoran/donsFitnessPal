"""US-unit conversion helpers. Grams are the internal source of truth."""
from __future__ import annotations

# Multiplicative factors to grams for weight units.
UNIT_TO_GRAMS = {
    "g": 1.0,
    "kg": 1000.0,
    "oz": 28.3495,
    "lb": 453.592,
}

UNIT_LABELS = {"g": "grams", "kg": "kg", "oz": "ounces", "lb": "pounds"}


def to_grams(qty: float, unit: str) -> float:
    factor = UNIT_TO_GRAMS.get(unit)
    if factor is None:
        raise ValueError(f"unknown unit: {unit}")
    return qty * factor


def default_meal_for_hour(hour: int) -> str:
    if hour < 10:
        return "breakfast"
    if hour < 15:
        return "lunch"
    if hour < 21:
        return "dinner"
    return "snack"