# Tools/CommonTangentTools/common_tangent_o3_gui.py
"""
两相吉布斯自由能公切线: PySide6 + Matplotlib 二维交互 GUI.

三元体系 A-B-C (x1 + x2 + x3 = 1), 两相 alpha 和 beta,
固定温度下的两个吉布斯自由能曲面 G_alpha(x1,x2), G_beta(x1,x2).

用法:
  1) 独立运行:  python common_tangent_o3_gui.py
  2) 作为子对话框: CommonTangentDialog(parent).exec()

CSV 文件格式: 三列 x1, x2, G (表头可有可无), 要求 x1>=0, x2>=0, x1+x2<=1.

依赖: PySide6, numpy, pandas, matplotlib.
"""

from __future__ import annotations

import os
import sys
import numpy as np
import pandas as pd

try:
    from .common_tangent_core import (
        LinearTriangleInterpolator,
        PhaseTable,
        compute_common_tangent as _core_compute_common_tangent,
        lower_hull_simplices as _core_lower_hull_simplices,
        phase_fraction as _core_phase_fraction,
        triangle_grid as _core_triangle_grid,
    )
except ImportError:  # Support direct execution from this directory.
    from .common_tangent_core import (
        LinearTriangleInterpolator,
        PhaseTable,
        compute_common_tangent as _core_compute_common_tangent,
        lower_hull_simplices as _core_lower_hull_simplices,
        phase_fraction as _core_phase_fraction,
        triangle_grid as _core_triangle_grid,
    )

from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QDoubleSpinBox,
    QSpinBox,
    QPushButton,
    QMessageBox,
    QGroupBox,
    QComboBox,
    QTableWidget,
    QTableWidgetItem,
)
from PySide6.QtCore import Qt, QTimer

from matplotlib.figure import Figure

from ...file_dialogs import DirectoryProvider, get_open_file_name
from ..thermo_csv_mapping import MappedThermoCsv, select_thermo_csv_columns

from ...i18n import tr
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.backends.backend_qt import NavigationToolbar2QT as NavToolbar
from PySide6.QtGui import QGuiApplication


def phase_table_from_mapped(mapped: MappedThermoCsv, label: str = "") -> PhaseTable:
    """Build a validated phase table from a confirmed CSV column mapping."""
    components = mapped.component_names
    compositions = np.column_stack(
        [
            pd.to_numeric(mapped.frame[name], errors="coerce").to_numpy(float)
            for name in components
        ]
    )
    gibbs = pd.to_numeric(
        mapped.frame[mapped.energy_column], errors="coerce"
    ).to_numpy(float)
    return PhaseTable(components, compositions, gibbs, label)


# =============================================================
# 数据源抽象 (原样保留)
# =============================================================
class PhaseGFunction:
    def __init__(self, func, label="", meta=None):
        self._func = func
        self.label = label
        self.meta = meta or {}

    def __call__(self, x1, x2):
        return self._func(x1, x2)

    @classmethod
    def from_callable(cls, func, label=""):
        return cls(func, label=label, meta={"source": "callable"})

    @classmethod
    def from_table(cls, x1, x2, G, label=""):
        x1 = np.asarray(x1, float)
        x2 = np.asarray(x2, float)
        G = np.asarray(G, float)
        if not (len(x1) == len(x2) == len(G)):
            raise ValueError("x1, x2, G must have same length")
        interpolator = LinearTriangleInterpolator(x1, x2, G)

        def _f(a, b):
            a = np.atleast_1d(a).astype(float)
            b = np.atleast_1d(b).astype(float)
            return interpolator(a, b)

        finite = np.isfinite(x1) & np.isfinite(x2) & np.isfinite(G)
        meta = {
            "source": "table",
            "n_points": int(finite.sum()),
            "x1_range": (float(x1[finite].min()), float(x1[finite].max())),
            "x2_range": (float(x2[finite].min()), float(x2[finite].max())),
            "G_range": (float(G[finite].min()), float(G[finite].max())),
        }
        return cls(_f, label=label, meta=meta)


def load_csv_phase_table(path, parent=None, label=""):
    mapped = select_thermo_csv_columns(path, "phase_table", parent)
    if mapped is None:
        return None
    return phase_table_from_mapped(mapped, label)


