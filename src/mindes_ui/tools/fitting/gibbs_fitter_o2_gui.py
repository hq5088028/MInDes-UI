"""PySide6 dialog for one-variable binary Gibbs-energy polynomial fitting."""

from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import matplotlib

matplotlib.use("QtAgg")
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.backends.backend_qtagg import NavigationToolbar2QT as NavToolbar
from matplotlib.figure import Figure

from ...file_dialogs import DirectoryProvider, get_open_file_name
from ...i18n import active_language
from ..thermo_csv_mapping import select_thermo_csv_columns
from . import binary_fitter_core as core


def _text(key: str, **values: object) -> str:
    translations = {
        "title": ("Gibbs 能多项式拟合（二元）", "Binary Gibbs Energy Polynomial Fitter"),
        "load": ("导入 CSV…", "Load CSV…"),
        "no_file": ("未加载文件", "No file loaded"),
        "degree": ("多项式次数：", "Polynomial degree:"),
        "fit": ("拟合", "Fit"),
        "export_coeff": ("导出系数…", "Export coefficients…"),
        "export_data": ("导出数据与拟合结果…", "Export data and fit…"),
        "summary": ("拟合摘要", "Fit summary"),
        "no_fit": ("尚未拟合", "No fit yet"),
        "coefficients": ("系数", "Coefficients"),
        "curve": ("数据与拟合曲线", "Data and fitted curve"),
        "residual": ("残差", "Residuals"),
        "ready": ("请导入包含 x1, G 列的 CSV。", "Load a CSV containing x1 and G columns."),
        "select": ("选择二元 Gibbs 数据", "Select binary Gibbs data"),
        "csv_filter": ("CSV 文件 (*.csv);;所有文件 (*)", "CSV files (*.csv);;All files (*)"),
        "load_failed": ("导入失败", "Load failed"),
        "loaded": ("已加载 {count} 个数据点：{name}", "Loaded {count} points: {name}"),
        "missing": ("无数据", "No data"),
        "load_first": ("请先导入 CSV。", "Load a CSV first."),
        "fit_failed": ("拟合失败", "Fit failed"),
        "fit_ok": ("次数={degree} | 点数={points} | RMSE={rmse} | max|err|={max_err} | R²={r2}", "degree={degree} | points={points} | RMSE={rmse} | max|err|={max_err} | R²={r2}"),
        "run_first": ("请先执行拟合。", "Run the fit first."),
        "save_coeff": ("保存拟合系数", "Save fitted coefficients"),
        "save_data": ("保存数据与拟合结果", "Save data and fit"),
        "saved": ("已保存", "Saved"),
        "wrote": ("已写入 {path}", "Wrote {path}"),
        "save_failed": ("保存失败", "Save failed"),
        "raw_title": ("二元 Gibbs 原始数据", "Raw binary Gibbs data"),
        "fit_title": ("二元 Gibbs 多项式拟合（次数 {degree}）", "Binary Gibbs polynomial fit (degree {degree})"),
        "residual_title": ("残差（数据 - 拟合）", "Residuals (data - fit)"),
        "residual_axis": ("G 数据 - G 拟合", "G data - G fit"),
    }
    chinese = active_language() in {"zh_CN", "zh_TW"}
    template = translations[key][0 if chinese else 1]
    return template.format(**values)


