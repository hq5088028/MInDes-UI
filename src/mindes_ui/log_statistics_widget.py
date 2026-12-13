# log_statistics_widget.py
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QTabWidget,
    QPlainTextEdit,
    QComboBox,
    QFrame,
    QLabel,
    QPushButton,
    QFileDialog,
    QMenu,
    QMessageBox,
    QSizePolicy,
)
from PySide6.QtCore import Qt, Signal, QFileSystemWatcher, QTimer
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure

from .i18n import tr

# === 定义候选文件名（按优先级排序，高 → 低）===
LOG_CANDIDATES = ["Log.txt", "log.txt"]
STAT_CANDIDATES = ["Statistics.txt", "data_statistics.txt"]


def finite_plot_series(
    x_values: pd.Series, y_values: pd.Series
) -> tuple[pd.Series, pd.Series] | None:
    """Build aligned numeric plot data while retaining invalid rows as gaps."""
    x = pd.to_numeric(x_values, errors="coerce").astype(float)
    y = pd.to_numeric(y_values, errors="coerce").astype(float)
    valid = np.isfinite(x.to_numpy()) & np.isfinite(y.to_numpy())
    if not valid.any():
        return None
    return x.where(valid, np.nan), y.where(valid, np.nan)


class PopupComboBox(QComboBox):
    popupShown = Signal()
    popupHidden = Signal()

    def showPopup(self):
        self.popupShown.emit()
        super().showPopup()

    def hidePopup(self):
        super().hidePopup()
        self.popupHidden.emit()


def get_existing_candidates_by_mtime(
    base_dir: Path, candidates: list[str]
) -> list[Path]:
    """
    返回 base_dir 下所有命中的候选文件，按“最后写入时间”从新到旧排序。
    若写入时间相同，则按 candidates 中的先后顺序决定优先级。
    """
    ranked: list[tuple[int, int, Path]] = []

    for priority, name in enumerate(candidates):
        path = base_dir / name
        if not (path.exists() and path.is_file()):
            continue
        try:
            ranked.append((path.stat().st_mtime_ns, -priority, path))
        except OSError:
            continue

    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in ranked]


