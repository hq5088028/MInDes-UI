"""PySide6 dialog for two-phase common tangents in a binary system."""

from __future__ import annotations

import os
import sys
from typing import Callable

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

import matplotlib

matplotlib.use("QtAgg")
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.backends.backend_qtagg import NavigationToolbar2QT as NavToolbar
from matplotlib.figure import Figure

from ...file_dialogs import DirectoryProvider, get_open_file_name
from ...i18n import active_language
from ..thermo_csv_mapping import select_thermo_csv_columns
from .common_tangent_o2_core import (
    BinaryTangentResult,
    LinearInterpolator1D,
    compute_common_tangents,
    phase_fraction,
    validate_binary_frame,
)


def _text(key: str, **values: object) -> str:
    translations = {
        "title": ("两相 Gibbs 公切线查看器（二元 A-B）", "Two-phase Gibbs common-tangent viewer (binary A-B)"),
        "load_alpha": ("导入 α 相 CSV…", "Load phase α CSV…"),
        "load_beta": ("导入 β 相 CSV…", "Load phase β CSV…"),
        "demo": ("演示数据", "demo data"),
        "none": ("未加载", "not loaded"),
        "resolution": ("网格分辨率：", "Grid resolution:"),
        "compute": ("计算公切线", "Compute common tangent"),
        "overall": ("总组成", "Overall composition"),
        "update": ("更新相分数", "Update fractions"),
        "ready": ("请导入两相的 x1, G CSV 数据。", "Load x1, G CSV data for both phases."),
        "select": ("选择二元 Gibbs 数据", "Select binary Gibbs data"),
        "csv_filter": ("CSV 文件 (*.csv);;所有文件 (*)", "CSV files (*.csv);;All files (*)"),
        "load_failed": ("导入失败", "Load failed"),
        "missing": ("缺少数据", "Missing data"),
        "load_both": ("请先导入 α 和 β 两相数据。", "Load both phase α and phase β data first."),
        "compute_failed": ("计算失败", "Computation failed"),
        "plot_title": ("二元 Gibbs 曲线与公切线", "Binary Gibbs curves and common tangents"),
        "no_tangent": ("当前网格未检测到跨相公切线。", "No cross-phase common tangent was detected on this grid."),
        "outside": ("x1={x1} 不在任何检测到的两相区间内。", "x1={x1} is outside every detected two-phase interval."),
        "result": ("x1={x1} | α 端点={xa}，β 端点={xb} | fα={fa}，fβ={fb} | 网格步长={step}", "x1={x1} | α endpoint={xa}, β endpoint={xb} | fα={fa}, fβ={fb} | grid step={step}"),
    }
    chinese = active_language() in {"zh_CN", "zh_TW"}
    template = translations[key][0 if chinese else 1]
    return template.format(**values)


def Ga_default(x1: np.ndarray | float) -> np.ndarray:
    values = np.asarray(x1, dtype=float)
    return (values - 0.2) ** 2


def Gb_default(x1: np.ndarray | float) -> np.ndarray:
    values = np.asarray(x1, dtype=float)
    return (values - 0.8) ** 2


