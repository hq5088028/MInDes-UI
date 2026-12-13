"""Numerical core for two-phase common tangents in a binary system."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

import numpy as np
import pandas as pd


ArrayFunction = Callable[[np.ndarray], np.ndarray]


def load_binary_csv(path: str | Path) -> pd.DataFrame:
    """Load, normalize, and validate a binary ``x1, G`` data table."""
    frame = pd.read_csv(path)
    lookup = {str(column).strip().lstrip("\ufeff").lower(): column for column in frame}
    missing = [name for name in ("x1", "g") if name not in lookup]
    if missing:
        raise ValueError(
            f"CSV is missing required columns {missing}. Found columns: {list(frame.columns)}"
        )
    return validate_binary_frame(
        pd.DataFrame(
            {
                "x1": frame[lookup["x1"]],
                "G": frame[lookup["g"]],
            }
        )
    )


def validate_binary_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Normalize and validate an already mapped binary common-tangent table."""
    if not {"x1", "G"}.issubset(frame.columns):
        raise ValueError("Data must contain x1 and G columns.")
    result = pd.DataFrame(
        {
            "x1": pd.to_numeric(frame["x1"], errors="coerce"),
            "G": pd.to_numeric(frame["G"], errors="coerce"),
        }
    )
    invalid = result.isna().any(axis=1) | ~np.isfinite(result).all(axis=1)
    if invalid.any():
        rows = ", ".join(str(index + 2) for index in np.flatnonzero(invalid))
        raise ValueError(
            f"CSV contains invalid or non-finite x1/G values on row(s): {rows}."
        )
    if len(result) < 2 or result["x1"].nunique() < 2:
        raise ValueError("CSV must contain at least two finite, distinct x1 values.")
    if not result["x1"].between(0.0, 1.0).all():
        raise ValueError("Composition x1 values must be between 0 and 1.")
    return result.sort_values("x1", kind="stable").reset_index(drop=True)


class LinearInterpolator1D:
    """Linear interpolation over finite points, averaging duplicate x values."""

    def __init__(self, x: Iterable[float], values: Iterable[float]):
        frame = pd.DataFrame(
            {
                "x": np.asarray(list(x), dtype=float),
                "value": np.asarray(list(values), dtype=float),
            }
        )
        frame = frame.replace([np.inf, -np.inf], np.nan).dropna()
        grouped = frame.groupby("x", sort=True, as_index=False)["value"].mean()
        if len(grouped) < 2:
            raise ValueError("At least two finite, distinct composition points are required.")
        self.x = grouped["x"].to_numpy(float)
        self.values = grouped["value"].to_numpy(float)

    def __call__(self, x: float | np.ndarray) -> np.ndarray:
        query = np.asarray(x, dtype=float)
        return np.interp(
            query, self.x, self.values, left=float("nan"), right=float("nan")
        )


@dataclass(frozen=True)
class TangentSegment:
    x_alpha: float
    g_alpha: float
    x_beta: float
    g_beta: float

    @property
    def slope(self) -> float:
        return (self.g_beta - self.g_alpha) / (self.x_beta - self.x_alpha)

    @property
    def lower_x(self) -> float:
        return min(self.x_alpha, self.x_beta)

    @property
    def upper_x(self) -> float:
        return max(self.x_alpha, self.x_beta)


@dataclass(frozen=True)
class BinaryTangentResult:
    grid: np.ndarray
    phase_a_values: np.ndarray
    phase_b_values: np.ndarray
    tangents: tuple[TangentSegment, ...]
    grid_n: int
    grid_resolution: float


def _evaluate(function: ArrayFunction, grid: np.ndarray) -> np.ndarray:
    values = np.asarray(function(grid), dtype=float)
    if values.ndim == 0:
        values = np.full_like(grid, float(values))
    try:
        return np.broadcast_to(values, grid.shape).astype(float, copy=False)
    except ValueError as exc:
        raise ValueError("A free-energy function returned an incompatible shape.") from exc


def _cross(
    first: tuple[float, float, int, float],
    second: tuple[float, float, int, float],
    third: tuple[float, float, int, float],
) -> float:
    return (second[0] - first[0]) * (third[1] - first[1]) - (
        second[1] - first[1]
    ) * (third[0] - first[0])


def compute_common_tangents(
    phase_a: ArrayFunction, phase_b: ArrayFunction, n: int = 400
) -> BinaryTangentResult:
    """Find sampled cross-phase segments on the lower convex envelope."""
    if n < 2:
        raise ValueError("Grid resolution must be at least 2.")
    grid = np.linspace(0.0, 1.0, n + 1)
    values_a = _evaluate(phase_a, grid)
    values_b = _evaluate(phase_b, grid)
    finite_a = np.isfinite(values_a)
    finite_b = np.isfinite(values_b)
    if finite_a.sum() < 2 or finite_b.sum() < 2:
        raise ValueError(
            "Each free-energy function must return at least two finite grid values."
        )

    finite_values = np.concatenate([values_a[finite_a], values_b[finite_b]])
    energy_min = float(finite_values.min())
    energy_span = float(np.ptp(finite_values))
    if energy_span <= 0.0:
        energy_span = 1.0

    points: list[tuple[float, float, int, float]] = []
    for x_value, ga, gb in zip(grid, values_a, values_b):
        candidates = []
        if np.isfinite(ga):
            candidates.append((float(ga), 0))
        if np.isfinite(gb):
            candidates.append((float(gb), 1))
        if not candidates:
            continue
        gibbs, phase = min(candidates)
        points.append(
            (
                float(x_value),
                (gibbs - energy_min) / energy_span,
                phase,
                gibbs,
            )
        )
    if len(points) < 2:
        raise ValueError("The phase domains do not provide enough finite grid points.")

    lower_hull: list[tuple[float, float, int, float]] = []
    for point in points:
        while len(lower_hull) >= 2 and _cross(lower_hull[-2], lower_hull[-1], point) <= 1e-13:
            lower_hull.pop()
        lower_hull.append(point)

    tangents: list[TangentSegment] = []
    for left, right in zip(lower_hull, lower_hull[1:]):
        if left[2] == right[2]:
            continue
        alpha, beta = (left, right) if left[2] == 0 else (right, left)
        tangents.append(
            TangentSegment(
                x_alpha=alpha[0],
                g_alpha=alpha[3],
                x_beta=beta[0],
                g_beta=beta[3],
            )
        )

    return BinaryTangentResult(
        grid=grid,
        phase_a_values=values_a,
        phase_b_values=values_b,
        tangents=tuple(tangents),
        grid_n=n,
        grid_resolution=1.0 / n,
    )


def phase_fraction(
    x_total: float, tangents: Iterable[TangentSegment]
) -> tuple[TangentSegment, float, float] | None:
    """Return the containing tie segment and alpha/beta lever-rule fractions."""
    candidates = [
        tangent
        for tangent in tangents
        if tangent.lower_x - 1e-12 <= x_total <= tangent.upper_x + 1e-12
    ]
    if not candidates:
        return None
    tangent = min(
        candidates,
        key=lambda item: abs(x_total - 0.5 * (item.lower_x + item.upper_x)),
    )
    denominator = tangent.x_alpha - tangent.x_beta
    if abs(denominator) <= 1e-15:
        return None
    fraction_alpha = (x_total - tangent.x_beta) / denominator
    fraction_alpha = float(np.clip(fraction_alpha, 0.0, 1.0))
    return tangent, fraction_alpha, 1.0 - fraction_alpha
