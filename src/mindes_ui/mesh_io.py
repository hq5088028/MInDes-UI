"""Dataset loading helpers shared by the result viewer and the VTS plotter.

Supported output layouts:

* ``.vts``: one file per time step, usually grouped in a result folder.
* ``.xdmf``: an XML descriptor.  Besides single grids it may contain a
  *temporal collection* whose time steps share one HDF5 heavy-data file
  (``.h5``/``.hdf5``).  Such a file is opened as a whole time series.
* ``.pvd``: a ParaView time collection.  Its entries may point at single
  ``.vts`` files, at ``.pvts`` parallel descriptors (layout A), or list
  several ``part`` piece ``.vts`` files per timestep (layout B).
* ``.pvts``: VTK parallel structured grid descriptor; its piece ``.vts``
  files are merged into one global structured grid.

XDMF support comes from VTK itself (``vtkXdmfReader``), which resolves the
HDF5 references internally.  No additional HDF5 Python binding is required.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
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

#: ParaView collection descriptor pointing at dataset files / time steps.
PVD_EXTENSION: str = ".pvd"

#: VTK parallel XML StructuredGrid descriptor referencing piece ``.vts`` files.
PVTS_EXTENSION: str = ".pvts"


@dataclass(frozen=True)
class DatasetFrame:
    """One renderable frame of a result series.

    ``step_index`` is set for time steps stored inside a single temporal XDMF
    file; ``time_value`` carries the physical time of that step if declared.
    ``parts`` lists parallel piece files (or ``.pvts`` descriptors) that must
    be merged into one dataset; it is empty for a single-file frame.
    """

    path: str
    step_index: int | None = None
    time_value: float | None = None
    parts: tuple[str, ...] = ()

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


def is_pvd_file(path: str) -> bool:
    """Return ``True`` when ``path`` is a ParaView ``.pvd`` collection."""
    return file_extension(path) == PVD_EXTENSION


def is_pvts_file(path: str) -> bool:
    """Return ``True`` when ``path`` is a VTK parallel structured descriptor."""
    return file_extension(path) == PVTS_EXTENSION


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
    if is_data_file(path) or is_pvd_file(path) or is_pvts_file(path):
        return path
    return None


def read_series_frames(path: str) -> list[DatasetFrame]:
    """Build the frame list for one selected result file.

    A temporal XDMF file expands into one frame per time step, a PVD
    collection expands into one frame per ``DataSet`` entry, and every other
    file (including ``.vts``) yields a single frame.
    """
    resolved = resolve_dataset_path(path)
    if resolved is None:
        return []
    if is_pvd_file(resolved):
        return read_pvd_frames(resolved)
    series = open_xdmf_series(resolved)
    if series is not None:
        return list(series.frames)
    return [DatasetFrame(resolved)]


def load_frame(frame: DatasetFrame) -> vtk.vtkDataSet | None:
    """Load a single frame, resolving parallel parts and XDMF time steps."""
    if len(frame.parts) > 1:
        data = _load_parallel_parts(frame.parts)
        if data is None:
            return None
        _restore_vector_arrays(data)
        if data.GetNumberOfPoints() == 0:
            return None
        return data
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


@lru_cache(maxsize=16)
def _pvd_text(path: str, mtime_ns: int) -> str:
    return _xdmf_text(path, mtime_ns)


def _pvd_root(path: str):
    try:
        mtime_ns = os.stat(path).st_mtime_ns
    except OSError:
        return None
    text = _pvd_text(path, mtime_ns)
    if not text:
        return None
    try:
        return DefusedElementTree.fromstring(
            text, forbid_entities=True, forbid_external=True
        )
    except (DefusedElementTree.ParseError, DefusedXmlException):
        return None


def _optional_float(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def read_pvd_frames(path: str) -> list[DatasetFrame]:
    """Build time frames for a ParaView ``.pvd`` collection file.

    Entries sharing the same ``timestep`` are grouped into one frame.  When a
    timestep lists several ``part`` entries (layout B: ``.pvd`` pointing at
    piece ``.vts`` files) the frame keeps all files in ``DatasetFrame.parts``
    so the loader merges them.  A single entry per timestep is a normal
    one-file frame whose file may also be a ``.pvts`` descriptor (layout A).
    Entries whose files do not exist are skipped.
    """
    root = _pvd_root(path)
    if root is None:
        return []
    base_dir = os.path.dirname(os.path.abspath(path))

    # Group entries by timestep; entries without a usable timestep each get
    # their own frame (legacy behaviour).
    groups: dict[tuple, list[tuple[float, int, str]]] = {}
    for order, element in enumerate(root.iter()):
        if _local_name(element.tag) != "DataSet":
            continue
        file_name = (element.get("file") or "").strip()
        if not file_name:
            continue
        dataset_path = os.path.normpath(os.path.join(base_dir, file_name))
        if not os.path.isfile(dataset_path):
            continue
        time_value = _optional_float(element.get("timestep"))
        part_value = _optional_float(element.get("part"))
        part_sort = part_value if part_value is not None else float("inf")
        group_key: tuple = (
            ("time", time_value) if time_value is not None else ("single", order)
        )
        groups.setdefault(group_key, []).append((part_sort, order, dataset_path))

    def group_sort_key(item):
        key = item[0]
        if key[0] == "time":
            return (0, key[1])
        return (1, key[1])

    frames: list[DatasetFrame] = []
    for group_key, items in sorted(groups.items(), key=group_sort_key):
        items.sort(key=lambda item: (item[0], item[1]))
        paths = tuple(item[2] for item in items)
        time_value = group_key[1] if group_key[0] == "time" else None
        if len(paths) == 1:
            frames.append(DatasetFrame(paths[0], time_value=time_value))
        else:
            frames.append(
                DatasetFrame(paths[0], time_value=time_value, parts=paths)
            )
    return frames


# =====================================================
# Parallel structured output (.pvts / multi-part .pvd)
# =====================================================


def _parse_extent(text: str | None) -> tuple[int, int, int, int, int, int] | None:
    if not text:
        return None
    try:
        values = tuple(int(value) for value in text.split())
    except ValueError:
        return None
    return values if len(values) == 6 else None


def _extent_dims(
    extent: tuple[int, int, int, int, int, int],
) -> tuple[int, int, int]:
    i0, i1, j0, j1, k0, k1 = extent
    return i1 - i0 + 1, j1 - j0 + 1, k1 - k0 + 1


def _cell_axis_size(dim: int) -> int:
    """Cells along one structured axis (VTK treats a dim of 1 as one layer)."""
    return dim - 1 if dim > 1 else 1


def _cell_slice(p0: int, p1: int, g0: int, g1: int) -> slice:
    if g1 - g0 + 1 > 1:
        return slice(p0 - g0, p1 - g0)
    return slice(0, 1)


def read_pvts_descriptor(
    path: str,
) -> tuple[
    tuple[int, int, int, int, int, int] | None,
    list[tuple[tuple[int, int, int, int, int, int] | None, str]],
] | None:
    """Parse a ``.pvts`` descriptor into ``(whole_extent, pieces)``.

    ``pieces`` contains ``(declared_extent, piece_path)`` pairs in document
    order.  Returns ``None`` when the XML is unreadable or references no
    existing piece files.
    """
    root = _pvd_root(path)
    if root is None:
        return None
    whole_extent = None
    for element in root.iter():
        extent = _parse_extent(element.get("WholeExtent"))
        if extent is not None:
            whole_extent = extent
            break
    base_dir = os.path.dirname(os.path.abspath(path))
    pieces: list[tuple[tuple[int, int, int, int, int, int] | None, str]] = []
    for element in root.iter():
        if _local_name(element.tag) != "Piece":
            continue
        source = (element.get("Source") or element.get("source") or "").strip()
        if not source:
            continue
        piece_path = os.path.normpath(os.path.join(base_dir, source))
        if not os.path.isfile(piece_path):
            return None
        pieces.append((_parse_extent(element.get("Extent")), piece_path))
    if not pieces:
        return None
    return whole_extent, pieces


def _is_ghost_array(name: str) -> bool:
    return name == "vtkGhostType"


def merge_aligned_structured_pieces(
    pieces: list[vtk.vtkDataSet],
) -> vtk.vtkStructuredGrid | None:
    """Merge aligned structured pieces into one global ``vtkStructuredGrid``.

    Pieces must cover the global structured grid by cells exactly once
    (adjacent partitions may share a boundary point layer), use global point
    coordinates and carry identical point-data arrays.  Returns ``None`` when
    the pieces cannot be merged safely (gaps, cell overlap, ghost data,
    mismatched arrays, or disagreeing shared boundary values).
    """
    if not pieces:
        return None
    if len(pieces) == 1:
        only = pieces[0]
        return only if isinstance(only, vtk.vtkStructuredGrid) else None

    extents: list[tuple[int, int, int, int, int, int]] = []
    for piece in pieces:
        if not isinstance(piece, vtk.vtkStructuredGrid):
            return None
        extent = tuple(int(value) for value in piece.GetExtent())
        if len(extent) != 6:
            return None
        dims = _extent_dims(extent)
        if min(dims) <= 0:
            return None
        if piece.GetNumberOfPoints() != dims[0] * dims[1] * dims[2]:
            return None
        for attributes in (piece.GetPointData(), piece.GetCellData()):
            if attributes is None:
                continue
            ghost = attributes.GetArray("vtkGhostType")
            if ghost is not None and bool(vtk_to_numpy(ghost).any()):
                return None
        extents.append(extent)

    gi0 = min(e[0] for e in extents)
    gi1 = max(e[1] for e in extents)
    gj0 = min(e[2] for e in extents)
    gj1 = max(e[3] for e in extents)
    gk0 = min(e[4] for e in extents)
    gk1 = max(e[5] for e in extents)
    gnx, gny, gnz = gi1 - gi0 + 1, gj1 - gj0 + 1, gk1 - gk0 + 1
    if min(gnx, gny, gnz) <= 0:
        return None

    # Cell-space coverage: each global cell belongs to exactly one piece.
    cover = np.zeros(
        (
            _cell_axis_size(gnz),
            _cell_axis_size(gny),
            _cell_axis_size(gnx),
        ),
        dtype=np.int32,
    )
    for i0, i1, j0, j1, k0, k1 in extents:
        cover[
            _cell_slice(k0, k1, gk0, gk1),
            _cell_slice(j0, j1, gj0, gj1),
            _cell_slice(i0, i1, gi0, gi1),
        ] += 1
    if (cover == 0).any() or (cover > 1).any():
        return None

    # Point-data arrays must match across pieces (ignoring ghost arrays).
    template = pieces[0].GetPointData()
    array_meta: list[tuple[str, int, np.dtype]] = []
    for index in range(template.GetNumberOfArrays()):
        array = template.GetArray(index)
        if array is None:
            continue
        name = array.GetName()
        if not name or _is_ghost_array(name):
            continue
        components = array.GetNumberOfComponents()
        if components < 1:
            continue
        dtype = np.asarray(vtk_to_numpy(array)).dtype
        array_meta.append((name, components, dtype))
    expected = {name: components for name, components, _dtype in array_meta}
    for piece in pieces[1:]:
        point_data = piece.GetPointData()
        actual: dict[str, int] = {}
        if point_data is not None:
            for index in range(point_data.GetNumberOfArrays()):
                array = point_data.GetArray(index)
                if array is None:
                    continue
                name = array.GetName()
                if not name or _is_ghost_array(name):
                    continue
                actual[name] = array.GetNumberOfComponents()
        if actual != expected:
            return None

    points = np.zeros((gnz, gny, gnx, 3), dtype=np.float64)
    arrays: dict[str, np.ndarray] = {}
    for name, components, dtype in array_meta:
        shape = (gnz, gny, gnx) if components == 1 else (gnz, gny, gnx, components)
        arrays[name] = np.zeros(shape, dtype=dtype)
    written = np.zeros((gnz, gny, gnx), dtype=bool)

    for piece, (i0, i1, j0, j1, k0, k1) in zip(pieces, extents):
        ni, nj, nk = i1 - i0 + 1, j1 - j0 + 1, k1 - k0 + 1
        point_slice = (
            slice(k0 - gk0, k1 - gk0 + 1),
            slice(j0 - gj0, j1 - gj0 + 1),
            slice(i0 - gi0, i1 - gi0 + 1),
        )
        local_points = np.asarray(
            vtk_to_numpy(piece.GetPoints().GetData()), dtype=np.float64
        ).reshape(nk, nj, ni, 3)
        local_arrays: dict[str, np.ndarray] = {}
        for name, components, _dtype in array_meta:
            array = piece.GetPointData().GetArray(name)
            if array is None:
                return None
            values = vtk_to_numpy(array)
            if components == 1:
                local_arrays[name] = values.reshape(nk, nj, ni)
            else:
                local_arrays[name] = values.reshape(nk, nj, ni, components)

        overlap = written[point_slice]
        if overlap.any():
            if not np.allclose(
                points[point_slice][overlap],
                local_points[overlap],
                rtol=1e-9,
                atol=1e-9,
                equal_nan=True,
            ):
                return None
            for name in local_arrays:
                if not np.allclose(
                    arrays[name][point_slice][overlap],
                    local_arrays[name][overlap],
                    rtol=1e-9,
                    atol=1e-9,
                    equal_nan=True,
                ):
                    return None

        points[point_slice] = local_points
        for name, values in local_arrays.items():
            arrays[name][point_slice] = values
        written[point_slice] = True

    output = vtk.vtkStructuredGrid()
    output.SetExtent(gi0, gi1, gj0, gj1, gk0, gk1)
    vtk_points = vtk.vtkPoints()
    vtk_points.SetData(numpy_to_vtk(points.reshape(-1, 3), deep=True))
    output.SetPoints(vtk_points)
    point_data = output.GetPointData()
    for name, components, _dtype in array_meta:
        values = arrays[name]
        flat = (
            values.reshape(-1)
            if components == 1
            else values.reshape(-1, components)
        )
        vtk_array = numpy_to_vtk(np.ascontiguousarray(flat), deep=True)
        vtk_array.SetName(name)
        point_data.AddArray(vtk_array)
    return output


def _load_parallel_parts(paths: tuple[str, ...]) -> vtk.vtkDataSet | None:
    pieces: list[vtk.vtkDataSet] = []
    for path in paths:
        data = _load_pvts_dataset(path) if is_pvts_file(path) else load_dataset(path)
        if data is None:
            return None
        pieces.append(data)
    if len(pieces) == 1:
        return pieces[0]
    return merge_aligned_structured_pieces(pieces)


def _load_pvts_dataset(path: str) -> vtk.vtkDataSet | None:
    """Read a ``.pvts`` descriptor and merge its pieces into one dataset."""
    descriptor = read_pvts_descriptor(path)
    if descriptor is None:
        return None
    whole_extent, piece_infos = descriptor
    pieces: list[vtk.vtkDataSet] = []
    for declared_extent, piece_path in piece_infos:
        if file_extension(piece_path) in XDMF_EXTENSIONS:
            piece = _load_xdmf_dataset(piece_path)
        else:
            piece = _load_vts_dataset(piece_path)
        if piece is None or not isinstance(piece, vtk.vtkStructuredGrid):
            return None
        if declared_extent is not None:
            actual_extent = piece.GetExtent()
            if len(actual_extent) != 6:
                return None
            if _extent_dims(actual_extent) != _extent_dims(declared_extent):
                return None
            # Reposition locally indexed pieces using the descriptor extent.
            piece.SetExtent(*declared_extent)
        pieces.append(piece)
    merged = merge_aligned_structured_pieces(pieces)
    if merged is None:
        return None
    if whole_extent is not None:
        merged_extent = tuple(int(value) for value in merged.GetExtent())
        if merged_extent != whole_extent:
            return None
    return merged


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
    if is_pvd_file(resolved):
        # A PVD collection is a list of time steps, not a single dataset.
        return None
    if is_pvts_file(resolved):
        data = _load_pvts_dataset(resolved)
    elif file_extension(resolved) in XDMF_EXTENSIONS:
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