class BinaryFitterDialog(QDialog):
    """Binary polynomial fitter with curve and residual plots."""

    def __init__(
        self,
        parent=None,
        *,
        directory_provider: DirectoryProvider | None = None,
    ) -> None:
        super().__init__(parent)
        self.directory_provider = directory_provider
        self.frame: pd.DataFrame | None = None
        self.csv_path: str | None = None
        self.fit_result: core.BinaryFitResult | None = None
        self.setWindowTitle(_text("title"))
        self.setWindowFlag(Qt.WindowType.Window, True)
        self._set_adaptive_size(parent)
        self._build_ui()
        self._render_empty()

    def _set_adaptive_size(self, parent) -> None:
        screen = QGuiApplication.primaryScreen().availableGeometry()
        width = min(max(980, int(screen.width() * 0.7)), screen.width() - 40)
        height = min(max(680, int(screen.height() * 0.72)), screen.height() - 60)
        self.resize(width, height)
        if parent is not None:
            geometry = parent.geometry()
            self.move(
                geometry.x() + (geometry.width() - width) // 2,
                geometry.y() + (geometry.height() - height) // 2,
            )

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        controls = QHBoxLayout()
        root.addLayout(controls)
        self.load_button = QPushButton(_text("load"))
        self.load_button.clicked.connect(self.on_load_csv)
        controls.addWidget(self.load_button)
        self.file_label = QLabel(_text("no_file"))
        controls.addWidget(self.file_label, 1)
        controls.addWidget(QLabel(_text("degree")))
        self.degree_spin = QSpinBox()
        self.degree_spin.setRange(0, 20)
        self.degree_spin.setValue(4)
        controls.addWidget(self.degree_spin)
        self.fit_button = QPushButton(_text("fit"))
        self.fit_button.clicked.connect(self.on_fit)
        controls.addWidget(self.fit_button)
        self.export_coeff_button = QPushButton(_text("export_coeff"))
        self.export_coeff_button.clicked.connect(self.on_export_coefficients)
        controls.addWidget(self.export_coeff_button)
        self.export_data_button = QPushButton(_text("export_data"))
        self.export_data_button.clicked.connect(self.on_export_data)
        controls.addWidget(self.export_data_button)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(splitter, 1)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        summary_group = QGroupBox(_text("summary"))
        summary_layout = QVBoxLayout(summary_group)
        self._no_fit_text = _text("no_fit")
        self.summary_label = QLabel(self._no_fit_text)
        self.summary_label.setWordWrap(True)
        summary_layout.addWidget(self.summary_label)
        left_layout.addWidget(summary_group)
        coefficient_group = QGroupBox(_text("coefficients"))
        coefficient_layout = QVBoxLayout(coefficient_group)
        self.coefficient_table = QTableWidget(0, 2)
        self.coefficient_table.setHorizontalHeaderLabels(["i (x1)", "coefficient"])
        self.coefficient_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.coefficient_table.verticalHeader().setVisible(False)
        self.coefficient_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        coefficient_layout.addWidget(self.coefficient_table)
        left_layout.addWidget(coefficient_group, 1)
        splitter.addWidget(left)

        self.plot_tabs = QTabWidget()
        curve_widget, self.curve_figure, self.curve_axes, self.curve_canvas = self._plot_tab()
        residual_widget, self.residual_figure, self.residual_axes, self.residual_canvas = self._plot_tab()
        self.plot_tabs.addTab(curve_widget, _text("curve"))
        self.plot_tabs.addTab(residual_widget, _text("residual"))
        splitter.addWidget(self.plot_tabs)
        splitter.setSizes([340, 700])

        self.status_label = QLabel(_text("ready"))
        self.status_label.setStyleSheet(
            "padding:4px; background:#f0f0f0; border-top:1px solid #aaa;"
        )
        root.addWidget(self.status_label)

    def _plot_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        figure = Figure(figsize=(6, 5))
        axes = figure.add_subplot(111)
        canvas = FigureCanvas(figure)
        layout.addWidget(NavToolbar(canvas, widget))
        layout.addWidget(canvas)
        return widget, figure, axes, canvas

    def _render_empty(self) -> None:
        for axes, canvas in (
            (self.curve_axes, self.curve_canvas),
            (self.residual_axes, self.residual_canvas),
        ):
            axes.clear()
            axes.set_xlabel("x1")
            axes.set_ylabel("G")
            axes.grid(True, alpha=0.25)
            canvas.draw_idle()

    def on_load_csv(self) -> None:
        path, _selected_filter = get_open_file_name(
            self, _text("select"), _text("csv_filter"), self.directory_provider
        )
        if not path:
            return
        try:
            mapped = select_thermo_csv_columns(path, "binary", self)
            if mapped is None:
                return
            frame = core.validate_frame(mapped.frame)
        except Exception as exc:
            QMessageBox.critical(self, _text("load_failed"), str(exc))
            return
        self._set_frame(frame, path)

    def _set_frame(self, frame: pd.DataFrame, path: str) -> None:
        self.frame = frame
        self.csv_path = path
        self.fit_result = None
        self.file_label.setText(os.path.basename(path))
        self.summary_label.setText(self._no_fit_text)
        self.coefficient_table.setRowCount(0)
        self.status_label.setText(
            _text("loaded", count=len(frame), name=os.path.basename(path))
        )
        self._render_raw()

    def _render_raw(self) -> None:
        self.curve_axes.clear()
        if self.frame is not None:
            self.curve_axes.scatter(self.frame["x1"], self.frame["G"], color="black", s=18)
        self.curve_axes.set_xlabel("x1")
        self.curve_axes.set_ylabel("G")
        self.curve_axes.set_title(_text("raw_title"))
        self.curve_axes.grid(True, alpha=0.25)
        self.curve_canvas.draw_idle()
        self.residual_axes.clear()
        self.residual_canvas.draw_idle()

    def on_fit(self) -> None:
        if self.frame is None:
            QMessageBox.information(self, _text("missing"), _text("load_first"))
            return
        try:
            self.fit_result = core.fit(self.frame, self.degree_spin.value())
        except Exception as exc:
            QMessageBox.critical(self, _text("fit_failed"), str(exc))
            return
        self._refresh_summary()
        self._refresh_coefficients()
        self._refresh_plots()

    def _refresh_summary(self) -> None:
        if self.fit_result is None:
            return
        result = self.fit_result
        summary = _text(
            "fit_ok",
            degree=result.degree,
            points=result.n_points,
            rmse=f"{result.rmse:.6g}",
            max_err=f"{result.max_abs_err:.6g}",
            r2=f"{result.r2:.8f}",
        )
        self.summary_label.setText(summary + "\n\n" + result.formula_string())
        self.status_label.setText(summary)

    def _refresh_coefficients(self) -> None:
        self.coefficient_table.setRowCount(0)
        if self.fit_result is None:
            return
        for exponent, coefficient in enumerate(self.fit_result.coeffs):
            row = self.coefficient_table.rowCount()
            self.coefficient_table.insertRow(row)
            self.coefficient_table.setItem(row, 0, QTableWidgetItem(str(exponent)))
            self.coefficient_table.setItem(
                row, 1, QTableWidgetItem(f"{coefficient:+.8e}")
            )

    def _refresh_plots(self) -> None:
        if self.frame is None or self.fit_result is None:
            return
        x_data = self.frame["x1"].to_numpy(float)
        g_data = self.frame["G"].to_numpy(float)
        grid = np.linspace(float(x_data.min()), float(x_data.max()), 500)
        fitted_grid = core.predict(self.fit_result, grid)
        fitted_data = core.predict(self.fit_result, x_data)
        residual = g_data - fitted_data

        self.curve_axes.clear()
        self.curve_axes.scatter(x_data, g_data, color="black", s=18, label="data")
        self.curve_axes.plot(grid, fitted_grid, color="tab:blue", label="fit")
        self.curve_axes.set_xlabel("x1")
        self.curve_axes.set_ylabel("G")
        self.curve_axes.set_title(_text("fit_title", degree=self.fit_result.degree))
        self.curve_axes.grid(True, alpha=0.25)
        self.curve_axes.legend()
        self.curve_figure.tight_layout()
        self.curve_canvas.draw_idle()

        self.residual_axes.clear()
        self.residual_axes.axhline(0.0, color="black", linewidth=1.0)
        self.residual_axes.scatter(x_data, residual, color="tab:red", s=20)
        self.residual_axes.set_xlabel("x1")
        self.residual_axes.set_ylabel(_text("residual_axis"))
        self.residual_axes.set_title(_text("residual_title"))
        self.residual_axes.grid(True, alpha=0.25)
        self.residual_figure.tight_layout()
        self.residual_canvas.draw_idle()

    def on_export_coefficients(self) -> None:
        if self.fit_result is None:
            QMessageBox.information(self, _text("missing"), _text("run_first"))
            return
        path, _selected_filter = QFileDialog.getSaveFileName(
            self, _text("save_coeff"), "coefficients_binary.csv", _text("csv_filter")
        )
        if not path:
            return
        try:
            core.coeff_table(self.fit_result).to_csv(path, index=False)
            QMessageBox.information(self, _text("saved"), _text("wrote", path=path))
        except Exception as exc:
            QMessageBox.critical(self, _text("save_failed"), str(exc))

    def on_export_data(self) -> None:
        if self.frame is None or self.fit_result is None:
            QMessageBox.information(self, _text("missing"), _text("run_first"))
            return
        path, _selected_filter = QFileDialog.getSaveFileName(
            self, _text("save_data"), "data_vs_fit_binary.csv", _text("csv_filter")
        )
        if not path:
            return
        try:
            x1 = self.frame["x1"].to_numpy(float)
            data = self.frame["G"].to_numpy(float)
            fitted = core.predict(self.fit_result, x1)
            pd.DataFrame(
                {"x1": x1, "G_data": data, "G_fit": fitted, "residual": data - fitted}
            ).to_csv(path, index=False)
            QMessageBox.information(self, _text("saved"), _text("wrote", path=path))
        except Exception as exc:
            QMessageBox.critical(self, _text("save_failed"), str(exc))


def main() -> None:
    application = QApplication.instance() or QApplication(sys.argv)
    dialog = BinaryFitterDialog()
    dialog.show()
    sys.exit(application.exec())


if __name__ == "__main__":
    main()