class BinaryCommonTangentDialog(QDialog):
    """Matplotlib-only binary common-tangent dialog."""

    def __init__(
        self,
        phase_a: Callable[[np.ndarray], np.ndarray] | None = None,
        phase_b: Callable[[np.ndarray], np.ndarray] | None = None,
        parent=None,
        n_init: int = 400,
        directory_provider: DirectoryProvider | None = None,
    ) -> None:
        super().__init__(parent)
        self.directory_provider = directory_provider
        self.phase_a = phase_a
        self.phase_b = phase_b
        self._source_a = _text("demo") if phase_a is not None else _text("none")
        self._source_b = _text("demo") if phase_b is not None else _text("none")
        self.result: BinaryTangentResult | None = None
        self.setWindowTitle(_text("title"))
        self.setWindowFlag(Qt.WindowType.Window, True)
        self._set_adaptive_size(parent)
        self._build_ui(n_init)
        self._draw_empty()
        if self.phase_a is not None and self.phase_b is not None:
            self.on_compute()

    def _set_adaptive_size(self, parent) -> None:
        screen = QGuiApplication.primaryScreen().availableGeometry()
        width = min(max(900, int(screen.width() * 0.65)), screen.width() - 40)
        height = min(max(650, int(screen.height() * 0.7)), screen.height() - 60)
        self.resize(width, height)
        if parent is not None:
            geometry = parent.geometry()
            self.move(
                geometry.x() + (geometry.width() - width) // 2,
                geometry.y() + (geometry.height() - height) // 2,
            )

    def _build_ui(self, n_init: int) -> None:
        root = QVBoxLayout(self)
        controls = QHBoxLayout()
        root.addLayout(controls)

        self.load_alpha_button = QPushButton(_text("load_alpha"))
        self.load_beta_button = QPushButton(_text("load_beta"))
        self.load_alpha_button.clicked.connect(lambda: self.on_load_csv("alpha"))
        self.load_beta_button.clicked.connect(lambda: self.on_load_csv("beta"))
        controls.addWidget(self.load_alpha_button)
        controls.addWidget(self.load_beta_button)

        self.source_label = QLabel(f"α: {self._source_a}    β: {self._source_b}")
        controls.addWidget(self.source_label, 1)
        controls.addWidget(QLabel(_text("resolution")))
        self.resolution_spin = QSpinBox()
        self.resolution_spin.setRange(20, 2000)
        self.resolution_spin.setValue(n_init)
        controls.addWidget(self.resolution_spin)
        self.compute_button = QPushButton(_text("compute"))
        self.compute_button.clicked.connect(self.on_compute)
        controls.addWidget(self.compute_button)

        self.figure = Figure(figsize=(8, 5))
        self.axes = self.figure.add_subplot(111)
        self.canvas = FigureCanvas(self.figure)
        root.addWidget(NavToolbar(self.canvas, self))
        root.addWidget(self.canvas, 1)

        composition_group = QGroupBox(_text("overall"))
        composition_layout = QHBoxLayout(composition_group)
        composition_layout.addWidget(QLabel("x1:"))
        self.composition_spin = QDoubleSpinBox()
        self.composition_spin.setRange(0.0, 1.0)
        self.composition_spin.setDecimals(4)
        self.composition_spin.setSingleStep(0.01)
        self.composition_spin.setValue(0.5)
        composition_layout.addWidget(self.composition_spin)
        self.update_button = QPushButton(_text("update"))
        self.update_button.clicked.connect(self.on_update_fraction)
        composition_layout.addWidget(self.update_button)
        composition_layout.addStretch(1)
        root.addWidget(composition_group)

        self.status_label = QLabel(_text("ready"))
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet(
            "font-weight:bold; padding:6px; background:#eef; border:1px solid #99c;"
        )
        root.addWidget(self.status_label)

    def _draw_empty(self) -> None:
        self.axes.clear()
        self.axes.set_xlabel("x1")
        self.axes.set_ylabel("G")
        self.axes.set_xlim(0.0, 1.0)
        self.axes.grid(True, alpha=0.25)
        self.canvas.draw_idle()

    def on_load_csv(self, phase: str) -> None:
        path, _selected_filter = get_open_file_name(
            self, _text("select"), _text("csv_filter"), self.directory_provider
        )
        if not path:
            return
        try:
            mapped = select_thermo_csv_columns(path, "binary", self)
            if mapped is None:
                return
            frame = validate_binary_frame(mapped.frame)
            interpolation = LinearInterpolator1D(frame["x1"], frame["G"])
        except Exception as exc:
            QMessageBox.critical(self, _text("load_failed"), str(exc))
            return
        self._set_phase_source(phase, interpolation, os.path.basename(path))

    def _set_phase_source(
        self,
        phase: str,
        function: Callable[[np.ndarray], np.ndarray],
        source: str,
    ) -> None:
        if phase == "alpha":
            self.phase_a = function
            self._source_a = source
        elif phase == "beta":
            self.phase_b = function
            self._source_b = source
        else:
            raise ValueError(f"Unknown phase {phase!r}.")
        self.result = None
        self.source_label.setText(f"α: {self._source_a}    β: {self._source_b}")
        self.status_label.setText(_text("ready"))
        self._draw_empty()

    def on_compute(self) -> None:
        if self.phase_a is None or self.phase_b is None:
            QMessageBox.information(self, _text("missing"), _text("load_both"))
            return
        try:
            self.result = compute_common_tangents(
                self.phase_a, self.phase_b, self.resolution_spin.value()
            )
        except Exception as exc:
            QMessageBox.critical(self, _text("compute_failed"), str(exc))
            return
        self._draw_result()
        self.on_update_fraction()

    def _draw_result(self) -> None:
        if self.result is None:
            return
        self.axes.clear()
        self.axes.plot(self.result.grid, self.result.phase_a_values, label="α", color="tab:blue")
        self.axes.plot(self.result.grid, self.result.phase_b_values, label="β", color="tab:red")
        for index, tangent in enumerate(self.result.tangents):
            self.axes.plot(
                [tangent.x_alpha, tangent.x_beta],
                [tangent.g_alpha, tangent.g_beta],
                color="black",
                linewidth=1.6,
                label="common tangent" if index == 0 else None,
            )
            self.axes.scatter(
                [tangent.x_alpha, tangent.x_beta],
                [tangent.g_alpha, tangent.g_beta],
                c=["tab:blue", "tab:red"],
                zorder=4,
            )
        self._overall_line = self.axes.axvline(
            self.composition_spin.value(), color="limegreen", linestyle="--", linewidth=1.5
        )
        self.axes.set_xlim(0.0, 1.0)
        self.axes.set_xlabel("x1")
        self.axes.set_ylabel("G")
        self.axes.set_title(_text("plot_title"))
        self.axes.grid(True, alpha=0.25)
        self.axes.legend()
        self.figure.tight_layout()
        self.canvas.draw_idle()
        if not self.result.tangents:
            self.status_label.setText(_text("no_tangent"))

    def on_update_fraction(self) -> None:
        if self.result is None:
            return
        x_total = self.composition_spin.value()
        if hasattr(self, "_overall_line"):
            self._overall_line.set_xdata([x_total, x_total])
        split = phase_fraction(x_total, self.result.tangents)
        if split is None:
            self.status_label.setText(_text("outside", x1=f"{x_total:.4f}"))
        else:
            tangent, fraction_alpha, fraction_beta = split
            self.status_label.setText(
                _text(
                    "result",
                    x1=f"{x_total:.4f}",
                    xa=f"{tangent.x_alpha:.4f}",
                    xb=f"{tangent.x_beta:.4f}",
                    fa=f"{fraction_alpha:.4f}",
                    fb=f"{fraction_beta:.4f}",
                    step=f"{self.result.grid_resolution:.5g}",
                )
            )
        self.canvas.draw_idle()


def main() -> None:
    application = QApplication.instance() or QApplication(sys.argv)
    dialog = BinaryCommonTangentDialog(Ga_default, Gb_default)
    dialog.show()
    sys.exit(application.exec())


if __name__ == "__main__":
    main()
