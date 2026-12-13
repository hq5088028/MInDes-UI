"""String-sanitization utilities for Excel-export compatibility."""

from __future__ import annotations

import re

import numpy as np
from vtkmodules.util.numpy_support import vtk_to_numpy


def clean_excel_string(val):
    if isinstance(val, str):
        return re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]", "", val)
    return val


def finite_vtk_range(array) -> tuple[float, float] | None:
    """Return a finite, non-degenerate range without changing the VTK array."""
    if array is None or array.GetNumberOfValues() == 0:
        return None
    values = np.asarray(vtk_to_numpy(array), dtype=float).reshape(-1)
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return None
    lower = float(finite.min())
    upper = float(finite.max())
    if lower == upper:
        padding = max(abs(lower) * 1e-9, 1e-12)
        lower -= padding
        upper += padding
    return lower, upper


def sanitized_vtk_array(array, name: str, *, replacement: float = np.nan):
    """Return a render-only copy with nonfinite values replaced, or the source."""
    values = np.asarray(vtk_to_numpy(array))
    if not np.issubdtype(values.dtype, np.floating) or np.isfinite(values).all():
        return array
    sanitized = array.NewInstance()
    sanitized.DeepCopy(array)
    sanitized.SetName(name)
    sanitized_values = np.asarray(vtk_to_numpy(sanitized))
    sanitized_values[~np.isfinite(sanitized_values)] = replacement
    return sanitized
