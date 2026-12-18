"""VTS/XDMF file scanning, loading, and sequential-playback logic (mixin)."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast
import os
import glob
import time
import queue
import threading

from PySide6.QtWidgets import (
    QFileDialog,
    QMessageBox,
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QComboBox,
    QPushButton,
    QWidget,
)
from PySide6.QtCore import Qt, QTimer

from ..i18n import combo_value, set_combo_value, tr
from ..mesh_io import (
    DATA_FILE_EXTENSIONS,
    PVD_EXTENSION,
    PVTS_EXTENSION,
    DatasetFrame,
    XdmfTimeSeries,
    is_pvd_file,
    load_frame,
    open_xdmf_series,
    read_pvd_frames,
    read_pvts_descriptor,
    read_series_frames,
    resolve_dataset_path,
)
from vtkmodules.vtkCommonCore import vtkAbstractArray

if TYPE_CHECKING:
    from ._types import VTSViewerProtocol as _Base
else:
    _Base = object


class VTSDataLoaderMixin(_Base):
    """Handles VTS folder loading, series detection, and playback."""

    def _is_vts_folder_ready(self, folder: str) -> bool:
        if not folder or not os.path.isdir(folder):
            return False

        if self._scan_pvd_files(folder) or self._scan_pvts_files(folder):
            return True
        data_files = self._scan_series_files(folder)
        if not data_files:
            return False

        for file_path in data_files:
            if self._extract_series_prefix(os.path.basename(file_path)) is not None:
                return True
        return False

    @staticmethod
    def _scan_series_files(folder: str) -> list[str]:
        """Return every renderable dataset file (``.vts``/``.xdmf``) in a folder.

        Solvers may write both a native ``.vts`` file and an ``.xdmf``
        descriptor for the same time step.  Only one file per base name is
        kept (the most recently written one) so a series is never listed twice.
        """
        candidates: dict[str, list[str]] = {}
        for extension in DATA_FILE_EXTENSIONS:
            for file_path in glob.glob(os.path.join(folder, f"*{extension}")):
                base_name = os.path.splitext(os.path.basename(file_path))[0].casefold()
                candidates.setdefault(base_name, []).append(file_path)

        def newest(paths: list[str]) -> str:
            if len(paths) == 1:
                return paths[0]
            try:
                return max(paths, key=os.path.getmtime)
            except OSError:
                return paths[0]

        return [newest(paths) for paths in candidates.values()]

    @staticmethod
    def _scan_files_with_extension(folder: str, extension: str) -> list[str]:
        try:
            names = os.listdir(folder)
        except OSError:
            return []
        matched: list[str] = []
        for name in names:
            if not name.lower().endswith(extension):
                continue
            path = os.path.join(folder, name)
            if os.path.isfile(path):
                matched.append(path)
        return sorted(matched, key=lambda path: os.path.basename(path).casefold())

    @staticmethod
    def _scan_pvd_files(folder: str) -> list[str]:
        """Return the ParaView ``.pvd`` collection files in ``folder``."""
        return VTSDataLoaderMixin._scan_files_with_extension(folder, PVD_EXTENSION)

    @staticmethod
    def _scan_pvts_files(folder: str) -> list[str]:
        """Return the VTK parallel ``.pvts`` descriptors in ``folder``."""
        return VTSDataLoaderMixin._scan_files_with_extension(
            folder, PVTS_EXTENSION
        )

    def _collect_embedded_piece_paths(
        self, pvd_files: list[str], pvts_files: list[str]
    ) -> set[str]:
        """Paths that are pieces of a .pvd group or .pvts descriptor."""
        excluded: set[str] = set()
        for pvd_path in pvd_files:
            for frame in read_pvd_frames(pvd_path):
                for part in frame.parts:
                    excluded.add(os.path.normcase(os.path.normpath(part)))
        for pvts_path in pvts_files:
            descriptor = read_pvts_descriptor(pvts_path)
            if descriptor is None:
                continue
            _whole_extent, pieces = descriptor
            for _extent, piece_path in pieces:
                excluded.add(os.path.normcase(os.path.normpath(piece_path)))
        return excluded

    def _scan_folder_candidates(self, folder: str) -> list[tuple[str, str, str]]:
        """Return selectable open targets as ``(kind, value, label)``.

        ``kind`` is ``"pvd"`` (``value`` is the collection path),
        ``"pvts_series"`` or ``"series"`` (``value`` is the file-name prefix).
        """
        candidates: list[tuple[str, str, str]] = []
        pvd_files = self._scan_pvd_files(folder)
        for pvd_path in pvd_files:
            name = os.path.basename(pvd_path)
            candidates.append(
                ("pvd", pvd_path, tr("vts.candidate.pvd", name=name))
            )

        pvts_files = self._scan_pvts_files(folder)
        pvts_counts: dict[str, int] = {}
        for pvts_path in pvts_files:
            prefix = self._extract_series_prefix(
                os.path.basename(pvts_path), (PVTS_EXTENSION,)
            )
            if prefix is None:
                continue
            pvts_counts[prefix] = pvts_counts.get(prefix, 0) + 1
        for prefix in sorted(pvts_counts):
            candidates.append(
                (
                    "pvts_series",
                    prefix,
                    tr(
                        "vts.candidate.pvts",
                        name=prefix,
                        count=pvts_counts[prefix],
                    ),
                )
            )

        excluded = self._collect_embedded_piece_paths(pvd_files, pvts_files)
        prefix_counts: dict[str, int] = {}
        for file_path in self._scan_series_files(folder):
            if os.path.normcase(os.path.normpath(file_path)) in excluded:
                continue
            prefix = self._extract_series_prefix(os.path.basename(file_path))
            if prefix is None:
                continue
            prefix_counts[prefix] = prefix_counts.get(prefix, 0) + 1
        for prefix in sorted(prefix_counts):
            candidates.append(
                (
                    "series",
                    prefix,
                    tr(
                        "vts.candidate.series",
                        name=prefix,
                        count=prefix_counts[prefix],
                    ),
                )
            )
        return candidates

    def _load_folder_candidate(self, folder: str, kind: str, value: str) -> bool:
        if kind == "pvd":
            return self._load_pvd_file(value)
        if kind == "pvts_series":
            return self._load_pvts_series(folder, value)
        return self.load_vts_from_folder(folder, value)

    def prepare_vts_folder(self, folder: str) -> None:
        """Store a folder for deferred loading when the VTS tab is opened."""
        self._pending_vts_folder = os.path.normpath(folder) if folder else None

    def activate_pending_vts_load(self) -> None:
        """Load the queued VTS folder and prompt for series selection if needed."""
        if not self._pending_vts_folder:
            return

        if not self._is_vts_folder_ready(self._pending_vts_folder):
            QTimer.singleShot(500, self.activate_pending_vts_load)
            return

        self._load_vts_from_folder_or_series(self._pending_vts_folder)

    # =====================================================
    # Public entry
    # =====================================================
    def load_vts(self, path: str = "") -> None:
        """Load a result file (``.xdmf``/``.h5``/``.vts``) or a result folder."""
        if path == "":
            self._load_vts_interactive()
        elif os.path.isdir(path):
            self._load_vts_from_folder_or_series(path)
        else:
            self.load_result_file(path)

    # =====================================================
    # Interactive load
    # =====================================================
    def _load_vts_interactive(self) -> None:
        """Let the user pick a single result file (XDMF/HDF5 or VTS)."""
        start_dir = os.path.dirname(self.frames[0].path) if self.frames else ""
        file_path, _selected_filter = QFileDialog.getOpenFileName(
            cast(QWidget, self),
            tr("vts.dialog.select_file"),
            start_dir,
            tr("filter.vts_files"),
        )
        if file_path:
            self.load_result_file(file_path)

    def _load_vts_folder_interactive(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            cast(QWidget, self), tr("vts.dialog.select_folder")
        )
        if folder:
            self._load_vts_from_folder_or_series(folder)

    # =====================================================
    # Detect series
    # =====================================================
    def _load_vts_from_folder_or_series(self, folder: str) -> bool:
        pvd_files = self._scan_pvd_files(folder)
        pvts_files = self._scan_pvts_files(folder)
        data_files = self._scan_series_files(folder)
        if not pvd_files and not pvts_files and not data_files:
            QMessageBox.warning(
                cast(QWidget, self),
                tr("vts.dialog.no_files.title"),
                tr("vts.dialog.no_files.body"),
            )
            return False

        candidates = self._scan_folder_candidates(folder)
        if not candidates:
            QMessageBox.warning(
                cast(QWidget, self),
                tr("vts.dialog.no_series.title"),
                tr("vts.dialog.no_series.body"),
            )
            return False

        # 单一可选项（只有一个 .pvd 或只有一个序列）时不弹窗，直接加载
        if len(candidates) == 1:
            kind, value, _label = candidates[0]
            return self._load_folder_candidate(folder, kind, value)

        # 多个可选项（多个 .pvd / 多个序列 / 两者共存）→ 弹窗选择
        selected = self._choose_folder_candidate(candidates)
        if selected is None:
            return False
        kind, value = selected
        return self._load_folder_candidate(folder, kind, value)

    def _choose_folder_candidate(
        self, candidates: list[tuple[str, str, str]]
    ) -> tuple[str, str] | None:
        """Ask the user which .pvd / .vts series to open; None if cancelled."""
        dialog = QDialog(cast(QWidget, self))
        dialog.setWindowTitle(tr("vts.select_dataset.title"))

        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(tr("vts.select_dataset.body")))

        combo = QComboBox()
        for kind, value, label in candidates:
            combo.addItem(label, (kind, value))
        layout.addWidget(combo)

        btns = QHBoxLayout()
        ok_btn = QPushButton(tr("common.ok"))
        cancel_btn = QPushButton(tr("common.cancel"))
        btns.addWidget(ok_btn)
        btns.addWidget(cancel_btn)
        layout.addLayout(btns)

        ok_btn.clicked.connect(dialog.accept)
        cancel_btn.clicked.connect(dialog.reject)

        if dialog.exec() == QDialog.DialogCode.Accepted:
            data = combo.currentData()
            if data is not None:
                kind, value = data
                return str(kind), str(value)
        return None

    # =====================================================
    # Folder load (.vts series / XDMF files written per step)
    # =====================================================
    def load_vts_from_folder(self, folder: str, prefix: str) -> bool:
        files = [
            path
            for path in self._scan_series_files(folder)
            if os.path.basename(path).startswith(prefix)
        ]

        def extract_index(path):
            base = os.path.splitext(os.path.basename(path))[0]
            suffix = base[len(prefix) :]
            digits = "".join(c for c in suffix if c.isdigit())
            return int(digits) if digits else float("inf")

        files.sort(key=extract_index)

        if not files:
            QMessageBox.warning(
                cast(QWidget, self),
                tr("vts.dialog.no_files.title"),
                tr("vts.dialog.no_matching_files"),
            )
            return False

        self.vts_folder = folder
        self.vts_prefix = prefix
        self.xdmf_series = None
        self.auto_update_checkbox.setEnabled(True)
        loaded = self._load_series_frames(self._frames_from_files(files))
        if loaded:
            self._pending_vts_folder = None
        return loaded

    # =====================================================
    # File load (XDMF temporal collection → whole time series)
    # =====================================================
    def load_result_file(self, path: str) -> bool:
        """Load one result file; a temporal collection becomes a full series."""
        resolved = resolve_dataset_path(path)
        if resolved is None:
            QMessageBox.warning(
                cast(QWidget, self),
                tr("vts.dialog.no_files.title"),
                tr("vts.dialog.no_files.body"),
            )
            return False

        if is_pvd_file(resolved):
            return self._load_pvd_file(resolved)

        if os.path.splitext(resolved)[1].lower() == ".vts":
            # .vts 以文件夹内的编号序列为单位，与双击文件浏览器的行为一致
            return self._load_vts_from_folder_or_series(os.path.dirname(resolved))

        # XDMF: a temporal collection is a complete time series in one file
        series = open_xdmf_series(resolved)
        if series is not None:
            return self._load_xdmf_series(series)

        # Single-grid XDMF/other file: no time dimension
        return self._load_series_frames(
            [DatasetFrame(resolved)], time_mode=False, auto_update_visible=False
        )

    def _load_pvd_file(self, path: str) -> bool:
        """Load a ParaView PVD collection as a complete time series."""
        frames = read_pvd_frames(path)
        if not frames:
            QMessageBox.warning(
                cast(QWidget, self),
                tr("vts.dialog.no_files.title"),
                tr("vts.dialog.pvd_empty"),
            )
            return False
        self.xdmf_series = None
        self.vts_folder = None
        self.vts_prefix = None
        self.pause_auto_update()
        self.auto_update_checkbox.blockSignals(True)
        self.auto_update_checkbox.setChecked(False)
        self.auto_update_checkbox.blockSignals(False)
        self.auto_update_checkbox.setEnabled(False)
        if not self._load_series_frames(frames, time_mode=True):
            return False
        self.playback_status_label.setText(
            tr("vts.status.loaded", name=os.path.basename(path))
        )
        self._pending_vts_folder = None
        return True

    def _load_pvts_series(self, folder: str, prefix: str) -> bool:
        """Load a numbered series of ``.pvts`` parallel descriptors."""
        files = [
            path
            for path in self._scan_pvts_files(folder)
            if os.path.basename(path).startswith(prefix)
        ]

        def extract_index(path):
            base = os.path.splitext(os.path.basename(path))[0]
            suffix = base[len(prefix) :]
            digits = "".join(c for c in suffix if c.isdigit())
            return int(digits) if digits else float("inf")

        files.sort(key=extract_index)
        if not files:
            QMessageBox.warning(
                cast(QWidget, self),
                tr("vts.dialog.no_files.title"),
                tr("vts.dialog.no_matching_files"),
            )
            return False
        self.xdmf_series = None
        self.vts_folder = None
        self.vts_prefix = None
        self.pause_auto_update()
        self.auto_update_checkbox.blockSignals(True)
        self.auto_update_checkbox.setChecked(False)
        self.auto_update_checkbox.blockSignals(False)
        self.auto_update_checkbox.setEnabled(False)
        frames = [DatasetFrame(path) for path in files]
        if not self._load_series_frames(frames, time_mode=True):
            return False
        self.playback_status_label.setText(
            tr("vts.status.loaded", name=os.path.basename(files[0]))
        )
        self._pending_vts_folder = None
        return True

    def _load_xdmf_series(self, series: XdmfTimeSeries) -> bool:
        """Show a temporal XDMF file as a time series (frame slider + play)."""
        self.xdmf_series = series
        self.vts_folder = None
        self.vts_prefix = None
        self.pause_auto_update()
        self.auto_update_checkbox.blockSignals(True)
        self.auto_update_checkbox.setChecked(False)
        self.auto_update_checkbox.blockSignals(False)
        self.auto_update_checkbox.setEnabled(False)
        if not self._load_series_frames(list(series.frames), time_mode=True):
            return False
        self.playback_status_label.setText(
            tr("vts.status.loaded", name=os.path.basename(series.path))
        )
        return True

    # =====================================================
    # Reset to the initial (no data) state
    # =====================================================
    def reset_viewer(self) -> None:
        """Return the whole viewer to its initial, nothing-loaded state."""
        self.stop_sequential_playback()
        self.pause_auto_update()
        self.auto_update_checkbox.blockSignals(True)
        self.auto_update_checkbox.setChecked(False)
        self.auto_update_checkbox.blockSignals(False)
        self.auto_update_checkbox.setEnabled(True)

        # Drop data and series state
        self.frames = []
        self.current_file_index = -1
        self.xdmf_series = None
        self.vts_folder = None
        self.vts_prefix = None
        self._pending_vts_folder = None
        self.current_data = None
        self._boundary_extract_filter = None
        self._warp_filter = None
        self.should_reset_camera_on_load = True

        # Clear selection controls
        self.file_combo.blockSignals(True)
        self.file_combo.clear()
        self.file_combo.blockSignals(False)
        self.field_combo.blockSignals(True)
        self.field_combo.clear()
        self.field_combo.blockSignals(False)
        self._populate_warp_combo()
        self.time_slider.setRange(0, 0)
        self.time_spin.setRange(0, 0)
        self.time_label.setText("")
        self.time_group.setVisible(False)
        self.auto_update_row.setVisible(True)
        self.playback_group.setVisible(False)
        self.plot_line_checkbox.blockSignals(True)
        self.plot_line_checkbox.setChecked(False)
        self.plot_line_checkbox.blockSignals(False)
        self.plot_line_checkbox.setVisible(False)
        self.show_with_boundary_checkbox.blockSignals(True)
        self.show_with_boundary_checkbox.setChecked(False)
        self.show_with_boundary_checkbox.blockSignals(False)
        self.display_group.setVisible(False)
        self._update_playback_ui_enabled(True)
        self.playback_status_label.setText(tr("vts.status.no_data_loaded"))

        # Reset visualization mode groups
        self.vis_mode_combo.blockSignals(True)
        set_combo_value(self.vis_mode_combo, "Surface")
        self.vis_mode_combo.blockSignals(False)
        self.on_vis_mode_changed("Surface")
        self.current_vis_mode = "Surface"

        # Clear the plot-over-line tab
        if self.line_widget is not None:
            self.line_widget.Off()
            self.line_widget = None
        self.active_line_data = None
        self._line_styles = {}
        self.plot_line_p1 = None
        self.plot_line_p2 = None
        self.plot_figure.clear()
        self.plot_canvas.draw_idle()
        self.line_table_view.setModel(None)
        self.tab_widget.setTabEnabled(1, False)
        self.tab_widget.setCurrentIndex(0)

        # Clear the 3D scene
        if self.orientation_marker is not None:
            self.orientation_marker.Off()
            self.orientation_marker = None
        self._cube_axes_actor = None
        self._scalar_bar_actor = None
        self.renderer.RemoveAllViewProps()
        self.renderer.ResetCamera()
        self.vtk_widget.GetRenderWindow().Render()

    @staticmethod
    def _frames_from_files(files: list[str]) -> list[DatasetFrame]:
        frames: list[DatasetFrame] = []
        for path in files:
            frames.extend(read_series_frames(path))
        return frames

    def _load_series_frames(
        self,
        frames: list[DatasetFrame],
        time_mode: bool = False,
        auto_update_visible: bool = True,
    ) -> bool:
        if not frames:
            return False
        self.frames = frames
        self.current_file_index = 0

        if not self.load_frame_at(0):
            return False

        self._reset_series_state()
        self.auto_update_row.setVisible(auto_update_visible and not time_mode)
        self.time_group.setVisible(True)
        self._update_time_controls()

        self.playback_group.setVisible(True)
        self.plot_line_checkbox.setVisible(True)
        self.display_group.setVisible(True)
        self._update_file_combo()
        self._update_playback_ui_enabled(True)
        # Render immediately: without this the view keeps the previous
        # camera/actor state until the user presses "Draw".
        self.update_visualization()
        return True

    # =====================================================
    # Frame / time series navigation (slider + spin box)
    # =====================================================
    def _update_time_controls(self) -> None:
        count = len(self.frames)
        if count <= 0:
            self.time_slider.setRange(0, 0)
            self.time_spin.setRange(0, 0)
            self.time_label.setText("")
            return
        index = min(max(self.current_file_index, 0), count - 1)
        self.time_slider.blockSignals(True)
        self.time_spin.blockSignals(True)
        self.time_slider.setRange(0, count - 1)
        self.time_spin.setRange(0, count - 1)
        self.time_slider.setValue(index)
        self.time_spin.setValue(index)
        self.time_slider.blockSignals(False)
        self.time_spin.blockSignals(False)

        text = tr("vts.time_frame", index=index + 1, count=count)
        frame = self.frames[index]
        if frame.time_value is not None:
            text = f"{text} · {tr('vts.time_value', value=f'{frame.time_value:g}')}"
        self.time_label.setText(text)

    def on_time_control_changed(self, value: int) -> None:
        """Slider/spin box moved: jump to that frame."""
        if self.is_sequential_playing:
            return
        if value == self.current_file_index and self.current_data is not None:
            return
        self._goto_frame(int(value))

    def _goto_frame(self, index: int) -> None:
        if not self.frames or not 0 <= index < len(self.frames):
            return
        if not self.load_frame_at(index):
            return
        self.current_file_index = index
        self._update_time_controls()
        self.update_visualization()
        self.refresh_plot_over_line_for_current_data()
        self.update_playback_status()

    # =====================================================
    # Single frame load
    # =====================================================
    def load_frame_at(self, index: int) -> bool:
        """Load ``self.frames[index]`` into ``self.current_data``."""
        if not 0 <= index < len(self.frames):
            return False
        frame = self.frames[index]
        try:
            data = load_frame(frame)
            if data is None or data.GetNumberOfPoints() == 0:
                self.playback_status_label.setText(tr("vts.status.empty"))
                self.current_data = None
                return False

            self.current_data = data
            self.populate_field_combos()

            self.playback_status_label.setText(
                tr("vts.status.loaded", name=os.path.basename(frame.path))
            )

            self._update_current_state_snapshot()

            # Initialize clip slider range
            if self.current_vis_mode == "Clip":
                self.on_clip_axis_changed(combo_value(self.clip_axis_combo))
            self.playback_group.setVisible(True)
            self.refresh_plot_over_line_for_current_data()

            return True

        except Exception as e:
            self.playback_status_label.setText(tr("vts.status.error", error=e))
            self.current_data = None
            return False

    # =====================================================
    # Playback UI helpers
    # =====================================================
    def on_file_combo_changed(self, index: int):
        if 0 <= index < len(self.frames):
            self.current_file_index = index
            if self.load_frame_at(index):
                self.update_visualization()
            self._update_time_controls()
            self.update_playback_status()

    def refresh_file_list(self):
        if not self.vts_folder or not self.vts_prefix:
            return

        current_files = [
            path
            for path in self._scan_series_files(self.vts_folder)
            if os.path.basename(path).startswith(self.vts_prefix)
        ]
        if not current_files:
            # 如果没有文件了，清空列表
            self.frames = []
            self._update_file_combo()
            self._update_time_controls()
            self.playback_status_label.setText(tr("vts.status.no_files"))
            return

        # 提取数字并排序（与 auto-update 逻辑一致）
        def extract_number(f):
            if self.vts_prefix is None:
                return -1
            base = os.path.splitext(os.path.basename(f))[0]
            num_str = base[len(self.vts_prefix) :]
            digits = "".join(filter(str.isdigit, num_str))
            return int(digits) if digits else -1

        current_files.sort(key=extract_number)
        # 记住当前选中的帧（如果有效）
        current_label = None
        if 0 <= self.current_file_index < len(self.frames):
            current_label = self.frames[self.current_file_index].label

        # 更新内部帧列表
        self.frames = self._frames_from_files(current_files)
        labels = [frame.label for frame in self.frames]

        # 更新下拉框内容（但不触发 on_file_combo_changed）
        self.file_combo.blockSignals(True)
        self.file_combo.clear()
        self.file_combo.addItems(labels)
        # 尝试恢复原选中项
        new_index = labels.index(current_label) if current_label in labels else -1
        if new_index < 0 and self.frames:
            if 0 <= self.current_file_index < len(self.frames):
                new_index = self.current_file_index
            else:
                new_index = 0
        if new_index >= 0:
            self.file_combo.setCurrentIndex(new_index)
        self.file_combo.blockSignals(False)
        self._update_time_controls()
        # 可选：更新状态提示
        self.playback_status_label.setText(tr("vts.status.refreshed"))

    def _update_file_combo(self):
        self.file_combo.blockSignals(True)
        self.file_combo.clear()
        self.file_combo.addItems([frame.label for frame in self.frames])
        if 0 <= self.current_file_index < len(self.frames):
            self.file_combo.setCurrentIndex(self.current_file_index)
        self.file_combo.blockSignals(False)

    # =====================================================
    # Sequential playback
    # =====================================================

    def start_sequential_playback(self):
        if self.xdmf_series is not None:
            self._start_time_series_playback()
            return
        if not self.frames or self.is_sequential_playing:
            return
        self._disable_all_interactive_controls(True)
        self.play_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.is_sequential_playing = True
        # 重置状态
        if self.current_file_index >= len(self.frames) - 1:
            self.current_file_index = 0
        # 每个播放会话使用独立的事件对象，避免与尚未退出的旧线程冲突
        self.stop_playback_event = threading.Event()
        self._preload_done = False
        while not self.frame_buffer.empty():
            self.frame_buffer.get()  # 清空旧缓冲
        with self._loaded_indices_lock:
            self._loaded_or_queued_indices.clear()
        # 加载第一帧（同步，确保开始）

        if not self.load_frame_at(self.current_file_index):
            self.stop_sequential_playback()
            return
        self.file_combo.setCurrentIndex(self.current_file_index)
        self._update_time_controls()
        self.update_visualization()
        # 启动后台预加载（从当前帧的下一帧开始）
        self.playback_worker = threading.Thread(
            target=self._preload_frames_worker,
            args=(self.current_file_index + 1, self.stop_playback_event),
            daemon=True,
        )
        self.playback_worker.start()
        # 开始播放循环
        QTimer.singleShot(self._get_frame_delay_ms(), self._play_next_frame)

    def stop_sequential_playback(self):
        self.is_sequential_playing = False
        if self.sequential_timer is not None:
            self.sequential_timer.stop()
        self.stop_playback_event.set()  # 通知线程退出
        # 清空缓冲区
        while not self.frame_buffer.empty():
            self.frame_buffer.get()
        self._disable_all_interactive_controls(False)
        self.play_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self._update_time_controls()
        self.refresh_plot_over_line_for_current_data()

    def _start_time_series_playback(self):
        """Play a temporal XDMF series frame by frame (in-memory stepping)."""
        if not self.frames or self.is_sequential_playing:
            return
        self.is_sequential_playing = True
        self._disable_all_interactive_controls(True)
        self.play_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        if self.current_file_index >= len(self.frames) - 1:
            self._goto_frame(0)
        if self.sequential_timer is None:
            self.sequential_timer = QTimer(cast(QWidget, self))
            self.sequential_timer.timeout.connect(self._advance_time_series)
        self.sequential_timer.start(self._get_time_frame_delay_ms())

    def _advance_time_series(self):
        if not self.is_sequential_playing:
            return
        next_index = self.current_file_index + 1
        if next_index >= len(self.frames):
            self.playback_status_label.setText(
                tr("vts.status.playing", name=os.path.basename(self.frames[-1].path))
            )
            self.stop_sequential_playback()
            return
        self._goto_frame(next_index)

    def _get_time_frame_delay_ms(self) -> int:
        """Delay between time-series frames (10 fps)."""
        return 100

    def _play_next_frame(self):
        if not self.is_sequential_playing:
            return
        # 1. 尝试从缓冲区获取已加载的帧
        try:
            index, grid = self.frame_buffer.get_nowait()
        except queue.Empty:
            # 缓冲区暂时为空：后台线程仍在读取下一帧，稍后重试即可。
            # 预加载线程已经结束且缓冲区为空，说明所有帧都已播放完毕。
            if self._preload_done:
                self.stop_sequential_playback()
                return
            QTimer.singleShot(30, self._play_next_frame)
            return

        self.current_file_index = index
        self.current_data = grid  # 直接使用预加载数据！

        # 2. 更新 UI（文件名、状态等）
        self.file_combo.blockSignals(True)
        self.file_combo.setCurrentIndex(index)
        self.file_combo.blockSignals(False)
        self._update_time_controls()
        self.playback_status_label.setText(
            tr(
                "vts.status.playing",
                name=os.path.basename(self.frames[index].path),
            )
        )
        # 3. 触发渲染（在 GUI 线程）
        self.update_visualization()
        self.refresh_plot_over_line_for_current_data()
        if self.current_file_index == len(self.frames) - 1:
            self.stop_sequential_playback()
            return
        # 4. 安排下一帧
        QTimer.singleShot(self._get_frame_delay_ms(), self._play_next_frame)

    def _preload_frames_worker(self, start_index: int, stop_event: threading.Event):
        """后台线程：从 start_index 开始预加载结果帧"""
        current_index = start_index
        try:
            while not stop_event.is_set() and current_index < len(self.frames):
                # === 关键：检查是否已加载或已入队 ===
                with self._loaded_indices_lock:
                    if current_index in self._loaded_or_queued_indices:
                        current_index += 1
                        continue
                    # 标记为“已入队”，防止其他线程重复加载
                    self._loaded_or_queued_indices.add(current_index)
                frame = self.frames[current_index]
                # 1. 读取并解析当前帧（不涉及任何 GUI/VTK 渲染对象！）
                try:
                    output = load_frame(frame)
                except Exception as e:
                    print(f"❌ Preload error at index {current_index}: {e}")
                    output = None
                if output is not None and output.GetNumberOfPoints() > 0:
                    # 2. 将数据放入缓冲区（线程安全）。使用超时以便能及时停止。
                    while not stop_event.is_set():
                        try:
                            self.frame_buffer.put((current_index, output), timeout=0.2)
                            break
                        except queue.Full:
                            continue
                else:
                    print(f"⚠️ Skipped empty frame: {frame.label}")
                current_index += 1
                # 控制预加载速度（避免占满磁盘 I/O）
                time.sleep(0.001)  # 可选
        finally:
            # 只有当前会话的线程才更新完成标记（旧线程退出时忽略）
            if self.stop_playback_event is stop_event:
                self._preload_done = True

    # =====================================================
    # Auto update
    # =====================================================
    def toggle_auto_update(self, state):
        enabled = state == Qt.CheckState.Checked.value
        self.auto_update_interval_combo.setEnabled(enabled)
        if enabled:
            self.start_auto_update()
        else:
            self.pause_auto_update()

    def start_auto_update(self):
        if not self.vts_folder or not self.vts_prefix:
            self.auto_update_checkbox.setChecked(False)
            return

        self._disable_for_auto_update(True)

        interval_text = self.auto_update_interval_combo.currentText()
        interval_ms = int(float(interval_text[:-1]) * 1000)

        if not self.auto_update_timer:
            self.auto_update_timer = QTimer(cast(QWidget, self))
            self.auto_update_timer.timeout.connect(self.draw_new_vts_files)
        self.auto_update_timer.stop()
        self.auto_update_timer.start(interval_ms)

    def pause_auto_update(self):
        if self.auto_update_timer:
            self.auto_update_timer.stop()
        self._disable_for_auto_update(False)

    def draw_new_vts_files(self):
        if not self.vts_folder or not self.vts_prefix:
            return

        old_frames = list(self.frames)
        self._save_scroll_position()
        self.refresh_file_list()
        self._restore_scroll_position()
        if not self.frames:
            self.playback_status_label.setText(tr("vts.status.auto_no_files"))
            return

        latest_frame = self.frames[-1]

        # 获取当前正在显示的帧标签（如果有效）
        current_label = None
        if self.current_data is not None and 0 <= self.current_file_index < len(
            old_frames
        ):
            current_label = old_frames[self.current_file_index].label

        # 如果最新帧不是当前显示的，则加载它
        if current_label != latest_frame.label:
            try:
                success = self.load_frame_at(len(self.frames) - 1)
                if success:
                    # 更新当前索引为最新帧
                    self.current_file_index = len(self.frames) - 1
                    # 同步下拉框选中状态（虽然 refresh_file_list 可能已设，但确保一致）
                    self.file_combo.blockSignals(True)
                    self.file_combo.setCurrentIndex(self.current_file_index)
                    self._update_time_controls()
                    self.update_visualization()
                    self.file_combo.blockSignals(False)
                    self.playback_status_label.setText(tr("vts.status.auto_loaded"))
                else:
                    self.playback_status_label.setText(tr("vts.status.auto_failed"))
            except Exception as e:
                self.playback_status_label.setText(tr("vts.status.auto_error", error=e))
        else:
            self.playback_status_label.setText(tr("vts.status.no_new_files"))

    # =====================================================
    # Helpers
    # =====================================================
    def update_playback_status(self):
        if self.frames and 0 <= self.current_file_index < len(self.frames):
            self.playback_status_label.setText(
                tr(
                    "vts.status.loaded",
                    name=os.path.basename(self.frames[self.current_file_index].path),
                )
            )
        else:
            self.playback_status_label.setText(tr("vts.status.no_data"))

    def _reset_series_state(self):
        # 重置所有状态（因为换了数据系列）
        self.camera_position = None
        self.should_reset_camera_on_load = True
        self.field_selection = None
        self.colormap_selection = "Cool-Warm"
        self._boundary_extract_filter = None
        self._warp_filter = None
        self.warp_combo.blockSignals(True)
        set_combo_value(self.warp_combo, "")
        self.warp_combo.blockSignals(False)
        self._create_lookup_table(self.colormap_selection, (0.0, 1.0))
        self.update_colormap_preview()
        self.auto_range_enabled = True
        self.vis_mode = "Surface"
        self.show_axes = False
        self.show_bounds = False
        self.show_colorbar = False
        self.show_with_boundary = False
        self.glyph_enabled = False
        self.plot_line_enabled = False
        self.show_with_boundary_checkbox.setChecked(False)
        self.auto_range_checkbox.setChecked(True)
        set_combo_value(self.bg_color_combo, "Light Gray")
        self.auto_update_interval_combo.setCurrentText("0.5s")
        self.glyph_group.setVisible(False)

        # 统一透明度设置为100%（滑块值100，对应标签1.00）
        self.opacity_slider.blockSignals(True)
        self.opacity_slider.setValue(100)  # 滑块值设为100
        self.opacity_value_label.setText("1.00")  # 标签显示1.00
        self.opacity_slider.blockSignals(False)
        # === 重置 render ===
        # surface
        self.surface_mapper.SetInputData(self.current_data)
        self.renderer.AddActor(self.surface_actor)
        # wire
        self.wire_mapper.SetInputData(self.current_data)
        self.renderer.AddActor(self.wire_actor)
        # clip
        self.clipper.SetInputData(self.current_data)
        self.renderer.AddActor(self.clip_actor)
        # contour
        self.contour_filter.SetInputData(self.current_data)
        self.renderer.AddActor(self.contour_actor)
        # Arrow
        self.glyph_filter.SetInputData(self.current_data)
        self.renderer.AddActor(self.glyph_actor)

    def _extract_series_prefix(self, filename, allowed_extensions=None):
        """
        从文件名（不含路径）中提取系列前缀，支持 .vts 与 .xdmf。
        示例:
            "scalar_variables_step0.vts"      → "scalar_variables_step"
            "vec3_variables_step300.xdmf"    → "vec3_variables_step"
            "MeshData_step600.xdmf"          → "MeshData_step"
            "data123.vts"                    → "data"
            "test.xdmf"                      → "test" （无数字则保留原名）
        """
        base, extension = os.path.splitext(filename)
        allowed = (
            DATA_FILE_EXTENSIONS
            if allowed_extensions is None
            else allowed_extensions
        )
        if extension.lower() not in allowed:
            return None
        # 从末尾移除连续数字
        i = len(base) - 1
        while i >= 0 and base[i].isdigit():
            i -= 1
        prefix = base[: i + 1]
        # 如果全是数字（如 "123.vts"），返回空字符串，但我们保留至少一个字符
        if not prefix:
            prefix = base  # 或者返回 "file"，但这里保留原逻辑
        return prefix

    def _update_playback_ui_enabled(self, enabled=True):
        """启用/禁用播放相关控件（不包括 Auto Update 复选框）"""
        self.file_combo.setEnabled(enabled)

    def populate_field_combos(self):
        # 1. 保存当前选中的字段名（实际 name，不是带 [S]/[V]/[T] 的 display_name）
        current_name = None
        if self.field_combo.count() > 0:
            current_text = self.field_combo.currentText()
            # 尝试从 "[S] Temperature" / "[V] ..." / "[T] ..." 提取真实字段名
            if current_text[:4] in ("[S] ", "[V] ", "[T] "):
                current_name = current_text[4:]
            else:
                current_name = current_text  # 兜底（比如 "(No fields)"）

        self.field_combo.blockSignals(True)
        # 2. 清空并重新填充
        self.field_combo.clear()

        data = self.current_data
        if data is None:
            self.field_combo.blockSignals(False)
            self._populate_warp_combo()
            return
        point_data = data.GetPointData()
        fields = []  # 每项: (display_name, name, type)
        for i in range(point_data.GetNumberOfArrays()):
            arr: vtkAbstractArray = point_data.GetArray(i)
            name = arr.GetName()
            if not name:
                continue
            comps = arr.GetNumberOfComponents()
            if comps == 1:
                fields.append((f"[S] {name}", name, "scalar"))
            elif comps == 3:
                fields.append((f"[V] {name}", name, "vector"))
            elif comps == 9:
                fields.append((f"[T] {name}", name, "tensor"))

        # 排序：标量在前，向量次之，张量在后；同类型按名称排序
        kind_order = {"scalar": 0, "vector": 1, "tensor": 2}
        fields.sort(key=lambda x: (kind_order.get(x[2], 99), x[1]))

        # 3. 添加到 combo
        name_to_index = {}
        for idx, (display_name, name, _) in enumerate(fields):
            self.field_combo.addItem(display_name)
            name_to_index[name] = idx

        # 4. 恢复之前选中的字段（如果存在）
        if fields:
            target_index = 0  # 默认第一个
            if current_name and current_name in name_to_index:
                target_index = name_to_index[current_name]
            self.field_combo.setCurrentIndex(target_index)
            self.update_range_inputs()
        else:
            self.field_combo.addItem(tr("vts.no_fields"), "__NO_FIELDS__")
        self.field_combo.blockSignals(False)
        self._populate_warp_combo()

    def _populate_warp_combo(self) -> None:
        """Fill the Warp-By-Vector combo with the current 3-component fields.

        The first entry is always the localized "None" choice; when the
        dataset has no [V] fields the combo contains only that entry.
        """
        combo = getattr(self, "warp_combo", None)
        if combo is None:
            return
        previous = combo_value(combo) if combo.count() > 0 else ""
        vector_names: list[str] = []
        data = self.current_data
        if data is not None:
            point_data = data.GetPointData()
            if point_data is not None:
                for i in range(point_data.GetNumberOfArrays()):
                    arr = point_data.GetArray(i)
                    name = arr.GetName() if arr is not None else None
                    if name and arr.GetNumberOfComponents() == 3:
                        vector_names.append(name)
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(tr("vts.warp_none"), "")
        for name in sorted(vector_names):
            combo.addItem(f"[V] {name}", name)
        index = combo.findData(previous) if previous else 0
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.blockSignals(False)

    def _update_current_state_snapshot(self):
        """从当前控件读取值，更新状态快照（供后续恢复用）"""
        if not self.current_data:
            return

        cam = self.renderer.GetActiveCamera()
        self.camera_position = cam.GetPosition()
        self.camera_focal_point = cam.GetFocalPoint()
        self.camera_view_up = cam.GetViewUp()
        self.camera_distance = cam.GetDistance()

        self.field_selection = self.field_combo.currentText()
        self.colormap_selection = combo_value(self.colormap_combo)
        self.auto_range_enabled = self.auto_range_checkbox.isChecked()
        self.user_min_val = self.min_spin.value()
        self.user_max_val = self.max_spin.value()
        self.vis_mode = combo_value(self.vis_mode_combo)
        self.clip_axis = self.clip_axis_combo.currentText()
        self.clip_position = self.clip_slider.value()
        self.contour_levels_text = self.contour_levels_edit.text()
        self.opacity_value = self.opacity_slider.value() / 100.0
        self.show_axes = self.show_axes_checkbox.isChecked()
        self.show_bounds = self.show_bounds_checkbox.isChecked()
        self.show_colorbar = self.show_colorbar_checkbox.isChecked()
        self.show_with_boundary = self.show_with_boundary_checkbox.isChecked()
        self.arrow_color_rgb = self.arrow_color
        self.plot_line_enabled = self.plot_line_checkbox.isChecked()

    def _disable_for_auto_update(self, disable=True):
        """复用全禁用逻辑，但保持 auto_update_checkbox 可用"""
        self._disable_all_interactive_controls(disable)
        if disable:
            # 解禁 Auto Update 复选框，允许用户取消
            self.auto_update_checkbox.setEnabled(True)
        else:
            # 恢复时 _disable_all... 已恢复所有，但 Stop 为禁用状态
            self.stop_button.setDisabled(True)
            pass

    def _get_frame_delay_ms(self):
        """返回每帧之间的延迟（毫秒），可被子类或UI覆盖"""
        # 默认 20ms (50 FPS)，但可根据性能调整
        return 20

    def _save_scroll_position(self):
        """保存当前滚动位置"""
        scroll_bar = self._control_vertical_scroll_bar()
        self._saved_scroll_pos = scroll_bar.value() if scroll_bar is not None else 0

    def _restore_scroll_position(self):
        """恢复滚动位置"""
        scroll_bar = self._control_vertical_scroll_bar()
        if scroll_bar is not None:
            scroll_bar.setValue(getattr(self, "_saved_scroll_pos", 0))
