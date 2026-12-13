"""MET values for common exercises (Compendium of Physical Activities).

kcal burned = MET x body-weight-kg x hours. Estimates only — the user can
always edit the number before logging.
"""
from __future__ import annotations

# (display name, MET). Ordered roughly by intensity within activity families.
EXERCISE_METS: list[tuple[str, float]] = [
    ("Walking, leisurely (2 mph)", 2.5),
    ("Walking, moderate (3.5 mph)", 4.3),
    ("Walking, brisk (4.5 mph)", 6.0),
    ("Dog walking", 3.0),
    ("Running, 5 mph (12 min/mile)", 8.3),
    ("Running, 6 mph (10 min/mile)", 9.8),
    ("Running, 7 mph (8.5 min/mile)", 11.0),
    ("Cycling, leisure (10-11 mph)", 6.0),
    ("Cycling, moderate (12-14 mph)", 8.0),
    ("Cycling, vigorous (14-16 mph)", 10.0),
    ("Stationary bike, moderate", 6.8),
    ("Stationary bike, vigorous", 10.5),
    ("Elliptical, moderate", 5.0),
    ("Rowing machine, moderate", 7.0),
    ("Stair climbing", 8.8),
    ("Jump rope, moderate", 11.8),
    ("Swimming, moderate laps", 5.8),
    ("Swimming, vigorous laps", 8.3),
    ("Weight training, moderate", 3.5),
    ("Weight training, vigorous", 6.0),
    ("Yoga", 2.5),
    ("Pilates", 3.0),
    ("Stretching / mobility", 2.3),
    ("Dancing", 4.8),
    ("Hiking", 6.0),
    ("Basketball, game", 8.0),
    ("Soccer, casual", 7.0),
    ("Tennis, singles", 8.0),
    ("Baseball, casual", 4.5),
    ("Golf, walking with clubs", 4.8),
    ("Housework / cleaning", 3.0),
    ("Mowing the lawn", 4.5),
    ("Shoveling (snow/dirt)", 6.0),
]

MET_BY_NAME = {name: met for name, met in EXERCISE_METS}

LB_TO_KG = 0.453592


def exercise_kcal(met: float, weight_lb: float, minutes: float) -> float:
    """Calories burned, rounded to whole calories."""
    return round(met * (weight_lb * LB_TO_KG) * (minutes / 60.0))