def load_csv_phase(path, label=""):
    try:
        df = pd.read_csv(path)
        if df.shape[1] < 3:
            raise ValueError("CSV must have at least 3 columns")
        cols_lower = [str(c).strip().lower() for c in df.columns]
        if (
            "x1" in cols_lower
            and "x2" in cols_lower
            and ("g" in cols_lower or "gibbs" in cols_lower)
        ):
            x1 = df.iloc[:, cols_lower.index("x1")].to_numpy(float)
            x2 = df.iloc[:, cols_lower.index("x2")].to_numpy(float)
            g_idx = (
                cols_lower.index("g")
                if "g" in cols_lower
                else cols_lower.index("gibbs")
            )
            G = df.iloc[:, g_idx].to_numpy(float)
        else:
            df = pd.read_csv(path, header=None)
            x1 = df.iloc[:, 0].to_numpy(float)
            x2 = df.iloc[:, 1].to_numpy(float)
            G = df.iloc[:, 2].to_numpy(float)
    except Exception as e:
        raise ValueError(f"Failed to read CSV: {e}")

    if np.any(x1 < -1e-6) or np.any(x2 < -1e-6) or np.any(x1 + x2 > 1.0 + 1e-6):
        raise ValueError(
            "CSV contains points outside the ternary simplex. "
            "Require x1>=0, x2>=0, x1+x2<=1."
        )
    return PhaseGFunction.from_table(x1, x2, G, label=label)


# =============================================================
# 核心算法 (原样保留)
# =============================================================
def triangle_grid(n):
    return _core_triangle_grid(n)


def lower_hull_simplices(points3d):
    return _core_lower_hull_simplices(points3d)


def compute_common_tangent(Ga_func, Gb_func, n=60):
    return _core_compute_common_tangent(Ga_func, Gb_func, n)


def phase_fraction(x_total, tie_segments_xy):
    return _core_phase_fraction(x_total, tie_segments_xy)


