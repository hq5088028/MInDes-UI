"""Dataset loading helpers shared by the result viewer and the VTS plotter.

Two output layouts are supported:

* ``.vts``: one file per time step, usually grouped in a result folder.
* ``.xdmf``: an XML descriptor.  Besides single grids it may contain a
  *temporal collection* whose time steps share one HDF5 heavy-data file
  (``.h5``/``.hdf5``).  Such a file is opened as a whole time series.

XDMF support comes from VTK itself (``vtkXdmfReader``), which resolves the
HDF5 references internally.  No additional HDF5 Python binding is required.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from functools import lru_cache

import vtk
from defusedxml import ElementTree as DefusedElementTree
from defusedxml.common import DefusedXmlException
from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy

#: Extensions the application treats as a renderable dataset file.
DATA_FILE_EXTENSIONS: tuple[str, ...] = (".vts", ".xdmf", ".xdmf2", ".xmf")

#: Extensions that describe a dataset through external heavy data.
#: ``.xdmf2`` is produced by some solvers; the content is ordinary XDMF XML
#: and is handled exactly like ``.xdmf``.
XDMF_EXTENSIONS: tuple[str, ...] = (".xdmf", ".xdmf2", ".xmf")

#: Heavy data files that are only usable through a matching XDMF descriptor.
HDF5_EXTENSIONS: tuple[str, ...] = (".h5", ".hdf5")


@dataclass(frozen=True)
class DatasetFrame:
    """One renderable frame of a result series.

    ``step_index`` is set for time steps stored inside a single temporal XDMF
    file; ``time_value`` carries the physical time of that step if declared.
    """

    path: str
    step_index: int | None = None
    time_value: float | None = None

    @property
    def label(self) -> str:
        name = os.path.basename(self.path)
        if self.step_index is None:
            return name
        if self.time_value is None:
            return f"{name} · #{self.step_index}"
        return f"{name} · #{self.step_index} (t={self.time_value:g})"


def file_extension(path: str) -> str:
    """Return the lower-case extension (including the dot) of ``path``."""
    return os.path.splitext(path)[1].lower()


def is_data_file(path: str) -> bool:
    """Return ``True`` when ``path`` is a dataset file the viewer can render."""
    return file_extension(path) in DATA_FILE_EXTENSIONS


def is_hdf5_file(path: str) -> bool:
    """Return ``True`` when ``path`` looks like an HDF5 heavy-data file."""
    return file_extension(path) in HDF5_EXTENSIONS


def find_xdmf_for_hdf5(h5_path: str) -> str | None:
    """Return the XDMF descriptor that belongs to ``h5_path``, if it exists.

    Solvers write ``name.xdmf`` next to ``name.h5``; the XDMF file is the
    actual entry point for rendering, so ``.h5`` selections are redirected.
    """
    base, ext = os.path.splitext(h5_path)
    if ext.lower() not in HDF5_EXTENSIONS:
        return None
    for candidate_ext in XDMF_EXTENSIONS:
        candidate = base + candidate_ext
        if os.path.isfile(candidate):
            return candidate
    return None


def resolve_dataset_path(path: str) -> str | None:
    """Return the renderable entry point for ``path``.

    ``.h5``/``.hdf5`` files are redirected to the sibling XDMF descriptor that
    references them.  Returns ``None`` when no renderable file can be found.
    """
    if is_hdf5_file(path):
        return find_xdmf_for_hdf5(path)
    if is_data_file(path):
        return path
    return None


def read_series_frames(path: str) -> list[DatasetFrame]:
    """Build the frame list for one selected result file.

    A temporal XDMF file expands into one frame per time step; every other
    file (including ``.vts``) yields a single frame.
    """
    resolved = resolve_dataset_path(path)
    if resolved is None:
        return []
    series = open_xdmf_series(resolved)
    if series is not None:
        return list(series.frames)
    return [DatasetFrame(resolved)]


def load_frame(frame: DatasetFrame) -> vtk.vtkDataSet | None:
    """Load a single frame, resolving time steps inside temporal XDMF files."""
    if frame.step_index is None:
        return load_dataset(frame.path)
    series = open_xdmf_series(frame.path)
    if series is None:
        return load_dataset(frame.path)
    return series.dataset(frame.step_index)


def read_xdmf_time_steps(path: str) -> list[float | None]:
    """Return the declared time values of a temporal XDMF collection.

    An empty list means the file is not a temporal collection.
    """
    root = _xdmf_root(path)
    if root is None:
        return []
    collection = _find_temporal_collection(root)
    if collection is None:
        return []
    time_steps: list[float | None] = []
    for grid in collection:
        if _local_name(grid.tag) != "Grid":
            continue
        time_value = None
        for child in grid:
            if _local_name(child.tag) != "Time":
                continue
            try:
                time_value = float(child.get("Value", "nan"))
            except ValueError:
                time_value = None
            break
        time_steps.append(time_value)
    return time_steps


def open_xdmf_series(path: str) -> "XdmfTimeSeries | None":
    """Open a temporal XDMF file as a time series (``None`` for single grids)."""
    resolved = resolve_dataset_path(path)
    if resolved is None or file_extension(resolved) not in XDMF_EXTENSIONS:
        return None
    try:
        mtime_ns = os.stat(resolved).st_mtime_ns
    except OSError:
        return None
    return _open_xdmf_series_cached(resolved, mtime_ns)


@lru_cache(maxsize=4)
def _open_xdmf_series_cached(path: str, mtime_ns: int) -> "XdmfTimeSeries | None":
    time_steps = read_xdmf_time_steps(path)
    if len(time_steps) < 2:
        return None
    return XdmfTimeSeries(path, time_steps)


class XdmfTimeSeries:
    """Time steps stored in one XDMF descriptor and its heavy-data file.

    ``vtkXdmfReader`` can read a single time step through ``UpdateTimeStep``
    for XDMF 3.0 temporal collections.  Readers reuse their output object, so
    each step is deep-copied before it is handed to the viewer.  Files whose
    reader ignores time requests fall back to reading the whole collection
    once and using its blocks as frames.
    """

    def __init__(self, path: str, time_values: list[float | None]) -> None:
        self.path = path
        self.time_values = tuple(time_values)
        self.frames = tuple(
            DatasetFrame(path, step_index=index, time_value=time_value)
            for index, time_value in enumerate(time_values)
        )
        self._lock = threading.Lock()
        self._reader = None
        self._blocks: list[vtk.vtkDataSet] | None = None

    def __len__(self) -> int:
        return len(self.frames)

    def dataset(self, index: int) -> vtk.vtkDataSet | None:
        """Return the dataset of the ``index``-th time step."""
        if not 0 <= index < len(self.frames):
            return None
        with self._lock:
            data = self._read_step(index)
        if data is None:
            return None
        _restore_vector_arrays(data)
        if data.GetNumberOfPoints() == 0:
            return None
        return data

    def _read_step(self, index: int) -> vtk.vtkDataSet | None:
        time_value = self.time_values[index]
        if time_value is not None:
            data = self._read_time_step(time_value)
            if data is not None:
                return data
        blocks = self._read_blocks()
        if blocks is not None and index < len(blocks):
            return blocks[index]
        return None

    def _new_reader(self):
        reader_class = getattr(vtk, "vtkXdmfReader", None)
        if reader_class is None:  # pragma: no cover - VTK built without XDMF
            return None
        reader = reader_class()
        reader.SetFileName(self.path)
        return reader

    def _read_time_step(self, time_value: float) -> vtk.vtkDataSet | None:
        if self._reader is None:
            self._reader = self._new_reader()
            if self._reader is None:
                return None
        try:
            self._reader.UpdateTimeStep(float(time_value))
            source = self._reader.GetOutputDataObject(0)
        except Exception:
            return None
        if not isinstance(source, vtk.vtkDataSet):
            return None
        if source.GetNumberOfPoints() == 0:
            return None
        copy = source.NewInstance()
        copy.DeepCopy(source)
        return copy

    def _read_blocks(self) -> list[vtk.vtkDataSet] | None:
        """Read the whole collection once and use its blocks as frames."""
        if self._blocks is not None:
            return self._blocks
        reader = self._new_reader()
        if reader is None:
            return None
        try:
            reader.Update()
            data = reader.GetOutputDataObject(0)
        except Exception:
            return None
        blocks: list[vtk.vtkDataSet] = []
        if isinstance(data, vtk.vtkCompositeDataSet):
            iterator = data.NewIterator()
            iterator.InitTraversal()
            while not iterator.IsDoneWithTraversal():
                leaf = iterator.GetCurrentDataObject()
                if isinstance(leaf, vtk.vtkDataSet):
                    blocks.append(leaf)
                iterator.GoToNextItem()
        elif isinstance(data, vtk.vtkDataSet):
            blocks.append(data)
        self._blocks = blocks or None
        return self._blocks


def load_dataset(path: str) -> vtk.vtkDataSet | None:
    """Load ``.vts`` or ``.xdmf`` and return the renderable dataset.

    Returns ``None`` when the file cannot be read or contains no points.
    """
    resolved = resolve_dataset_path(path)
    if resolved is None:
        return None
    if file_extension(resolved) in XDMF_EXTENSIONS:
        data = _load_xdmf_dataset(resolved)
    else:
        data = _load_vts_dataset(resolved)
    if data is None or data.GetNumberOfPoints() == 0:
        return None
    _restore_vector_arrays(data)
    return data


def _restore_vector_arrays(dataset) -> None:
    """Rebuild 3-component point arrays lost by XDMF writers.

    Some XDMF writers omit ``AttributeType="Vector"``.  The reader then
    collapses the array to a single component whose tuple count is three times
    the number of points.  Such an array is invalid for point data, so it is
    safe to reshape it back into a vector.
    """
    point_data = dataset.GetPointData()
    if point_data is None:
        return
    point_count = dataset.GetNumberOfPoints()
    if point_count <= 0:
        return
    for index in range(point_data.GetNumberOfArrays()):
        array = point_data.GetArray(index)
        if array is None or array.GetNumberOfComponents() != 1:
            continue
        if array.GetNumberOfTuples() != point_count * 3:
            continue
        name = array.GetName()
        if not name:
            continue
        values = vtk_to_numpy(array)
        if values.size != point_count * 3:
            continue
        reshaped = numpy_to_vtk(values.reshape(point_count, 3), deep=True)
        reshaped.SetName(name)
        point_data.AddArray(reshaped)


def _load_vts_dataset(path: str) -> vtk.vtkDataSet | None:
    try:
        reader = vtk.vtkXMLStructuredGridReader()
        reader.SetFileName(path)
        reader.Update()
        return reader.GetOutput()
    except Exception:
        return None


def _load_xdmf_dataset(path: str) -> vtk.vtkDataSet | None:
    reader_class = getattr(vtk, "vtkXdmfReader", None)
    if reader_class is None:  # pragma: no cover - VTK built without XDMF
        return None
    try:
        reader = reader_class()
        reader.SetFileName(path)
        reader.Update()
        data = reader.GetOutputDataObject(0)
    except Exception:
        return None
    return _first_leaf_dataset(data)


def _first_leaf_dataset(data: vtk.vtkDataObject | None):
    """Return the first non-empty leaf of a composite dataset."""
    if data is None:
        return None
    if isinstance(data, vtk.vtkCompositeDataSet):
        iterator = data.NewIterator()
        iterator.InitTraversal()
        while not iterator.IsDoneWithTraversal():
            leaf = iterator.GetCurrentDataObject()
            if isinstance(leaf, vtk.vtkDataSet) and leaf.GetNumberOfPoints() > 0:
                return leaf
            iterator.GoToNextItem()
        return None
    if isinstance(data, vtk.vtkDataSet):
        return data
    return None


# =====================================================
# Temporal XDMF handling
# =====================================================


def _local_name(tag: str) -> str:
    """Return the tag name without its XML namespace."""
    return tag.rsplit("}", 1)[-1]


@lru_cache(maxsize=16)
def _xdmf_text(path: str, mtime_ns: int) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return ""


def _xdmf_root(path: str):
    try:
        mtime_ns = os.stat(path).st_mtime_ns
    except OSError:
        return None
    text = _xdmf_text(path, mtime_ns)
    if not text:
        return None
    try:
        # defusedxml rejects DTD entities and external references, so a
        # malicious XDMF cannot trigger entity-expansion or XXE attacks.
        return DefusedElementTree.fromstring(
            text, forbid_entities=True, forbid_external=True
        )
    except (DefusedElementTree.ParseError, DefusedXmlException):
        return None


def _find_temporal_collection(root):
    """Return the temporal collection grid, if the document declares one.

    XDMF 2 writes ``GridCollectionType="Temporal"`` while XDMF 3 writes
    ``CollectionType="Temporal"``; both spellings are accepted.
    """
    for element in root.iter():
        if _local_name(element.tag) != "Grid":
            continue
        if element.get("GridType", "").lower() != "collection":
            continue
        collection_type = (
            element.get("CollectionType") or element.get("GridCollectionType") or ""
        ).lower()
        if collection_type == "temporal":
            return element
    return None


def structured_dimensions(dataset) -> tuple[int, int, int] | None:
    """Return ``(nx, ny, nz)`` for index-based datasets, else ``None``."""
    if isinstance(dataset, (vtk.vtkStructuredGrid, vtk.vtkImageData)):
        dims = [0, 0, 0]
        dataset.GetDimensions(dims)
        return int(dims[0]), int(dims[1]), int(dims[2])
    if isinstance(dataset, vtk.vtkRectilinearGrid):
        dims = dataset.GetDimensions()
        return int(dims[0]), int(dims[1]), int(dims[2])
    return None


def extract_voi(
    dataset,
    imin: int,
    imax: int,
    jmin: int,
    jmax: int,
    kmin: int,
    kmax: int,
):
    """Extract an index sub-volume from an index-based dataset.

    Returns ``(extracted_dataset, filter)`` so callers can keep the filter
    alive, or ``None`` when the dataset has no index space or the result is
    empty.
    """
    if isinstance(dataset, vtk.vtkStructuredGrid):
        extractor = vtk.vtkExtractGrid()
    elif isinstance(dataset, vtk.vtkImageData):
        extractor = vtk.vtkExtractVOI()
    elif isinstance(dataset, vtk.vtkRectilinearGrid):
        extractor = vtk.vtkExtractRectilinearGrid()
    else:
        return None

    extractor.SetInputData(dataset)
    extractor.SetVOI(imin, imax, jmin, jmax, kmin, kmax)
    extractor.Update()
    output = extractor.GetOutput()
    if output is None or output.GetNumberOfPoints() == 0:
        return None
    return output, extractor


def trim_boundary_layer(dataset):
    """Drop the outermost index layer (solver boundary cells).

    Returns ``(trimmed_dataset, filter)`` or ``None`` when the dataset is not
    index-based or is too small to be trimmed.
    """
    dims = structured_dimensions(dataset)
    if dims is None:
        return None
    nx, ny, nz = dims
    if min(nx, ny, nz) < 3:
        return None
    return extract_voi(dataset, 1, nx - 2, 1, ny - 2, 1, nz - 2)
