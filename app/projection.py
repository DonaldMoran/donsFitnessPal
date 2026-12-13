"""Weight-projection planner.

Uses Mifflin-St Jeor for BMR and a simple dynamic model for the trajectory:
maintenance expenditure scales with body mass, so a fixed daily deficit
produces fast early loss that decays as weight drops — the honest shape of
real-world weight change, not a straight 3,500-kcal-per-pound line.
"""
from __future__ import annotations

from datetime import date, timedelta

LB_PER_KG = 1 / 0.453592
CM_PER_IN = 2.54
KCAL_PER_LB = 3500.0

# Simple activity multipliers on BMR.
ACTIVITY_LEVELS = [
    ("Sedentary (desk job, little exercise)", 1.2),
    ("Lightly active (some walking/exercise)", 1.375),
    ("Moderately active (exercise 3-5x/week)", 1.55),
    ("Very active (hard exercise daily)", 1.725),
]

HORIZONS = [(30, "1 month"), (90, "3 months"), (180, "6 months"),
            (365, "1 year")]


def bmr_mifflin(sex: str | None, weight_lb: float, height_in: float | None,
                age: int) -> float:
    """Mifflin-St Jeor BMR in kcal/day. Height only matters when known."""
    kg = weight_lb * 0.453592
    base = 10 * kg - 5 * age
    if height_in:
        base += 6.25 * (height_in * CM_PER_IN)
    if sex == "f":
        return base - 161
    return base + 5  # 'm' or unknown — unknown defaults to the male formula


def tdee(sex: str | None, weight_lb: float, height_in: float | None,
         age: int, activity: float) -> float:
    return bmr_mifflin(sex, weight_lb, height_in, age) * activity


def project(w0: float, tdee_kcal: float, daily_delta: float,
            days: int = 365) -> list[tuple[int, float]]:
    """Simulate weight day by day. Returns [(day, weight_lb), ...].

    daily_delta is the planned daily calorie deficit (positive = eat less).
    Expenditure scales with mass, so loss decays as weight drops and the
    trajectory bends toward a natural plateau instead of a straight line.
    """
    w = w0
    out = [(0, w)]
    for day in range(1, days + 1):
        expenditure = tdee_kcal * (w / w0) if w0 > 0 else tdee_kcal
        balance = (tdee_kcal - daily_delta) - expenditure
        w += balance / KCAL_PER_LB
        out.append((day, w))
    return out


def weight_at(series: list[tuple[int, float]], day: int) -> float:
    return series[min(day, len(series) - 1)][1]


def first_day_reaching(series: list[tuple[int, float]], target: float,
                       losing: bool) -> int | None:
    """First simulated day whose weight crosses the target, or None."""
    for day, w in series:
        if (losing and w <= target) or ((not losing) and w >= target):
            return day
    return None


def suggest_delta(w0: float, tdee_kcal: float, target: float,
                  days: int) -> tuple[float, float]:
    """Daily deficit (and resulting intake) that hits target in `days`.

    Bisection on the dynamic model — weight at day N is monotonic in the
    deficit. Returns (delta, intake); intake may be clamped to a sensible
    floor by the caller, in which case the date simply won't be met.
    """
    losing = target < w0
    lo, hi = 0.0, max(tdee_kcal - 1200.0, 0.0)  # never suggest < 1200 kcal/day

    def weight_in(days_: int, delta: float) -> float:
        return weight_at(project(w0, tdee_kcal, delta, days_), days_)

    if (losing and weight_in(days, hi) > target) or \
       ((not losing) and weight_in(days, lo) < target):
        # Unreachable at this pace within the horizon.
        return hi, tdee_kcal - hi
    for _ in range(40):
        mid = (lo + hi) / 2
        w = weight_in(days, mid)
        if (losing and w > target) or ((not losing) and w < target):
            lo = mid
        else:
            hi = mid
    delta = hi
    return delta, tdee_kcal - delta


def format_date(days_from_today: int) -> str:
    return (date.today() + timedelta(days=days_from_today)).strftime("%b %d, %Y")