# =============================================================
# 主对话框
# =============================================================
class CommonTangentDialog(QDialog):
    """两相吉布斯自由能公切面浏览器 (三元体系 A-B-C).

    Parameters
    ----------
    Ga_func, Gb_func : callable 或 PhaseGFunction, 可选
        两相的 G(x1, x2) 函数. 若为 None, 需用户通过 GUI 导入 CSV.
    parent : QWidget, 可选
    n_init : int
        初始网格细度.
    """

    def __init__(
        self,
        Ga_func=None,
        Gb_func=None,
        parent=None,
        n_init=60,
        directory_provider: DirectoryProvider | None = None,
    ):
        super().__init__(parent)
        self.directory_provider = directory_provider
        self.phase_table_a = None
        self.phase_table_b = None
        self.section_a = None
        self.section_b = None
        self.component_names = ("x1", "x2", "x3")
        self.active_components = self.component_names
        self.phase_a = self._wrap(Ga_func, "alpha") if Ga_func else None
        self.phase_b = self._wrap(Gb_func, "beta") if Gb_func else None
        self.tangent_result = None
        self._csv_load_in_progress = False

        self.setWindowTitle(tr("tangent.title"))
        self.setWindowFlag(Qt.WindowType.Window, True)  # 允许最大化/最小化按钮
        self._set_adaptive_dialog_size(parent)
        self._closing = False
        self._build_ui(n_init)
        self._pending_initial_compute = (
            self.phase_a is not None and self.phase_b is not None
        )

    def _set_adaptive_dialog_size(self, parent):
        screen = QGuiApplication.primaryScreen().availableGeometry()

        if parent is not None:
            pg = parent.geometry()

            # 相对父窗口放大一点，但不超过父窗口
            w = int(pg.width() * 0.9)
            h = int(pg.height() * 0.9)

            # 同时不超过屏幕可用区域
            w = min(w, screen.width() - 40)
            h = min(h, screen.height() - 60)

            # 下限，避免太小
            w = max(w, 980)
            h = max(h, 680)

            self.resize(w, h)

            # 居中到父窗口
            x = pg.x() + (pg.width() - w) // 2
            y = pg.y() + (pg.height() - h) // 2
            x = max(screen.x(), min(x, screen.right() - w))
            y = max(screen.y(), min(y, screen.bottom() - h))
            self.move(x, y)
        else:
            w = int(screen.width() * 0.7)
            h = int(screen.height() * 0.7)
            w = max(1000, min(w, 1600))
            h = max(700, min(h, 1000))
            self.resize(w, h)

    @staticmethod
    def _wrap(f, label):
        return (
            f
            if isinstance(f, PhaseGFunction)
            else PhaseGFunction.from_callable(f, label=label)
        )

    def _fixed_table_values(self):
        result = {}
        for row in range(self.fixed_table.rowCount()):
            name_item = self.fixed_table.item(row, 0)
            if name_item is None:
                continue
            name = name_item.text()
            try:
                value_item = self.fixed_table.item(row, 1)
                tolerance_item = self.fixed_table.item(row, 2)
                if value_item is None or tolerance_item is None:
                    continue
                result[name] = (
                    float(value_item.text()),
                    float(tolerance_item.text()),
                )
            except (AttributeError, ValueError) as exc:
                raise ValueError(
                    f"Fixed value and tolerance for {name} must be numbers."
                ) from exc
        return result

    def _refresh_fixed_rows(self, *_):
        if getattr(self, "_updating_section", False):
            return
        try:
            previous = self._fixed_table_values()
        except ValueError:
            previous = {}
        active = {combo.currentText() for combo in self.active_combos}
        fixed = [name for name in self.component_names if name not in active]
        self.fixed_table.setRowCount(len(fixed))
        for row, name in enumerate(fixed):
            value, tolerance = previous.get(name, (0.0, 1e-6))
            name_item = QTableWidgetItem(name)
            name_item.setFlags(name_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.fixed_table.setItem(row, 0, name_item)
            self.fixed_table.setItem(row, 1, QTableWidgetItem(f"{value:.8g}"))
            self.fixed_table.setItem(row, 2, QTableWidgetItem(f"{tolerance:.8g}"))

    def _configure_component_ui(self, components):
        self.component_names = tuple(components)
        self._updating_section = True
        for index, combo in enumerate(self.active_combos):
            combo.clear()
            combo.addItems(self.component_names)
            combo.setCurrentIndex(min(index, len(self.component_names) - 1))
        self._updating_section = False
        self._refresh_fixed_rows()
        self._update_dynamic_labels()

    def _apply_section(self, *, compute=True):
        active = tuple(combo.currentText() for combo in self.active_combos)
        if len(set(active)) != 3:
            QMessageBox.warning(
                self, tr("tangent.section"), tr("tangent.choose_distinct")
            )
            return
        self.active_components = active
        if self.phase_table_a is not None or self.phase_table_b is not None:
            if self.phase_table_a is None or self.phase_table_b is None:
                QMessageBox.information(
                    self, tr("tangent.section"), tr("tangent.load_both")
                )
                return
            try:
                values = self._fixed_table_values()
                fixed = {name: pair[0] for name, pair in values.items()}
                tolerances = {name: pair[1] for name, pair in values.items()}
                self.section_a = self.phase_table_a.section(active, fixed, tolerances)
                self.section_b = self.phase_table_b.section(active, fixed, tolerances)
            except Exception as exc:
                QMessageBox.critical(self, tr("tangent.invalid_section"), str(exc))
                return
            self.phase_a, self.phase_b = self.section_a, self.section_b
        self._update_dynamic_labels()
        total = self.section_a.active_total if self.section_a is not None else 1.0
        self.spin_x1.setValue(0.5 * total)
        self.spin_x2.setValue(0.2 * total)
        if compute:
            self.on_compute()
        else:
            self.tangent_result = None
            self.lbl_result.setText(tr("tangent.status.begin"))
            self._init_2d_empty()

    def _update_dynamic_labels(self):
        a, b, c = self.active_components
        if hasattr(self, "lbl_input_a"):
            self.lbl_input_a.setText(f"{a}:")
            self.lbl_input_b.setText(f"{b}:")
            total = self.section_a.active_total if self.section_a is not None else 1.0
            self.inp_group.setTitle(
                tr(
                    "tangent.input_composition_dynamic",
                    c=c,
                    total=f"{total:.4g}",
                    a=a,
                    b=b,
                )
            )
            for spin in (self.spin_x1, self.spin_x2):
                spin.setRange(0.0, total)
        if hasattr(self, "ax2d"):
            self._init_2d_empty()

    # --------- UI ---------
    def _build_ui(self, n_init):
        from PySide6.QtWidgets import QSizePolicy

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        banner = QLabel(tr("tangent.banner"))
        banner.setStyleSheet(
            "background:#fff8dc; padding:6px; border:1px solid #d2b48c;font-size:12px;"
        )
        banner.setWordWrap(True)
        banner.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        root.addWidget(banner)

        section_group = QGroupBox(tr("tangent.multicomponent"))
        section_layout = QVBoxLayout(section_group)
        active_row = QHBoxLayout()
        section_layout.addLayout(active_row)
        self.active_combos = []
        for index in range(3):
            combo = QComboBox()
            combo.addItems(self.component_names)
            combo.setCurrentIndex(index)
            active_row.addWidget(QLabel(tr("tangent.active_component", index=index + 1)))
            active_row.addWidget(combo)
            self.active_combos.append(combo)
            combo.currentTextChanged.connect(self._refresh_fixed_rows)
        self.btn_apply_section = QPushButton(tr("tangent.apply_section"))
        self.btn_apply_section.clicked.connect(self._apply_section)
        active_row.addWidget(self.btn_apply_section)
        active_row.addStretch()
        self.fixed_table = QTableWidget(0, 3)
        self.fixed_table.setHorizontalHeaderLabels(
            [
                tr("tangent.fixed_component"),
                tr("common.value"),
                tr("tangent.tolerance"),
            ]
        )
        self.fixed_table.verticalHeader().setVisible(False)
        self.fixed_table.setMaximumHeight(130)
        section_layout.addWidget(self.fixed_table)
        self.section_group = section_group
        root.addWidget(section_group)

        # 单一二维组成图区域
        self.matplotlib_holder = QWidget()
        self.matplotlib_holder.setAutoFillBackground(True)
        self.matplotlib_holder.setStyleSheet("background: white;")

        plot_layout = QVBoxLayout(self.matplotlib_holder)
        plot_layout.setContentsMargins(0, 0, 0, 0)
        plot_layout.setSpacing(0)

        self.fig = Figure(figsize=(1, 1))
        self.fig.patch.set_facecolor("white")
        self.ax2d = self.fig.add_subplot(111)
        self.ax2d.set_facecolor("white")
        self.fig.subplots_adjust(left=0.12, right=0.96, bottom=0.10, top=0.92)

        self.canvas = FigureCanvas(self.fig)
        self.canvas.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.canvas.setMinimumSize(100, 100)
        self.canvas.setAutoFillBackground(True)
        self.canvas.setStyleSheet("background: white;")

        self.nav_toolbar = NavToolbar(self.canvas, self.matplotlib_holder)
        self.nav_toolbar.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )

        plot_layout.addWidget(self.nav_toolbar)
        plot_layout.addWidget(self.canvas, stretch=1)
        root.addWidget(self.matplotlib_holder, stretch=1)

        # 初始化一张空白 2D 图，避免 stale pixel buffer
        self._init_2d_empty()

        # ---- 底部控件行 ----
        self.ctrl_bar = QWidget()
        ctrl_bar = self.ctrl_bar
        ctrl_bar.setAutoFillBackground(True)
        ctrl_bar.setStyleSheet("background: white;")
        ctrl_bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        ctrl_row = QHBoxLayout(ctrl_bar)
        ctrl_row.setContentsMargins(0, 0, 0, 0)

        io_group = QGroupBox(tr("tangent.data_import"))
        io_lay = QHBoxLayout(io_group)
        self.btn_load_a = QPushButton(tr("tangent.import_alpha"))
        self.btn_load_b = QPushButton(tr("tangent.import_beta"))
        self.btn_load_a.clicked.connect(lambda: self.on_load_csv("alpha"))
        self.btn_load_b.clicked.connect(lambda: self.on_load_csv("beta"))
        self.lbl_src_a = QLabel("α: <i>demo</i>" if self.phase_a else "α: —")
        self.lbl_src_b = QLabel("β: <i>demo</i>" if self.phase_b else "β: —")
        self.lbl_src_a.setWordWrap(True)
        self.lbl_src_b.setWordWrap(True)

        a_lay = QVBoxLayout()
        a_lay.addWidget(self.btn_load_a)
        a_lay.addWidget(self.lbl_src_a)

        b_lay = QVBoxLayout()
        b_lay.addWidget(self.btn_load_b)
        b_lay.addWidget(self.lbl_src_b)

        io_lay.addLayout(a_lay)
        io_lay.addSpacing(10)
        io_lay.addLayout(b_lay)
        io_lay.addStretch(1)
        ctrl_row.addWidget(io_group, stretch=2)

        comp_group = QGroupBox(tr("tangent.compute"))
        comp_lay = QHBoxLayout(comp_group)
        comp_lay.addWidget(QLabel(tr("tangent.grid_n")))
        self.spin_n = QSpinBox()
        self.spin_n.setRange(10, 400)
        self.spin_n.setValue(n_init)
        comp_lay.addWidget(self.spin_n)
        self.btn_compute = QPushButton(tr("tangent.compute"))
        self.btn_compute.clicked.connect(self.on_compute)
        comp_lay.addWidget(self.btn_compute)
        comp_lay.addStretch(1)
        ctrl_row.addWidget(comp_group, stretch=1)

        self.inp_group = QGroupBox(tr("tangent.input_composition"))
        inp_lay = QHBoxLayout(self.inp_group)
        self.lbl_input_a = QLabel("x1:")
        inp_lay.addWidget(self.lbl_input_a)
        self.spin_x1 = QDoubleSpinBox()
        self.spin_x1.setRange(0.0, 1.0)
        self.spin_x1.setSingleStep(0.01)
        self.spin_x1.setDecimals(3)
        self.spin_x1.setValue(0.50)
        inp_lay.addWidget(self.spin_x1)

        self.lbl_input_b = QLabel("x2:")
        inp_lay.addWidget(self.lbl_input_b)
        self.spin_x2 = QDoubleSpinBox()
        self.spin_x2.setRange(0.0, 1.0)
        self.spin_x2.setSingleStep(0.01)
        self.spin_x2.setDecimals(3)
        self.spin_x2.setValue(0.20)
        inp_lay.addWidget(self.spin_x2)

        self.btn_update_pt = QPushButton(tr("tangent.update_point"))
        self.btn_update_pt.clicked.connect(self.on_update_point)
        inp_lay.addWidget(self.btn_update_pt)
        inp_lay.addStretch(1)
        ctrl_row.addWidget(self.inp_group, stretch=2)

        root.addWidget(ctrl_bar)

        self.lbl_result = QLabel(tr("tangent.status.begin"))
        self.lbl_result.setStyleSheet(
            "font-weight:bold; font-size:13px; padding:6px;"
            "background:#eef; border:1px solid #99c;"
        )
        self.lbl_result.setWordWrap(True)
        self.lbl_result.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        root.addWidget(self.lbl_result)

    def _init_2d_empty(self):
        """在 canvas 首次进入布局时绘制一张空白三角底图."""
        self.fig.patch.set_facecolor("white")
        self.ax2d.clear()
        self.ax2d.set_facecolor("white")

        a, b, c = self.active_components
        self.ax2d.plot([0, 1, 0, 0], [0, 0, 1, 0], "k-", lw=1)
        self.ax2d.text(1.02, -0.02, f"{a}=1", fontsize=9)
        self.ax2d.text(-0.05, 1.03, f"{b}=1", fontsize=9)
        self.ax2d.text(-0.08, -0.05, f"{c}=1", fontsize=9)
        self.ax2d.set_xlabel(a)
        self.ax2d.set_ylabel(b)
        self.ax2d.set_aspect("equal")
        self.ax2d.set_xlim(-0.1, 1.15)
        self.ax2d.set_ylim(-0.1, 1.15)
        self.ax2d.set_title(
            tr("tangent.plot.awaiting", a=a, b=b, c=c)
        )
        self.canvas.draw_idle()

    def _schedule_view_refresh(self):
        """Request one coalesced Matplotlib refresh on the Qt event loop."""
        if not self._closing and hasattr(self, "canvas"):
            self.canvas.draw_idle()

    def showEvent(self, event):
        super().showEvent(event)

        QTimer.singleShot(0, self._finish_first_show)

    def _finish_first_show(self):
        if self._closing:
            return

        if self._pending_initial_compute:
            self._pending_initial_compute = False
            self.on_compute()

    # --------- 槽 ---------
    def on_load_csv(self, which):
        if self._csv_load_in_progress:
            return
        self._csv_load_in_progress = True
        self.btn_load_a.setEnabled(False)
        self.btn_load_b.setEnabled(False)
        try:
            self._load_csv(which)
        finally:
            self._csv_load_in_progress = False
            self.btn_load_a.setEnabled(True)
            self.btn_load_b.setEnabled(True)

    def _load_csv(self, which):
        path, _ = get_open_file_name(
            self,
            tr("tangent.dialog.select_phase", phase=which),
            tr("filter.csv_txt_all"),
            self.directory_provider,
        )
        if not path:
            return
        try:
            table = load_csv_phase_table(path, parent=self, label=which)
        except Exception as e:
            QMessageBox.critical(self, tr("tangent.failed_load"), str(e))
            return
        if table is None:
            return
        info = (
            f"{os.path.basename(path)} (n={len(table.gibbs)}, "
            f"components={', '.join(table.components)}, "
            f"G∈[{table.gibbs.min():.3g},{table.gibbs.max():.3g}])"
        )
        if which == "alpha":
            self.phase_table_a = table
            self.phase_a = None
            self.section_a = None
            self.lbl_src_a.setText(f"α: {info}")
        else:
            self.phase_table_b = table
            self.phase_b = None
            self.section_b = None
            self.lbl_src_b.setText(f"β: {info}")
        if self.phase_table_a is None or self.phase_table_b is None:
            self.lbl_result.setText(tr("tangent.status.load_second"))
            return
        if set(self.phase_table_a.components) != set(self.phase_table_b.components):
            QMessageBox.critical(
                self,
                tr("tangent.incompatible"),
                tr(
                    "tangent.error.incompatible_columns",
                    alpha=", ".join(self.phase_table_a.components),
                    beta=", ".join(self.phase_table_b.components),
                ),
            )
            if which == "alpha":
                self.phase_table_a = None
                self.lbl_src_a.setText(
                    tr("tangent.status.incompatible_phase", phase="α")
                )
            else:
                self.phase_table_b = None
                self.lbl_src_b.setText(
                    tr("tangent.status.incompatible_phase", phase="β")
                )
            return
        canonical = self.phase_table_a.components
        if self.phase_table_b.components != canonical:
            order = [self.phase_table_b.components.index(name) for name in canonical]
            self.phase_table_b = PhaseTable(
                canonical,
                self.phase_table_b.compositions[:, order],
                self.phase_table_b.gibbs,
                self.phase_table_b.label,
            )
        self._configure_component_ui(canonical)
        if len(canonical) == 3:
            self._apply_section(compute=False)
        else:
            self.lbl_result.setText(tr("tangent.status.configure_section"))

    def on_compute(self):
        if self.phase_a is None or self.phase_b is None:
            QMessageBox.information(
                self, tr("tangent.missing_data"), tr("tangent.load_phases")
            )
            return
        n = self.spin_n.value()
        try:
            self.tangent_result = compute_common_tangent(
                self.phase_a, self.phase_b, n=n
            )
        except Exception as e:
            QMessageBox.critical(self, tr("tangent.compute_failed"), str(e))
            return
        self.draw_2d()
        self.on_update_point()

    def draw_2d(self):
        self.fig.patch.set_facecolor("white")
        self.ax2d.clear()
        self.ax2d.set_facecolor("white")

        a_name, b_name, c_name = self.active_components
        self.ax2d.plot([0, 1, 0, 0], [0, 0, 1, 0], "k-", lw=1)
        self.ax2d.text(1.02, -0.02, f"{a_name}=1", fontsize=9)
        self.ax2d.text(-0.05, 1.03, f"{b_name}=1", fontsize=9)
        self.ax2d.text(-0.08, -0.05, f"{c_name}=1", fontsize=9)

        if self.tangent_result is None:
            return
        tie_xy = self.tangent_result["tie_segments_xy"]
        for pa, pb in tie_xy:
            self.ax2d.plot(
                [pa[0], pb[0]], [pa[1], pb[1]], "-", color="gray", alpha=0.35, lw=0.8
            )

        if tie_xy:
            pa_arr = np.array([s[0] for s in tie_xy])
            pb_arr = np.array([s[1] for s in tie_xy])
            self.ax2d.scatter(
                pa_arr[:, 0],
                pa_arr[:, 1],
                s=12,
                c="tab:blue",
                label=tr("tangent.legend.alpha_endpoints"),
                zorder=3,
            )
            self.ax2d.scatter(
                pb_arr[:, 0],
                pb_arr[:, 1],
                s=12,
                c="tab:red",
                label=tr("tangent.legend.beta_endpoints"),
                zorder=3,
            )

        self._input_scatter = self.ax2d.scatter(
            [],
            [],
            s=160,
            c="black",
            marker="*",
            label=tr("tangent.legend.input_composition"),
            zorder=5,
        )

        (self._active_tie,) = self.ax2d.plot(
            [],
            [],
            "-",
            color="limegreen",
            lw=2.5,
            label=tr("tangent.legend.active_tie_line"),
            zorder=4,
        )

        self.ax2d.set_xlabel(a_name)
        self.ax2d.set_ylabel(b_name)
        self.ax2d.set_aspect("equal")
        self.ax2d.set_xlim(-0.1, 1.15)
        self.ax2d.set_ylim(-0.1, 1.15)
        self.ax2d.set_title(
            tr("tangent.plot.section", a=a_name, b=b_name, c=c_name)
        )
        self.ax2d.legend(loc="upper right", fontsize=8)

    def on_update_point(self):
        if self.tangent_result is None:
            return
        x1 = self.spin_x1.value()
        x2 = self.spin_x2.value()
        active_total = (
            self.section_a.active_total if self.section_a is not None else 1.0
        )
        if x1 + x2 > active_total + 1e-9:
            self.lbl_result.setText(
                tr("tangent.error.active_sum", maximum=f"{active_total:.6g}")
            )
            self._schedule_view_refresh()
            return
        u1, u2 = x1 / active_total, x2 / active_total
        fr = phase_fraction((u1, u2), self.tangent_result["tie_segments_xy"])
        if fr is None:
            self.lbl_result.setText(tr("tangent.status.no_tie_line"))
            self._schedule_view_refresh()
            return
        pa, pb, fa, fb, _ = fr
        if self.section_a is not None and self.section_b is not None:
            input_full = self.section_a.full_composition(u1, u2)
            alpha_full = self.section_a.full_composition(pa[0], pa[1])
            beta_full = self.section_b.full_composition(pb[0], pb[1])
            names = self.section_a.components
        else:
            input_full = np.asarray([u1, u2, 1.0 - u1 - u2])
            alpha_full = np.asarray([pa[0], pa[1], 1.0 - pa[0] - pa[1]])
            beta_full = np.asarray([pb[0], pb[1], 1.0 - pb[0] - pb[1]])
            names = self.active_components
        projected = fa * alpha_full + fb * beta_full
        distance = float(np.linalg.norm(input_full - projected))

        def fmt(values):
            return ", ".join(
                f"{name}={value:.4f}" for name, value in zip(names, values)
            )

        msg = tr(
            "tangent.result",
            overall=fmt(input_full),
            alpha=fmt(alpha_full),
            beta=fmt(beta_full),
            fa=f"{fa:.4f}",
            fb=f"{fb:.4f}",
            distance=f"{distance:.5g}",
            grid_n=self.tangent_result["grid_n"],
            resolution=f"{self.tangent_result['grid_resolution']:.5g}",
        )
        self.lbl_result.setText(msg)
        self._input_scatter.set_offsets([[u1, u2]])
        self._active_tie.set_data([pa[0], pb[0]], [pa[1], pb[1]])
        self._schedule_view_refresh()

    def closeEvent(self, event):
        self._closing = True
        super().closeEvent(event)


# =============================================================
# Demo 函数 (保留, 供独立运行测试)
# =============================================================
def Ga_default(x1: float, x2: float) -> float:
    return 2.0 * (x1 - 0.2) ** 2 + 2.0 * (x2 - 0.2) ** 2 - 0.5


def Gb_default(x1: float, x2: float) -> float:
    return 2.0 * (x1 - 0.6) ** 2 + 2.0 * (x2 - 0.2) ** 2 - 0.3


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    dlg = CommonTangentDialog(Ga_default, Gb_default, n_init=60)
    dlg.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
