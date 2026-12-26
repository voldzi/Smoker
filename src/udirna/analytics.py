"""Regrese nad monotónním časem a transparentní kvalita predikce."""

import math
from dataclasses import asdict, dataclass

from .models import Settings

WINDOW_S = 300


@dataclass(frozen=True)
class Trend:
    """Popis jednoho trendového okna, včetně důvodu nedostupnosti."""

    slope_c_min: float | None = None
    fit_now_c: float | None = None
    coverage: float = 0
    span_s: float = 0
    rmse_c: float | None = None
    predicted_c: float | None = None
    time_to_min_min: float | None = None
    unavailable_reason: str | None = None

    def result(self) -> dict:
        """Připraví hodnoty pro API a HA."""
        return asdict(self)


def fit(points: list[tuple[float, float]], now: float, settings: Settings) -> Trend:
    """Vrátí odhad pouze s dostatečným pokrytím, bez velkých mezer a šumu."""
    points = [(when, value) for when, value in points if now - WINDOW_S <= when <= now]
    coverage = min(1.0, len(points) / (WINDOW_S // settings.interval_s + 1))
    span = points[-1][0] - points[0][0] if points else 0
    quality = {"coverage": coverage, "span_s": span}
    if coverage < 0.8 or span < 240:
        return Trend(**quality, unavailable_reason="insufficient_samples")
    gaps = [b[0] - a[0] for a, b in zip(points, points[1:])]
    if max([now - points[-1][0], *gaps]) > settings.stale_s:
        return Trend(**quality, unavailable_reason="sample_gap")
    xs = [(when - now) / 60 for when, _ in points]
    ys = [value for _, value in points]
    x_mean, y_mean = sum(xs) / len(xs), sum(ys) / len(ys)
    slope = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys)) / sum((x - x_mean) ** 2 for x in xs)
    current = y_mean - slope * x_mean
    rmse = math.sqrt(sum((y - current - slope * x) ** 2 for x, y in zip(xs, ys)) / len(xs))
    if rmse > settings.max_rmse_c:
        return Trend(**quality, rmse_c=rmse, unavailable_reason="noisy_fit")
    descending = slope <= settings.slope_threshold_c_min
    return Trend(**quality, slope_c_min=slope, fit_now_c=current, rmse_c=rmse,
                 predicted_c=current + slope * settings.horizon_min if descending else None,
                 time_to_min_min=(current - settings.minimum_c) / -slope
                 if descending and current > settings.minimum_c else None)
