"""One-variable polynomial fitting for binary Gibbs-energy data."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class BinaryFitResult:
    degree: int
    coeffs: np.ndarray
    rmse: float
    max_abs_err: float
    r2: float
    n_points: int
    n_params: int

    def formula_string(self, precision: int = 6) -> str:
        parts = []
        for exponent, coefficient in enumerate(self.coeffs):
            variable = "1" if exponent == 0 else "x1" if exponent == 1 else f"x1^{exponent}"
            parts.append(f"({coefficient:+.{precision}e}) * {variable}")
        return "G = " + "\n    + ".join(parts)


def load_csv(path: str | Path) -> pd.DataFrame:
    """Load, normalize, and validate a binary ``x1, G`` CSV file."""
    frame = pd.read_csv(path)
    lookup = {str(column).strip().lstrip("\ufeff").lower(): column for column in frame}
    missing = [name for name in ("x1", "g") if name not in lookup]
    if missing:
        raise ValueError(
            f"CSV is missing required columns {missing}. Found columns: {list(frame.columns)}"
        )
    return validate_frame(
        pd.DataFrame(
            {
                "x1": frame[lookup["x1"]],
                "G": frame[lookup["g"]],
            }
        )
    )


def validate_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Normalize and validate an already mapped binary data table."""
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


def fit(frame: pd.DataFrame, degree: int) -> BinaryFitResult:
    """Fit ``G = sum(c_i * x1**i)`` using ordinary least squares."""
    if not isinstance(degree, int) or degree < 0:
        raise ValueError("Polynomial degree must be a non-negative integer.")
    if not {"x1", "G"}.issubset(frame.columns):
        raise ValueError("Data must contain x1 and G columns.")
    x1 = frame["x1"].to_numpy(dtype=float)
    values = frame["G"].to_numpy(dtype=float)
    if not np.isfinite(x1).all() or not np.isfinite(values).all():
        raise ValueError("Fit data must contain only finite values.")
    n_params = degree + 1
    if len(frame) < n_params:
        raise ValueError(
            f"Not enough data points ({len(frame)}) for {n_params} parameters."
        )
    design = np.vander(x1, N=n_params, increasing=True)
    if np.linalg.matrix_rank(design) < n_params:
        raise ValueError("Data compositions do not span the requested polynomial basis.")
    coeffs, *_ = np.linalg.lstsq(design, values, rcond=None)
    fitted = design @ coeffs
    residual = values - fitted
    rmse = float(np.sqrt(np.mean(residual**2)))
    max_abs_err = float(np.max(np.abs(residual)))
    ss_res = float(np.sum(residual**2))
    ss_tot = float(np.sum((values - values.mean()) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0.0 else float("nan")
    return BinaryFitResult(
        degree=degree,
        coeffs=coeffs,
        rmse=rmse,
        max_abs_err=max_abs_err,
        r2=r2,
        n_points=len(frame),
        n_params=n_params,
    )


def predict(result: BinaryFitResult, x1: np.ndarray | float) -> np.ndarray:
    """Evaluate a fitted polynomial while preserving the input shape."""
    query = np.asarray(x1, dtype=float)
    flat = query.ravel()
    design = np.vander(flat, N=result.n_params, increasing=True)
    return (design @ result.coeffs).reshape(query.shape)


def coeff_table(result: BinaryFitResult) -> pd.DataFrame:
    """Return the coefficients in ascending exponent order."""
    return pd.DataFrame(
        {
            "i (x1)": np.arange(result.n_params, dtype=int),
            "coefficient": result.coeffs,
        }
    )