class LogStatisticsWidget(QWidget):
    """
    升级版 Log & Statistics Widget
    - 支持外部设置项目路径（.mindes 同名目录）
    - 自动监听 Log.txt / Statistics.txt 文件变化
    - Figure 页面使用单 X、单左 Y、单右 Y 基础绘图
    - 状态消息通过信号发出，供主窗口状态栏显示
    """

    # 状态信号：(message, level) 其中 level in {"info", "warning", "error"}
    statusMessage = Signal(str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._project_path: Optional[Path] = None  # .mindes 同名结果目录
        self.data_df: Optional[pd.DataFrame] = None
        self._current_schema: tuple[str, ...] = ()
        self._pending_figure_df: Optional[pd.DataFrame] = None
        self._figure_lock_count = 0
        self._refresh_dirty = False
        self._refresh_in_progress = False
        self._parse_retry_count = 0
        self.log_content = ""
        self.stat_content = ""
        self.plot_canvas: (
            Any  # FigureCanvasQTAgg — typed at class level to satisfy strict mode
        )

        # 绘图监控
        self.is_drawing = False

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(250)
        self._refresh_timer.timeout.connect(self._process_scheduled_refresh)

        # 文件监听器
        self.watcher = QFileSystemWatcher(self)
        self.watcher.fileChanged.connect(self._on_file_changed)
        self.watcher.directoryChanged.connect(self._on_file_changed)

        self.setup_ui()

        self.setup_shortcuts()

    def set_project_path(self, project_folder: str):
        """由主窗口调用：设置当前 .mindes 文件路径，自动推导结果目录"""
        if not project_folder:
            self._project_path = None
            self.statusMessage.emit(tr("log.status.project_cleared"), "info")
            # 可选：清空 UI
            self.log_edit.setPlainText(tr("log.empty.no_project"))
            self.stat_edit.setPlainText(tr("log.empty.no_project"))
            self.data_df = None
            self.update_combo_boxes()
            return

        # 将传入的 project_folder 视为 _project_path（无后缀的基础路径）
        base_path = Path(project_folder).resolve()
        self._project_path = base_path  # 这就是结果目录路径

        # 如果目录不存在，不报错，等运行后生成
        if not self._project_path.exists():
            self.log_edit.setPlainText(tr("log.empty.result_pending"))
            self.stat_edit.setPlainText(tr("log.empty.result_pending"))
            self.data_df = None
            self.update_combo_boxes()
            self.statusMessage.emit(
                tr("log.status.waiting", name=self._project_path.name), "info"
            )
            return
        # 尝试加载
        self.load_log_and_statistics()

    def setup_shortcuts(self):
        self.load_log_stat_shortcut = QShortcut(QKeySequence("Ctrl+L"), self)
        self.load_log_stat_shortcut.activated.connect(self.load_log_and_statistics)

    def setup_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(5, 5, 5, 5)
        main_layout.setSpacing(5)

        # === 使用 QTabWidget 管理三个页面 ===
        self.tab_widget = QTabWidget()
        main_layout.addWidget(self.tab_widget)

        # --- Tab 1: Log ---
        log_container = QWidget()
        log_layout = QVBoxLayout(log_container)
        log_layout.setContentsMargins(0, 0, 0, 0)  # 关键：去除容器边距
        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setFont(self._get_monospace_font())
        self._log_base_font = QFont(self.log_edit.font())
        self.log_edit.setStyleSheet("background-color: #f0f0f0; color: black;")
        self.log_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        log_layout.addWidget(self.log_edit)
        self.tab_widget.addTab(log_container, tr("log.tab.log"))

        # --- Tab 2: Statistic ---
        stat_container = QWidget()
        stat_layout = QVBoxLayout(stat_container)
        stat_layout.setContentsMargins(0, 0, 0, 0)  # 关键：去除容器边距
        self.stat_edit = QPlainTextEdit()
        self.stat_edit.setReadOnly(True)
        self.stat_edit.setFont(self._get_monospace_font())
        self._statistic_base_font = QFont(self.stat_edit.font())
        self.stat_edit.setStyleSheet("background-color: #f0f0f0; color: black;")
        self.stat_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        stat_layout.addWidget(self.stat_edit)
        self.tab_widget.addTab(stat_container, tr("log.tab.statistic"))

        # --- Tab 3: Plot ---
        plot_page = QWidget()
        plot_layout = QVBoxLayout(plot_page)
        plot_layout.setContentsMargins(10, 5, 10, 5)

        # === 固定尺寸控制区：窗口缩放时不参与纵向伸缩 ===
        self.figure_control_panel = QWidget()
        self.figure_control_panel.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        control_hbox = QHBoxLayout(self.figure_control_panel)
        control_hbox.setContentsMargins(8, 2, 8, 2)
        control_hbox.setSpacing(8)

        self.figure_control_content = QWidget()
        self.figure_control_content.setMaximumWidth(900)
        self.figure_control_content.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        control_content_layout = QHBoxLayout(self.figure_control_content)
        control_content_layout.setContentsMargins(0, 0, 0, 0)
        control_content_layout.setSpacing(8)

        # X Axis
        x_label = QLabel(tr("log.axis.x"))
        self.x_combo = PopupComboBox()
        self.x_combo.setFixedWidth(120)  # ← 改为 120px
        self.x_combo.popupShown.connect(self._lock_figure_updates)
        self.x_combo.popupHidden.connect(self._unlock_figure_updates)
        control_content_layout.addWidget(x_label)
        control_content_layout.addWidget(self.x_combo)

        # Left Y Axis
        y1_label = QLabel(tr("log.axis.left_y"))
        self.y1_combo = PopupComboBox()
        self.y1_combo.setFixedWidth(120)
        self.y1_combo.popupShown.connect(self._lock_figure_updates)
        self.y1_combo.popupHidden.connect(self._unlock_figure_updates)
        control_content_layout.addWidget(y1_label)
        control_content_layout.addWidget(self.y1_combo)

        # Right Y Axis
        y2_label = QLabel(tr("log.axis.right_y"))
        self.y2_combo = PopupComboBox()
        self.y2_combo.setFixedWidth(120)
        self.y2_combo.popupShown.connect(self._lock_figure_updates)
        self.y2_combo.popupHidden.connect(self._unlock_figure_updates)
        control_content_layout.addWidget(y2_label)
        control_content_layout.addWidget(self.y2_combo)

        self.figure_update_label = QLabel("")
        self.figure_update_label.setStyleSheet("color:#b36b00; font-style:italic;")
        control_content_layout.addWidget(self.figure_update_label)
        control_content_layout.addStretch()
        control_hbox.addStretch()
        control_hbox.addWidget(self.figure_control_content)
        control_hbox.addStretch()
        self.figure_control_panel.setFixedHeight(control_hbox.sizeHint().height())
        plot_layout.addWidget(self.figure_control_panel, 0)

        # >>> 横线 <<<
        top_line = QFrame()
        top_line.setFrameShape(QFrame.Shape.HLine)
        top_line.setFrameShadow(QFrame.Shadow.Sunken)
        plot_layout.addWidget(top_line)

        # Matplotlib 画布
        self.plot_figure = Figure(figsize=(6, 4), dpi=100)
        self.plot_canvas = FigureCanvas(self.plot_figure)
        self.plot_canvas.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.plot_canvas.setMinimumSize(200, 160)
        plot_layout.addWidget(self.plot_canvas, 1)

        # >>> 横线 <<<
        bottom_line = QFrame()
        bottom_line.setFrameShape(QFrame.Shape.HLine)
        bottom_line.setFrameShadow(QFrame.Shadow.Sunken)
        plot_layout.addWidget(bottom_line)

        # === 操作按钮：Draw / Export / Save ===
        self.figure_button_panel = QWidget()
        self.figure_button_panel.setFixedHeight(44)
        self.figure_button_panel.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        button_hbox = QHBoxLayout(self.figure_button_panel)
        button_hbox.setContentsMargins(0, 4, 0, 0)
        button_hbox.setSpacing(8)

        self.plot_btn = QPushButton(tr("log.draw"))
        self.plot_btn.setShortcut(QKeySequence("Ctrl+D"))
        self.plot_btn.clicked.connect(self.update_plot)
        button_hbox.addWidget(self.plot_btn)

        self.export_btn = QPushButton(tr("log.export"))
        self.export_btn.setShortcut(QKeySequence("Ctrl+E"))
        self.export_btn.clicked.connect(self.export_to_excel)
        button_hbox.addWidget(self.export_btn)

        self.save_btn = QPushButton(tr("log.save"))
        self.save_btn.setShortcut(QKeySequence("Ctrl+S"))
        self.save_btn.clicked.connect(self.save_plot)
        button_hbox.addWidget(self.save_btn)

        plot_layout.addWidget(self.figure_button_panel, 0)

        self.tab_widget.addTab(plot_page, tr("log.tab.figure"))

        # 初始化空图
        self.plot_figure.clear()
        self.plot_canvas.draw()

        # 右键菜单（用于图形调整）
        self.plot_canvas.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.plot_canvas.customContextMenuRequested.connect(self.show_plot_context_menu)

    def export_to_excel(self):
        """将当前 data_df 导出为 Excel 文件"""
        if self.data_df is None or self.data_df.empty:
            self.statusMessage.emit(tr("log.status.no_export_data"), "warning")
            QMessageBox.warning(
                self, tr("log.dialog.export_error"), tr("log.dialog.no_data")
            )
            return

        file_path, _ = QFileDialog.getSaveFileName(
            self,
            tr("log.dialog.export_title"),
            "",
            tr("filter.csv_excel"),
        )
        if not file_path:
            return

        try:
            if file_path.lower().endswith(".xlsx"):
                self.data_df.to_excel(file_path, index=False, engine="openpyxl")
            else:
                # Ensure .xlsx extension
                if not file_path.lower().endswith(".csv"):
                    file_path += ".csv"
                self.data_df.to_csv(file_path, index=False)
            self.statusMessage.emit(
                tr("log.status.exported", name=os.path.basename(file_path)), "info"
            )
        except Exception as e:
            self.statusMessage.emit(tr("log.status.export_failed", error=e), "error")
            QMessageBox.critical(
                self,
                tr("log.dialog.export_error"),
                tr("log.dialog.export_failed", error=e),
            )

    def _get_monospace_font(self):
        font = QFont()
        families = [
            "Consolas",
            "Courier New",
            "Monaco",
            "DejaVu Sans Mono",
            "monospace",
        ]
        for family in families:
            font.setFamily(family)
            if font.family() == family:
                break
        font.setPointSize(9)
        return font

    def set_text_font_scales(self, log_percent: int, statistic_percent: int):
        log_font = QFont(self._log_base_font)
        log_font.setPointSizeF(
            self._log_base_font.pointSizeF() * max(20, min(300, log_percent)) / 100.0
        )
        self.log_edit.setFont(log_font)

        statistic_font = QFont(self._statistic_base_font)
        statistic_font.setPointSizeF(
            self._statistic_base_font.pointSizeF()
            * max(20, min(300, statistic_percent))
            / 100.0
        )
        self.stat_edit.setFont(statistic_font)

    def _clear_watcher(self):
        files = self.watcher.files()
        if files:
            self.watcher.removePaths(files)
        directories = self.watcher.directories()
        if directories:
            self.watcher.removePaths(directories)

    def load_log_and_statistics(self):
        """从 self._project_path 加载日志和统计文件（支持多版本命名）"""
        if not self._project_path or not self._project_path.exists():
            self.log_edit.setPlainText(tr("log.empty.no_project"))
            self.stat_edit.setPlainText(tr("log.empty.no_project"))
            if self.data_df is None:
                self.update_combo_boxes()
            return
        # 清除旧监听
        self._clear_watcher()
        self.watcher.addPath(str(self._project_path))
        # --- 加载 Log 文件 ---
        log_content = tr("log.empty.log_missing")
        loaded_log_path = None
        log_candidates = get_existing_candidates_by_mtime(
            self._project_path, LOG_CANDIDATES
        )
        for path in log_candidates:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    log_content = f.read()
                loaded_log_path = path
                break
            except Exception as e:
                self.statusMessage.emit(
                    tr("log.status.read_failed", name=path.name, error=e), "error"
                )
                continue

        self.log_edit.setPlainText(log_content)
        # 滚动到底部
        self.log_edit.verticalScrollBar().setValue(
            self.log_edit.verticalScrollBar().maximum()
        )
        for path in log_candidates:
            self.watcher.addPath(str(path))
        # --- 加载 Statistics 文件 ---
        stat_content = tr("log.empty.statistics_missing")
        loaded_stat_path = None
        parsed_df = None
        stat_candidates = get_existing_candidates_by_mtime(
            self._project_path, STAT_CANDIDATES
        )
        for path in stat_candidates:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    stat_content = f.read()
                loaded_stat_path = path
                # 尝试解析为 DataFrame
                parsed_df = self.parse_statistics_to_dataframe(path)
                if parsed_df is not None:
                    break
            except Exception as e:
                self.statusMessage.emit(
                    tr("log.status.parse_failed", name=path.name, error=e), "error"
                )
                continue

        self.stat_edit.setPlainText(stat_content)
        # >>> 滚动到底部 <<<
        self.stat_edit.verticalScrollBar().setValue(
            self.stat_edit.verticalScrollBar().maximum()
        )
        for path in stat_candidates:
            self.watcher.addPath(str(path))
        if parsed_df is not None:
            self._parse_retry_count = 0
            self._stage_figure_dataframe(parsed_df)
        elif stat_candidates and self._parse_retry_count < 3:
            self._parse_retry_count += 1
            self._refresh_dirty = True
            if not self._refresh_timer.isActive():
                self._refresh_timer.start()
        # --- 发送状态消息 ---
        msg_parts: list[str] = []
        if loaded_log_path:
            if loaded_log_path.name != "Log.txt":
                msg_parts.append(tr("log.status.legacy_log", name=loaded_log_path.name))
        if loaded_stat_path:
            if loaded_stat_path.name != "Statistics.txt":
                msg_parts.append(
                    tr("log.status.legacy_statistics", name=loaded_stat_path.name)
                )
        if loaded_log_path or loaded_stat_path:
            base_msg = tr("log.status.loaded_from", name=self._project_path.name)
            if msg_parts:
                base_msg += " (" + ", ".join(msg_parts) + ")"
            self.statusMessage.emit(base_msg, "info")
        else:
            self.statusMessage.emit(
                tr("log.status.no_output", name=self._project_path.name), "warning"
            )

    def _on_file_changed(self, path: str):
        """当被监视的文件（Log.txt / Statistics.txt）发生变化时触发"""
        from pathlib import Path

        file_name = Path(path).name
        self.statusMessage.emit(
            tr("log.status.change", name=file_name), "info"
        )
        self._refresh_dirty = True
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()

    def _process_scheduled_refresh(self):
        if self._refresh_in_progress or not self._refresh_dirty:
            return
        self._refresh_dirty = False
        self._refresh_in_progress = True
        try:
            self.load_log_and_statistics()
        finally:
            self._refresh_in_progress = False
        if self._refresh_dirty:
            self._refresh_timer.start()

    def parse_statistics_to_dataframe(self, stat_file: Path):
        """尝试将 Statistics.txt 解析为结构化 DataFrame"""
        try:
            # 主路径：标准表格格式（支持空格、制表符分隔）
            df = pd.read_csv(
                str(stat_file),
                comment="#",
                sep=r"\s+",
                skip_blank_lines=True,
                on_bad_lines="warn",  # 改为 warn，便于调试
                engine="python",  # 更容错（可选）
            )
            if not df.empty and len(df.columns) >= 1:
                return df
        except Exception as e:
            self.statusMessage.emit(
                tr("log.status.primary_parse_failed", error=e), "warning"
            )

        # === Fallback: only if main fails ===
        return None

    def load_from_excel(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, tr("log.dialog.open_excel"), "", tr("filter.excel")
        )
        if not file_path:
            return

        try:
            loaded_df = pd.read_excel(file_path)
            self.log_edit.setPlainText(
                tr("log.empty.excel_loaded", name=os.path.basename(file_path))
            )
            self.stat_edit.setPlainText(tr("log.empty.excel_mode"))
            self._stage_figure_dataframe(loaded_df, force=True)
            self.statusMessage.emit(
                tr("log.status.excel_loaded", name=os.path.basename(file_path)), "info"
            )
        except Exception as e:
            self.statusMessage.emit(tr("log.status.excel_failed", error=e), "error")
            QMessageBox.critical(
                self,
                tr("log.dialog.load_error"),
                tr("log.dialog.load_excel_failed", error=e),
            )

    def update_combo_boxes(self):
        """Rebuild selectors only when the schema actually changes."""
        columns = (
            [str(c) for c in self.data_df.columns] if self.data_df is not None else []
        )
        current_x = self.x_combo.currentText()
        current_y1 = self.y1_combo.currentText()
        current_y2 = self.y2_combo.currentText()
        for combo in (self.x_combo, self.y1_combo, self.y2_combo):
            combo.blockSignals(True)
            combo.clear()
        self.x_combo.addItems(columns)
        y_items = ["-"] + columns
        self.y1_combo.addItems(y_items)
        self.y2_combo.addItems(y_items)
        self.x_combo.setCurrentText(
            current_x if current_x in columns else (columns[0] if columns else "")
        )
        self.y1_combo.setCurrentText(current_y1 if current_y1 in y_items else "-")
        self.y2_combo.setCurrentText(current_y2 if current_y2 in y_items else "-")
        for combo in (self.x_combo, self.y1_combo, self.y2_combo):
            combo.blockSignals(False)

    def _lock_figure_updates(self):
        self._figure_lock_count += 1

    def _unlock_figure_updates(self):
        self._figure_lock_count = max(0, self._figure_lock_count - 1)
        if self._figure_lock_count == 0 and self._pending_figure_df is not None:
            pending = self._pending_figure_df
            self._pending_figure_df = None
            self.figure_update_label.clear()
            self._commit_figure_dataframe(pending)

    def _stage_figure_dataframe(self, df: pd.DataFrame, force: bool = False) -> None:
        if self._figure_lock_count and not force:
            self._pending_figure_df = df.copy()
            self.figure_update_label.setText(tr("log.status.figure_queued"))
            return
        self._commit_figure_dataframe(df)

    def _commit_figure_dataframe(self, df: pd.DataFrame):
        schema = tuple(str(c) for c in df.columns)
        schema_changed = schema != self._current_schema
        self.data_df = df
        if schema_changed:
            self._current_schema = schema
            self.update_combo_boxes()
        if self.is_drawing:
            self.update_plot()

    def update_plot(self):
        self.plot_figure.clear()
        if self.data_df is None or self.data_df.empty:
            self.plot_canvas.draw()
            self.is_drawing = False
            return

        x_col = self.x_combo.currentText()
        y1_col = self.y1_combo.currentText()
        y2_col = self.y2_combo.currentText()
        if not x_col or x_col not in self.data_df.columns:
            self.plot_canvas.draw()
            self.is_drawing = False
            return
        ax1 = self.plot_figure.add_subplot(111)
        ax2 = None

        if y1_col != "-" and y1_col in self.data_df.columns:
            series = finite_plot_series(self.data_df[x_col], self.data_df[y1_col])
            if series is not None:
                x, y = series
                ax1.plot(x, y, "k-", label=y1_col)
                ax1.set_ylabel(y1_col, color="black", fontweight="bold")
                ax1.tick_params(axis="y", labelcolor="black")
        if y2_col != "-" and y2_col in self.data_df.columns and y2_col != y1_col:
            series = finite_plot_series(self.data_df[x_col], self.data_df[y2_col])
            if series is not None:
                x, y = series
                ax2 = ax1.twinx()
                ax2.plot(x, y, "r--", label=y2_col)
                ax2.set_ylabel(y2_col, color="tab:red", fontweight="bold")
                ax2.tick_params(axis="y", labelcolor="tab:red")

        ax1.set_xlabel(x_col, color="black", fontweight="bold")
        ax1.grid(True, linestyle="--", alpha=0.5)
        handles1, labels1 = ax1.get_legend_handles_labels()
        handles2, labels2 = ax2.get_legend_handles_labels() if ax2 else ([], [])
        if handles1 or handles2:
            ax1.legend(handles1 + handles2, labels1 + labels2, loc="upper left")
        self.plot_figure.tight_layout()
        self.plot_canvas.draw()
        self.is_drawing = True

    def save_plot(self):
        if not hasattr(self, "plot_figure") or not self.plot_figure.axes:
            self.statusMessage.emit(tr("log.status.no_figure"), "warning")
            return

        file_path, selected_filter = QFileDialog.getSaveFileName(
            self,
            tr("log.dialog.save_figure"),
            "",
            tr("filter.figures"),
        )
        if not file_path:
            return

        ext_map = {
            tr("filter.png"): ".png",
            tr("filter.jpeg"): ".jpg",
            tr("filter.pdf"): ".pdf",
            tr("filter.svg"): ".svg",
        }
        lower_path = file_path.lower()
        valid_exts = [".png", ".jpg", ".jpeg", ".pdf", ".svg"]
        if not any(lower_path.endswith(ext) for ext in valid_exts):
            ext = ext_map.get(selected_filter, ".png")
            file_path += ext

        try:
            self.plot_figure.savefig(file_path, dpi=300, bbox_inches="tight")
            self.statusMessage.emit(
                tr("log.status.figure_saved", name=os.path.basename(file_path)), "info"
            )
        except Exception as e:
            self.statusMessage.emit(tr("log.status.figure_failed", error=e), "error")
            QMessageBox.critical(
                self,
                tr("log.dialog.save_error"),
                tr("log.dialog.save_figure_failed", error=e),
            )

    def show_plot_context_menu(self, pos: Any) -> None:
        menu = QMenu(self)
        draw_action = menu.addAction(tr("log.menu.draw"))
        save_action = menu.addAction(tr("log.menu.save"))
        action = menu.exec(self.plot_canvas.mapToGlobal(pos))
        if action == draw_action:
            self.update_plot()
        elif action == save_action:
            self.save_plot()
