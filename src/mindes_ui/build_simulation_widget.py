# build_simulation_widget.py
from __future__ import annotations

import os
import sys
import re
import subprocess
from pathlib import Path
from typing import Any
from .log_statistics_widget import STAT_CANDIDATES, get_existing_candidates_by_mtime
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QPushButton,
    QComboBox,
    QPlainTextEdit,
    QLineEdit,
    QLabel,
    QMenu,
    QMessageBox,
    QDialog,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QTextEdit,
    QDialogButtonBox,
    QApplication,
    QFrame,
    QProgressBar,
    QSizePolicy,
)
from PySide6.QtGui import (
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QPainter,
    QColor,
    QFont,
    QKeySequence,
    QTextFormat,
)
from PySide6.QtCore import (
    QEvent,
    QMimeData,
    Qt,
    Signal,
    QRect,
    QSize,
    QThread,
    QObject,
    QTimer,
)

from .i18n import tr

EDITOR_BACKGROUND = "#f0f0f0"
PROGRESS_COLUMN_CANDIDATES = ["progress"]
SIM_STEP_COLUMN_CANDIDATES = ["sim_step", "istep"]
PROGRESS_POLL_INTERVAL_MS = 500
# 复制 Debug/复制粘贴时去除行首的 `> [TAG] ` 标记
DEBUG_COPY_PREFIX_PATTERN = re.compile(r"^>\s*?\[.*?\]\s.*?", re.MULTILINE)


def get_solver_dir() -> Path:
    """获取 solver 文件夹路径（返回 pathlib.Path 对象）"""
    if getattr(sys, "frozen", False):
        # 打包后：基于 .exe 路径
        base_dir = Path(sys.executable).parent
    else:
        # 开发时：基于 .py 文件路径
        base_dir = Path(__file__).resolve().parent.parent.parent
    return base_dir / "solver"


class SolverRunner(QObject):
    started = Signal()
    finished = Signal()
    canceled = Signal()
    error = Signal(str)
    output_received = Signal(str)  # 可选：用于实时日志

    def __init__(
        self,
        solver_path: str,
        input_base: str | None,
        cwd: str,
        cleanup_files: list[str] | None = None,
        omp_threads: int = 4,
    ) -> None:
        super().__init__()
        self.solver_path = solver_path
        self.input_base = input_base
        self.cwd = cwd
        self.cleanup_files = cleanup_files or []
        self.omp_threads = str(omp_threads)
        self._proc = None  # 保存 Popen 对象，用于 cancel
        self._canceled = False
        self._current_run_mode = None

    def _cleanup_files(self) -> None:
        for f in self.cleanup_files:
            try:
                os.remove(f)
            except OSError:
                import traceback

                traceback.print_exc()

    def run(self) -> None:
        try:
            # 设置环境变量：限制 OpenMP 线程数
            env = os.environ.copy()
            env["OMP_NUM_THREADS"] = self.omp_threads
            # 可选：Intel OpenMP 亲和性（提升性能）
            env["KMP_AFFINITY"] = "granularity=fine,compact,1,0"

            # 构建命令
            cmd = [self.solver_path]
            if self.input_base is not None:
                cmd.append(self.input_base)

            # === 隐藏控制台窗口（仅 Windows）===
            startupinfo = None
            if sys.platform == "win32":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = subprocess.SW_HIDE  # 隐藏窗口

            # 使用 Popen 而非 run，以便支持 cancel 和实时输出
            self._proc = subprocess.Popen(
                cmd,
                cwd=self.cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,  # 行缓冲
                universal_newlines=True,
                startupinfo=startupinfo,
            )
            self.started.emit()

            # 实时读取输出（可选）
            if self._proc.stdout is not None:
                for line in self._proc.stdout:
                    if self._canceled:
                        break
                    self.output_received.emit(line.rstrip())

            return_code = self._proc.wait()  # 等待进程结束

            if self._canceled:
                self._cleanup_files()
                self.canceled.emit()
                return

            # 清理临时文件
            self._cleanup_files()

            if return_code != 0:
                raise RuntimeError(tr("build.solver.exit_code", code=return_code))

            self.finished.emit()

        except Exception as e:
            if self._canceled:
                self._cleanup_files()
                self.canceled.emit()
            else:
                # 出错时也清理文件
                self._cleanup_files()
                self.error.emit(str(e))
        finally:
            self._proc = None

    def cancel(self) -> None:
        """槽函数：由 worker 所在线程执行，安全取消任务"""
        self._canceled = True
        if self._proc and self._proc.poll() is None:  # 进程仍在运行
            self._proc.terminate()  # 发送 SIGTERM（Windows 是 TerminateProcess）
            try:
                self._proc.wait(timeout=3)  # 等待 3 秒
            except subprocess.TimeoutExpired:
                self._proc.kill()  # 强制杀死
                try:
                    self._proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    import traceback

                    traceback.print_stack()


class FindReplaceBar(QFrame):
    """VS Code 风格的嵌入式查找/替换栏。"""

    searchChanged = Signal(str, bool)
    nextRequested = Signal()
    previousRequested = Signal()
    replaceRequested = Signal(str)
    replaceAllRequested = Signal(str)
    closeRequested = Signal()
    sizeChanged = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("findReplaceBar")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFixedWidth(420)
        self.setStyleSheet("""
            QFrame#findReplaceBar {
                background-color: #fbfbfb;
                border: 1px solid #b8b8b8;
                border-radius: 4px;
            }
            QFrame#findReplaceBar QLineEdit {
                background-color: white;
                color: black;
                border: 1px solid #c0c0c0;
                border-radius: 2px;
                padding: 2px 4px;
                selection-background-color: #cce5ff;
                selection-color: black;
            }
            QFrame#findReplaceBar QPushButton {
                background-color: transparent;
                color: #1f1f1f;
                border: 1px solid transparent;
                border-radius: 3px;
                padding: 2px 4px;
            }
            QFrame#findReplaceBar QPushButton:hover {
                background-color: #e6e6e6;
            }
            QFrame#findReplaceBar QPushButton:checked {
                background-color: #cfe6ff;
                border-color: #7fb6ef;
            }
            QFrame#findReplaceBar QPushButton:disabled {
                color: #a0a0a0;
            }
            QFrame#findReplaceBar QLabel {
                color: #555555;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(4)

        # === 查找行 ===
        find_row = QHBoxLayout()
        find_row.setSpacing(3)

        self.toggle_replace_btn = QPushButton("▸")
        self.toggle_replace_btn.setCheckable(True)
        self.toggle_replace_btn.setFixedWidth(24)
        self.toggle_replace_btn.setToolTip(tr("build.find.toggle_replace_tooltip"))
        find_row.addWidget(self.toggle_replace_btn)

        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText(tr("build.find.placeholder"))
        self.find_edit.setClearButtonEnabled(True)
        find_row.addWidget(self.find_edit, 1)

        self.count_label = QLabel("")
        self.count_label.setMinimumWidth(56)
        self.count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        find_row.addWidget(self.count_label)

        self.case_btn = QPushButton(tr("build.find.case_sensitive"))
        self.case_btn.setCheckable(True)
        self.case_btn.setFixedWidth(32)
        self.case_btn.setToolTip(tr("build.find.case_sensitive_tooltip"))
        find_row.addWidget(self.case_btn)

        self.prev_btn = QPushButton("↑")
        self.prev_btn.setFixedWidth(26)
        self.prev_btn.setToolTip(tr("build.find.prev_tooltip"))
        find_row.addWidget(self.prev_btn)

        self.next_btn = QPushButton("↓")
        self.next_btn.setFixedWidth(26)
        self.next_btn.setToolTip(tr("build.find.next_tooltip"))
        find_row.addWidget(self.next_btn)

        self.close_btn = QPushButton("×")
        self.close_btn.setFixedWidth(26)
        self.close_btn.setToolTip(tr("build.find.close_tooltip"))
        find_row.addWidget(self.close_btn)

        # === 替换行 ===
        self.replace_row = QWidget(self)
        replace_layout = QHBoxLayout(self.replace_row)
        replace_layout.setContentsMargins(0, 0, 0, 0)
        replace_layout.setSpacing(3)

        spacer = QWidget(self.replace_row)
        spacer.setFixedWidth(24)
        replace_layout.addWidget(spacer)

        self.replace_edit = QLineEdit()
        self.replace_edit.setPlaceholderText(tr("build.find.replace.placeholder"))
        replace_layout.addWidget(self.replace_edit, 1)

        self.replace_btn = QPushButton(tr("build.find.replace_one"))
        self.replace_btn.setToolTip(tr("build.find.replace_one_tooltip"))
        replace_layout.addWidget(self.replace_btn)

        self.replace_all_btn = QPushButton(tr("build.find.replace_all"))
        self.replace_all_btn.setToolTip(tr("build.find.replace_all_tooltip"))
        replace_layout.addWidget(self.replace_all_btn)

        layout.addLayout(find_row)
        layout.addWidget(self.replace_row)
        self.replace_row.hide()

        # === 信号连接 ===
        self.find_edit.textChanged.connect(self._emit_search_changed)
        self.case_btn.toggled.connect(self._emit_search_changed)
        self.next_btn.clicked.connect(self.nextRequested.emit)
        self.prev_btn.clicked.connect(self.previousRequested.emit)
        self.close_btn.clicked.connect(self.closeRequested.emit)
        self.toggle_replace_btn.toggled.connect(self._on_toggle_replace)
        self.replace_btn.clicked.connect(
            lambda: self.replaceRequested.emit(self.replace_edit.text())
        )
        self.replace_all_btn.clicked.connect(
            lambda: self.replaceAllRequested.emit(self.replace_edit.text())
        )
        self.find_edit.installEventFilter(self)
        self.replace_edit.installEventFilter(self)

    def _emit_search_changed(self, *_args: Any) -> None:
        self.searchChanged.emit(self.find_edit.text(), self.case_btn.isChecked())

    def _on_toggle_replace(self, checked: bool) -> None:
        self.toggle_replace_btn.setText("▾" if checked else "▸")
        self.replace_row.setVisible(checked)
        self.adjustSize()
        self.sizeChanged.emit()

    def query_text(self) -> str:
        return self.find_edit.text()

    def case_sensitive(self) -> bool:
        return self.case_btn.isChecked()

    def show_bar(self, show_replace: bool = False, initial_text: str = "") -> None:
        self.toggle_replace_btn.blockSignals(True)
        self.toggle_replace_btn.setChecked(show_replace)
        self.toggle_replace_btn.blockSignals(False)
        self.toggle_replace_btn.setText("▾" if show_replace else "▸")
        self.replace_row.setVisible(show_replace)
        if initial_text:
            self.find_edit.blockSignals(True)
            self.find_edit.setText(initial_text)
            self.find_edit.blockSignals(False)
        self.show()
        self.raise_()
        self.adjustSize()
        self.find_edit.setFocus()
        self.find_edit.selectAll()

    def set_match_info(self, current: int, total: int, has_query: bool) -> None:
        if not has_query:
            self.count_label.setText("")
            self.count_label.setStyleSheet("color: #555555;")
        elif total == 0:
            self.count_label.setText(tr("build.find.no_results"))
            self.count_label.setStyleSheet("color: #c62828;")
        else:
            self.count_label.setText(f"{current + 1}/{total}")
            self.count_label.setStyleSheet("color: #555555;")

    def set_read_only(self, read_only: bool) -> None:
        editable = not read_only
        self.toggle_replace_btn.setEnabled(editable)
        self.replace_edit.setEnabled(editable)
        self.replace_btn.setEnabled(editable)
        self.replace_all_btn.setEnabled(editable)

    def eventFilter(self, obj: Any, event: Any) -> bool:
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self.closeRequested.emit()
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if obj is self.find_edit:
                    if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                        self.previousRequested.emit()
                    else:
                        self.nextRequested.emit()
                    return True
                if obj is self.replace_edit:
                    self.replaceRequested.emit(self.replace_edit.text())
                    return True
        return super().eventFilter(obj, event)


class LineNumberArea(QFrame):
    def __init__(self, editor: BuildSimulationWidget.CodeEditor) -> None:
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self) -> QSize:
        return QSize(self.editor.line_number_area_width(), 0)

    def paintEvent(self, event: Any) -> None:
        self.editor.line_number_area_paint_event(event)


class MindesSyntaxHighlighter(QSyntaxHighlighter):
    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)

        # ========== 深色彩虹渐变方案 (10种加深颜色) ==========
        # 从深红到深紫的渐变，确保在白色背景下有高对比度
        self.rainbow_colors = [
            QColor("#CC0000"),  # 深红色（原#FF3333）
            QColor("#CC5500"),  # 深橙红色（原#FF6600）
            QColor("#CC7700"),  # 深橙色（原#FF9900）
            QColor("#CC9900"),  # 深金黄色（原#FFCC00）
            QColor("#779900"),  # 深黄绿色（原#99CC00）
            QColor("#009900"),  # 深绿色（原#33CC33）
            QColor("#008866"),  # 深蓝绿色（原#00CC99）
            QColor("#006699"),  # 深蓝色（原#0099CC）
            QColor("#552299"),  # 深蓝紫色（原#6633CC）
            QColor("#772299"),  # 深紫色（原#9933CC）
        ]

        # 特殊符号格式（保持黑色，对比度最高）
        self.symbol_formats = {
            ".": self._create_format("#666666", False),  # 深灰点号
            "=": self._create_format("#000000", True),  # 黑色等号加粗
            ",": self._create_format("#000000", False),  # 黑色逗号
            "@": self._create_format("#000000", True),  # 黑色@加粗
            "$": self._create_format("#000000", True),  # 黑色$加粗
        }

        # 括号格式（加深处理）
        self.brace_formats = {
            "(": self._create_format("#993300", False),  # 深棕色（原#D35400）
            ")": self._create_format("#993300", False),
            "[": self._create_format("#006633", False),  # 深绿色（原#27AE60）
            "]": self._create_format("#006633", False),
            "{": self._create_format("#003366", False),  # 深蓝色（原#2980B9）
            "}": self._create_format("#003366", False),
        }

        # 注释格式（加深为深灰色）
        self.comment_format = self._create_format("#3E8E00", True)  # 深绿色斜体
        self.comment_format.setFontItalic(True)

        # 右侧值类型格式（全部加深）
        self.value_formats = {
            "macro": self._create_format("#990000", True),  # 深红加粗，宏变量
            "number": self._create_format("#004488", False),  # 深蓝色，数值
            "boolean": self._create_format("#660066", True),  # 深紫色加粗，布尔值
            "at_content": self._create_format("#006666", True),  # 深青色加粗，@...@内容
        }

        # 预编译正则表达式（提高性能）
        self.number_pattern = re.compile(r"\b\d+(\.\d+)?\b")
        self.boolean_pattern = re.compile(r"\b(true|false)\b", re.IGNORECASE)
        self.tuple_pattern = re.compile(r"\([^)]+\)")
        self.macro_pattern = re.compile(r"\$[^$]+\$")

    def _create_format(
        self, color: str | QColor, bold: bool = False
    ) -> QTextCharFormat:
        """创建文本格式的辅助方法"""
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        if bold:
            fmt.setFontWeight(QFont.Weight.Bold)
        return fmt

    def _get_token_color_index(self, token_index: int) -> int:
        """根据token索引获取彩虹色索引"""
        if token_index < len(self.rainbow_colors):
            return token_index
        else:
            # 超过10个token，循环使用第10个颜色（深紫色）
            return len(self.rainbow_colors) - 1

    def highlightBlock(self, text: str) -> None:
        """高亮处理一个文本块"""
        # Highlight regular syntax only before the first comment marker. The
        # comment is formatted last so it always has the highest priority.
        comment_pos = text.find("#")
        syntax_text = text if comment_pos == -1 else text[:comment_pos]
        line = syntax_text.rstrip()

        # 1. 注释行处理

        # 2. 分割键值对
        if "=" in line:
            eq_pos = line.find("=")
            left_side = line[:eq_pos].rstrip()
            right_side = line[eq_pos + 1 :].lstrip()

            # ========== 左侧键路径高亮 (深彩虹色渐变) ==========
            if left_side:
                # 按点号分割并高亮
                start = 0
                tokens = left_side.split(".")
                for i, token in enumerate(tokens):
                    if token:
                        # 使用深彩虹色，每个层级使用不同颜色
                        color_index = self._get_token_color_index(i)
                        fmt = self._create_format(
                            self.rainbow_colors[color_index],
                            i == 0,  # 第一级加粗
                        )

                        self.setFormat(start, len(token), fmt)
                        start += len(token)

                    # 高亮点号（深灰色）
                    if i < len(tokens) - 1:
                        self.setFormat(start, 1, self.symbol_formats["."])
                        start += 1

            # 高亮等号（黑色加粗）
            self.setFormat(eq_pos, 1, self.symbol_formats["="])

            # ========== 右侧值高亮 ==========
            if right_side:
                right_start = eq_pos + 1 + line[eq_pos + 1 :].find(right_side)

                # 先按类型高亮内容
                self._highlight_value_content(right_start, right_side)

                # 再高亮特殊符号（会覆盖内容颜色）
                self._highlight_symbols(right_start, right_side)

        if comment_pos != -1:
            self.setFormat(comment_pos, len(text) - comment_pos, self.comment_format)

    def _highlight_value_content(self, start_pos: int, text: str):
        """高亮右侧值的具体内容"""
        # 1. 高亮宏变量 $...$
        for match in self.macro_pattern.finditer(text):
            macro_start = start_pos + match.start()
            macro_text = match.group()
            # $符号本身用黑色
            self.setFormat(macro_start, 1, self.symbol_formats["$"])
            self.setFormat(
                macro_start + len(macro_text) - 1, 1, self.symbol_formats["$"]
            )
            # 宏内容用深红色
            self.setFormat(
                macro_start + 1, len(macro_text) - 2, self.value_formats["macro"]
            )

        # 2. 高亮元组 (..., ...)
        for match in self.tuple_pattern.finditer(text):
            # 避免匹配宏内的括号
            match_start = match.start()
            match_end = match.end()
            if not any(
                m.start() < match_start < m.end()
                for m in self.macro_pattern.finditer(text)
            ):
                # 使用括号的深棕色
                self.setFormat(
                    start_pos + match_start,
                    match_end - match_start,
                    self.brace_formats["("],
                )

        # 3. 高亮数值
        for match in self.number_pattern.finditer(text):
            # 避免匹配元组或宏内的数字
            num_start = match.start()
            if not self._is_inside_special(text, num_start, ["(", "$"]):
                self.setFormat(
                    start_pos + num_start,
                    match.end() - num_start,
                    self.value_formats["number"],
                )

        # 4. 高亮布尔值
        for match in self.boolean_pattern.finditer(text):
            bool_start = match.start()
            if not self._is_inside_special(text, bool_start, ["(", "$"]):
                self.setFormat(
                    start_pos + bool_start,
                    match.end() - bool_start,
                    self.value_formats["boolean"],
                )

        # 5. 高亮Define中的@...@内容
        if "@" in text:
            at_start = text.find("@")
            at_end = text.rfind("@")
            if at_start != -1 and at_end != -1 and at_start < at_end:
                # @符号本身
                self.setFormat(start_pos + at_start, 1, self.symbol_formats["@"])
                self.setFormat(start_pos + at_end, 1, self.symbol_formats["@"])
                # @之间的内容
                self.setFormat(
                    start_pos + at_start + 1,
                    at_end - at_start - 1,
                    self.value_formats["at_content"],
                )

    def _highlight_symbols(self, start_pos: int, text: str) -> None:
        """高亮特殊符号"""
        for i, char in enumerate(text):
            pos = start_pos + i
            if char in self.brace_formats:
                self.setFormat(pos, 1, self.brace_formats[char])
            elif char in [",", "@", "$"]:
                # 确保符号颜色覆盖其他高亮
                if char == ",":
                    self.setFormat(pos, 1, self.symbol_formats[","])
                elif char == "@":
                    self.setFormat(pos, 1, self.symbol_formats["@"])
                elif char == "$":
                    self.setFormat(pos, 1, self.symbol_formats["$"])

    def _is_inside_special(self, text: str, position: int, symbols: list[str]) -> bool:
        """检查位置是否在特殊结构内"""
        for i in range(position):
            if text[i] in symbols:
                # 找到最近的配对符号
                pair_map = {"(": ")", "[": "]", "{": "}", "$": "$"}
                opening = text[i]
                closing = pair_map.get(opening)
                if closing:
                    # 查找配对的闭合符号
                    depth = 1
                    for j in range(i + 1, len(text)):
                        if text[j] == opening:
                            depth += 1
                        elif text[j] == closing:
                            depth -= 1
                            if depth == 0:
                                # 如果位置在这个配对内
                                if i < position < j:
                                    return True
                                break
        return False


class ReportSyntaxHighlighter(QSyntaxHighlighter):
    """专门用于 input_report.txt 文件的高亮器（简化版）"""

    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)

        # ========== 颜色定义 ==========

        # 标题/分隔线格式
        self.title_format = QTextCharFormat()
        self.title_format.setForeground(QColor("#4A5568"))  # 深灰色
        self.title_format.setFontWeight(QFont.Weight.Bold)

        # 宏格式（深红色）
        self.macro_format = QTextCharFormat()
        self.macro_format.setForeground(QColor("#8B0000"))  # 深红色

        # Define 格式（深绿色）
        self.define_format = QTextCharFormat()
        self.define_format.setForeground(QColor("#006400"))  # 深绿色

        # 默认函数格式（灰色斜体）
        self.default_func_format = QTextCharFormat()
        self.default_func_format.setForeground(QColor("#666666"))
        self.default_func_format.setFontItalic(True)

        # DEBUG 表格标题格式（蓝色）
        self.debug_header_format = QTextCharFormat()
        self.debug_header_format.setForeground(QColor("#000080"))  # 深蓝色
        self.debug_header_format.setFontWeight(QFont.Weight.Bold)

        # DEBUG 表格内容格式（黑色）
        self.debug_content_format = QTextCharFormat()
        self.debug_content_format.setForeground(QColor("#000000"))

        # 参数标记格式
        self.tag_formats = {
            "[DEFAULT]": QTextCharFormat(),  # 默认蓝色
            "[-VALID-]": QTextCharFormat(),  # 有效绿色
        }
        self.tag_formats["[DEFAULT]"].setForeground(QColor("#0000FF"))  # 蓝色
        self.tag_formats["[-VALID-]"].setForeground(QColor("#E74C3C"))  # 红色

        # 参数名格式（深蓝色）
        self.param_name_format = QTextCharFormat()
        self.param_name_format.setForeground(QColor("#00008B"))

        # 参数值格式（深紫色）
        self.param_value_format = QTextCharFormat()
        self.param_value_format.setForeground(QColor("#4B0082"))

        # 注释格式（灰色）
        self.comment_format = QTextCharFormat()
        self.comment_format.setForeground(QColor("#007F2A"))  # 深绿色
        self.comment_format.setFontItalic(True)

        # 分隔符格式（黑色）
        self.separator_format = QTextCharFormat()
        self.separator_format.setForeground(QColor("#000000"))

    def highlightBlock(self, text: str) -> None:
        """高亮处理一个文本块"""
        text_line = text.rstrip()

        # 空行不处理
        if not text_line:
            return

        # 1. 处理标题/分隔线（以 = 开头或包含大量 =）
        if text_line.startswith("=") or text_line.replace("=", "") == "":
            self.setFormat(0, len(text), self.title_format)
            return

        # 2. 处理宏定义（包含 $...$ 的行）
        if "$" in text_line:
            # 高亮整个宏部分
            start_idx = text_line.find("$")
            end_idx = text_line.rfind("$") + 1
            if start_idx != -1 and end_idx != -1 and start_idx < end_idx:
                self.setFormat(start_idx, end_idx - start_idx, self.macro_format)

        # 3. 处理 Define 行
        if text_line.startswith("Define."):
            self.setFormat(0, len(text_line), self.define_format)
            # 高亮等号
            if "=" in text_line:
                eq_pos = text_line.find("=")
                self.setFormat(eq_pos, 1, self.separator_format)

        # 4. 处理默认函数说明行
        if "default functions" in text_line.lower():
            self.setFormat(0, len(text_line), self.default_func_format)

        # 5. 处理 DEBUG 表格标题
        if text_line.startswith("LINE") or text_line.startswith("NO."):
            self.setFormat(0, len(text_line), self.debug_header_format)

        # 6. 处理 DEBUG 表格内容（包含 | 的行）
        if "|" in text_line and not text_line.startswith("---"):
            # 高亮整个行
            self.setFormat(0, len(text_line), self.debug_content_format)
            # 高亮分隔符 |
            for i, char in enumerate(text_line):
                if char == "|":
                    self.setFormat(i, 1, self.separator_format)

        # 7. 处理参数定义行（以 > 开头）
        if text_line.startswith(">"):
            # 高亮标记 [TAG]
            tag_start = text_line.find("[")
            tag_end = text_line.find("]") + 1 if "]" in text_line else -1

            if tag_start != -1 and tag_end != -1:
                tag_content = text_line[tag_start:tag_end]
                for tag, fmt in self.tag_formats.items():
                    if tag in tag_content:
                        self.setFormat(tag_start, tag_end - tag_start, fmt)
                        break

            # 高亮参数名（标记之后，等号之前）
            eq_pos = text_line.find("=")
            if eq_pos != -1:
                # 参数名从标记之后到等号之前
                name_start = tag_end if tag_end != -1 else text_line.find(">") + 1
                name_end = eq_pos
                if name_start < name_end:
                    self.setFormat(
                        name_start, name_end - name_start, self.param_name_format
                    )

                # 高亮等号
                self.setFormat(eq_pos, 1, self.separator_format)

                # 高亮参数值（等号之后）
                value_start = eq_pos + 1
                if value_start < len(text_line):
                    self.setFormat(
                        value_start,
                        len(text_line) - value_start,
                        self.param_value_format,
                    )

        # 8. 处理注释行（以 # 开头）
        if text_line.startswith("#"):
            self.setFormat(0, len(text_line), self.comment_format)


class ProgressOverlayWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setMinimumHeight(24)
        self.progress_bar.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.progress_bar.setStyleSheet("""
            QProgressBar {
                border: 1px solid #c8d2dc;
                border-radius: 12px;
                background-color: #edf1f5;
                padding: 1px;
            }
            QProgressBar::chunk {
                border-radius: 10px;
                background-color: qlineargradient(
                    x1:0, y1:0, x2:1, y2:0,
                    stop:0 #a9d4ff,
                    stop:0.5 #8fc5fb,
                    stop:1 #73b4f3
                );
                margin: 0px;
            }
        """)

        self.overlay_label = QLabel("")
        self.overlay_label.setMinimumHeight(24)
        self.overlay_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.overlay_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.overlay_label.setCursor(Qt.CursorShape.IBeamCursor)
        self.overlay_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self.overlay_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.overlay_label.setStyleSheet("""
            QLabel {
                background: transparent;
                color: #1f1f1f;
                font-weight: 700;
                border: none;
                padding: 0px 10px;
            }
        """)

        grid.addWidget(self.progress_bar, 0, 0)
        grid.addWidget(self.overlay_label, 0, 0)

    def set_overlay_text(self, text: str) -> None:
        self.overlay_label.setText(text)

    def set_progress_value(self, value: float | None) -> None:
        if value is None:
            self.progress_bar.setValue(0)
        else:
            value = max(0.0, min(1.0, float(value)))
            self.progress_bar.setValue(int(round(value * 1000)))


class BuildSimulationWidget(QWidget):
    # 信号：当构建/运行完成时，通知主窗口结果目录路径
    simulationFinished = Signal(str)  # 发送 .mindes 同名结果文件夹路径
    outputProjectPathPrepared = Signal(str)  # 发送准备好的结果目录路径
    requestCancelSolver = Signal()  # 请求在线程中取消 solver

    class CodeEditor(QPlainTextEdit):
        MAX_SEARCH_MATCHES = 20000
        copySelectionToEditorRequested = Signal()

        def __init__(self, parent: QWidget | None = None) -> None:
            super().__init__(parent)
            self.line_number_area = LineNumberArea(self)
            self.blockCountChanged.connect(self.update_line_number_area_width)
            self.updateRequest.connect(self.update_line_number_area)
            self.cursorPositionChanged.connect(self.highlight_current_line)

            # 查找/替换状态
            self._search_query = ""
            self._search_case_sensitive = False
            self._matches: list[tuple[int, int]] = []
            self._current_match = -1
            self._match_selections: list[QTextEdit.ExtraSelection] = []
            self._line_selection: QTextEdit.ExtraSelection | None = None
            self._suspend_search_updates = False

            # 浮动查找/替换栏（VS Code 风格，置于编辑区右上角）
            self._find_bar = FindReplaceBar(self)
            self._find_bar.hide()
            self._find_bar.searchChanged.connect(self._on_search_changed)
            self._find_bar.nextRequested.connect(self.find_next)
            self._find_bar.previousRequested.connect(self.find_previous)
            self._find_bar.replaceRequested.connect(self.replace_current)
            self._find_bar.replaceAllRequested.connect(self.replace_all)
            self._find_bar.closeRequested.connect(self.close_find_bar)
            self._find_bar.sizeChanged.connect(self._position_find_bar)
            self.document().contentsChanged.connect(self._on_document_contents_changed)

            self.update_line_number_area_width()
            self.highlight_current_line()

        def line_number_area_width(self) -> int:
            digits = 1
            max_num = max(1, self.blockCount())
            while max_num >= 10:
                max_num //= 10
                digits += 1
            space = 8 + self.fontMetrics().horizontalAdvance("9") * digits
            return space

        def update_line_number_area_width(self) -> None:
            self.setViewportMargins(self.line_number_area_width(), 0, 0, 0)

        def update_line_number_area(self, rect: Any, dy: int) -> None:
            if dy:
                self.line_number_area.scroll(0, dy)
            else:
                self.line_number_area.update(
                    0, rect.y(), self.line_number_area.width(), rect.height()
                )
            if rect.contains(self.viewport().rect()):
                self.update_line_number_area_width()

        def resizeEvent(self, event: Any) -> None:
            super().resizeEvent(event)
            cr = self.contentsRect()
            self.line_number_area.setGeometry(
                QRect(cr.left(), cr.top(), self.line_number_area_width(), cr.height())
            )
            self._position_find_bar()

        # Rewrite copy-paste behavior
        def insertFromMimeData(self, source: QMimeData) -> None:
            text = source.text()
            if text is None:
                return

            text = DEBUG_COPY_PREFIX_PATTERN.sub("", text)

            if not text:
                return

            self.insertPlainText(text)
            # return super().insertFromMimeData(source)
            return

        def line_number_area_paint_event(self, event: Any) -> None:
            painter = QPainter(self.line_number_area)
            painter.setFont(self.font())
            painter.fillRect(event.rect(), QColor(EDITOR_BACKGROUND))  # 淡灰色背景

            block = self.firstVisibleBlock()
            block_number = block.blockNumber()
            top = (
                self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
            )
            bottom = top + self.blockBoundingRect(block).height()

            height = self.fontMetrics().height()
            while block.isValid() and top <= event.rect().bottom():
                if block.isVisible() and bottom >= event.rect().top():
                    number = str(block_number + 1)
                    painter.setPen(QColor("#666666"))
                    painter.drawText(
                        0,
                        int(top),
                        self.line_number_area.width() - 4,
                        height,
                        Qt.AlignmentFlag.AlignRight,
                        number,
                    )
                block = block.next()
                top = bottom
                bottom = top + self.blockBoundingRect(block).height()
                block_number += 1

        # ==================== 当前行高亮 & 查找高亮 ====================

        def highlight_current_line(self) -> None:
            self._line_selection = None
            if not self.isReadOnly():
                selection = QTextEdit.ExtraSelection()
                line_color = QColor("#ffffcc")  # 淡黄色高亮当前行
                fmt = QTextCharFormat()
                fmt.setBackground(line_color)
                fmt.setProperty(QTextFormat.Property.FullWidthSelection, True)
                setattr(selection, "format", fmt)
                cursor = self.textCursor()
                cursor.clearSelection()
                setattr(selection, "cursor", cursor)
                self._line_selection = selection
            self._apply_extra_selections()

        def _apply_extra_selections(self) -> None:
            extra_selections: list[QTextEdit.ExtraSelection] = []
            if self._line_selection is not None:
                extra_selections.append(self._line_selection)
            extra_selections.extend(self._match_selections)
            self.setExtraSelections(extra_selections)

        def _make_match_selection(
            self, start: int, end: int, color: str
        ) -> QTextEdit.ExtraSelection:
            selection = QTextEdit.ExtraSelection()
            fmt = QTextCharFormat()
            fmt.setBackground(QColor(color))
            fmt.setForeground(QColor("#000000"))
            setattr(selection, "format", fmt)
            cursor = QTextCursor(self.document())
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            setattr(selection, "cursor", cursor)
            return selection

        # ==================== 查找 / 替换 ====================

        def keyPressEvent(self, event: Any) -> None:
            modifiers = event.modifiers()
            key = event.key()
            has_ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
            if has_ctrl and key == Qt.Key.Key_F:
                self.open_find_bar(show_replace=False)
                event.accept()
                return
            if has_ctrl and key == Qt.Key.Key_H:
                self.open_find_bar(show_replace=True)
                event.accept()
                return
            if has_ctrl and key == Qt.Key.Key_G and self.isReadOnly():
                self.copySelectionToEditorRequested.emit()
                event.accept()
                return
            if key == Qt.Key.Key_F3 and self._find_bar.isVisible():
                if modifiers & Qt.KeyboardModifier.ShiftModifier:
                    self.find_previous()
                else:
                    self.find_next()
                event.accept()
                return
            if key == Qt.Key.Key_Escape and self._find_bar.isVisible():
                self.close_find_bar()
                event.accept()
                return
            super().keyPressEvent(event)

        def open_find_bar(self, show_replace: bool = False) -> None:
            initial_text = ""
            selected = self.textCursor().selectedText()
            if selected and "\u2029" not in selected:
                initial_text = selected
            self._find_bar.set_read_only(self.isReadOnly())
            self._find_bar.show_bar(show_replace=show_replace, initial_text=initial_text)
            self._position_find_bar()
            self._on_search_changed(
                self._find_bar.query_text(), self._find_bar.case_sensitive()
            )

        def close_find_bar(self) -> None:
            self._find_bar.hide()
            self._search_query = ""
            self._matches = []
            self._current_match = -1
            self._match_selections = []
            self._apply_extra_selections()
            self.setFocus()

        def _position_find_bar(self) -> None:
            if not self._find_bar.isVisible():
                return
            self._find_bar.adjustSize()
            margin = 10
            x = self.width() - self._find_bar.width() - margin
            x = max(self.line_number_area_width() + 4, x)
            self._find_bar.move(x, 8)

        def _on_search_changed(self, text: str, case_sensitive: bool) -> None:
            self._search_query = text
            self._search_case_sensitive = case_sensitive
            self._recompute_matches(select_current=True)

        def _on_document_contents_changed(self) -> None:
            if self._suspend_search_updates:
                return
            if self._find_bar.isVisible() and self._search_query:
                self._current_match = -1
                self._recompute_matches(select_current=False)

        def _collect_matches(self, query: str) -> list[tuple[int, int]]:
            matches: list[tuple[int, int]] = []
            if not query:
                return matches
            flags = QTextDocument.FindFlag(0)
            if self._search_case_sensitive:
                flags |= QTextDocument.FindFlag.FindCaseSensitively
            document = self.document()
            cursor = QTextCursor(document)
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            while len(matches) < self.MAX_SEARCH_MATCHES:
                found = document.find(query, cursor, flags)
                if found.isNull():
                    break
                start = found.selectionStart()
                end = found.selectionEnd()
                if end <= start:
                    break
                matches.append((start, end))
                cursor.setPosition(end)
            return matches

        def _match_index_at_or_after(self, position: int) -> int:
            for index, (start, _end) in enumerate(self._matches):
                if start >= position:
                    return index
            return 0 if self._matches else -1

        def _recompute_matches(self, select_current: bool) -> None:
            self._matches = self._collect_matches(self._search_query)
            if not self._matches:
                self._current_match = -1
            elif not (0 <= self._current_match < len(self._matches)):
                self._current_match = self._match_index_at_or_after(
                    self.textCursor().selectionStart()
                )
            self._refresh_match_highlights()
            self._update_match_label()
            if select_current and 0 <= self._current_match < len(self._matches):
                self._select_match(self._current_match)

        def _update_match_label(self) -> None:
            self._find_bar.set_match_info(
                self._current_match,
                len(self._matches),
                has_query=bool(self._search_query),
            )

        def _refresh_match_highlights(self) -> None:
            self._match_selections = []
            if self._matches and self._search_query:
                for index, (start, end) in enumerate(self._matches):
                    color = "#ffb74d" if index == self._current_match else "#ffe082"
                    self._match_selections.append(
                        self._make_match_selection(start, end, color)
                    )
            self._apply_extra_selections()

        def _select_match(self, index: int) -> None:
            if not (0 <= index < len(self._matches)):
                return
            start, end = self._matches[index]
            cursor = self.textCursor()
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            self.setTextCursor(cursor)
            self.ensureCursorVisible()

        def _goto_match(self, index: int) -> None:
            if not self._matches:
                return
            self._current_match = index % len(self._matches)
            self._refresh_match_highlights()
            self._update_match_label()
            self._select_match(self._current_match)

        def find_next(self) -> None:
            if not self._search_query:
                return
            if not self._matches:
                self._recompute_matches(select_current=False)
            if not self._matches:
                return
            if self._current_match < 0:
                self._goto_match(
                    self._match_index_at_or_after(self.textCursor().selectionStart())
                )
            else:
                self._goto_match(self._current_match + 1)

        def find_previous(self) -> None:
            if not self._search_query:
                return
            if not self._matches:
                self._recompute_matches(select_current=False)
            if not self._matches:
                return
            if self._current_match < 0:
                self._goto_match(
                    self._match_index_at_or_after(self.textCursor().selectionStart())
                )
            else:
                self._goto_match(self._current_match - 1)

        def replace_current(self, replacement: str) -> None:
            if self.isReadOnly() or not self._matches:
                return
            if not (0 <= self._current_match < len(self._matches)):
                self._current_match = self._match_index_at_or_after(
                    self.textCursor().selectionStart()
                )
            if not (0 <= self._current_match < len(self._matches)):
                return
            start, end = self._matches[self._current_match]
            next_position = start + len(replacement)
            self._suspend_search_updates = True
            try:
                cursor = QTextCursor(self.document())
                cursor.setPosition(start)
                cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
                cursor.insertText(replacement)
            finally:
                self._suspend_search_updates = False
            self._matches = self._collect_matches(self._search_query)
            self._current_match = self._match_index_at_or_after(next_position)
            self._refresh_match_highlights()
            self._update_match_label()
            if self._matches:
                self._select_match(self._current_match)

        def replace_all(self, replacement: str) -> int:
            if self.isReadOnly() or not self._matches:
                return 0
            count = len(self._matches)
            self._suspend_search_updates = True
            try:
                cursor = QTextCursor(self.document())
                cursor.beginEditBlock()
                for start, end in reversed(self._matches):
                    cursor.setPosition(start)
                    cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
                    cursor.insertText(replacement)
                cursor.endEditBlock()
            finally:
                self._suspend_search_updates = False
            self._current_match = -1
            self._recompute_matches(select_current=False)
            return count

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.current_mindes_file = None  # 当前加载的 .mindes 文件绝对路径
        self._project_path = None
        self.selected_solver_path = None  # 当前选中的求解器 exe 的绝对路径
        self.solver_dir = get_solver_dir()  # 求解器根目录（相对主程序）

        # 高亮器管理
        self.mindes_highlighter = None  # .mindes 文件高亮器
        self.report_highlighter = None  # input_report.txt 高亮器
        self.current_highlighter = None  # 当前活跃的高亮器
        self._edit_font_percent = 100
        self._debug_font_percent = 100
        self._view_scroll_progress = {"edit": 0.0, "debug": 0.0}
        self._scroll_restore_generation = 0
        self._pending_scroll_restore_view: str | None = None

        # input report 识别
        self.parsed_definitions = None

        # 项目输出目录 / 进度窗状态
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(PROGRESS_POLL_INTERVAL_MS)
        self._progress_timer.timeout.connect(self._poll_simulation_progress)
        self._progress_stat_path = None
        self._output_project_path_timer = QTimer(self)
        self._output_project_path_timer.setInterval(250)
        self._output_project_path_timer.timeout.connect(
            self._poll_output_project_path_ready
        )
        self._pending_output_project_path: str | None = None

        self.setup_ui()
        self.save_btn.setEnabled(False)
        self.build_btn.setEnabled(False)
        self.run_btn.setEnabled(False)
        self.load_solvers()

    def setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 5)
        layout.setSpacing(5)

        # === 第一部分：顶部控制栏 ===
        top_layout = QHBoxLayout()
        top_layout.setSpacing(10)

        # Solver 下拉框
        self.solver_combo = QComboBox()
        self.solver_combo.setPlaceholderText(tr("build.solver.placeholder"))
        self.solver_combo.currentTextChanged.connect(self.on_solver_selected)
        top_layout.addWidget(QLabel(tr("build.solver.label")))
        top_layout.addWidget(self.solver_combo)

        # Save 按钮（新增）
        self.save_btn = QPushButton(tr("build.save"))
        self.save_btn.clicked.connect(self.save_current_content)
        self.save_btn.setShortcut(QKeySequence("Ctrl+S"))
        self.save_btn.setStyleSheet("""
            QPushButton {
                background-color: #A5D6A7;
                color: black;
                font-weight: bold;
                padding: 4px 8px;
                border: 1px solid #81C784;  /* 可选：加边框更清晰 */
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #81C784;  /* 悬停稍深一点 */
            }
            QPushButton:pressed {
                background-color: #66BB6A;
            }
            QPushButton:disabled {
                background-color: #e0e0e0;
                color: #a0a0a0;
            }
        """)
        top_layout.addWidget(self.save_btn)

        # Build 按钮
        self.build_btn = QPushButton(tr("build.build"))
        self.build_btn.clicked.connect(lambda: self.execute_solver(mode="build"))
        self.build_btn.setShortcut(QKeySequence("Ctrl+B"))
        self.build_btn.setStyleSheet("""
            QPushButton {
                background-color: #90CAF9;
                color: black;
                font-weight: bold;
                padding: 4px 8px;
                border: 1px solid #64B5F6;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #64B5F6;
            }
            QPushButton:pressed {
                background-color: #42A5F5;
            }
            QPushButton:disabled {
                background-color: #e0e0e0;
                color: #a0a0a0;
            }
        """)
        top_layout.addWidget(self.build_btn)

        # === 新增：Debug/Edit 按钮 ===
        self.debug_edit_btn = QPushButton(tr("build.debug_edit"))
        self.debug_edit_btn.clicked.connect(self._switch_to_input_report_if_needed)
        self.debug_edit_btn.setShortcut(QKeySequence("Ctrl+D"))  # 与右键一致
        self.debug_edit_btn.setStyleSheet("""
            QPushButton {
                background-color: #FFECB3;  /* 淡黄色，区别于其他按钮 */
                color: black;
                font-weight: bold;
                padding: 4px 8px;
                border: 1px solid #FFD54F;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #FFD54F;
            }
            QPushButton:pressed {
                background-color: #FFC107;
            }
            QPushButton:disabled {
                background-color: #e0e0e0;
                color: #a0a0a0;
            }
        """)
        top_layout.addWidget(self.debug_edit_btn)

        # Run 按钮
        self.run_btn = QPushButton(tr("build.run"))
        self.run_btn.clicked.connect(lambda: self.execute_solver(mode="run"))
        self.run_btn.setShortcut(QKeySequence("Ctrl+R"))
        self.run_btn.setStyleSheet("""
            QPushButton {
                background-color: #EF9A9A;
                color: black;
                font-weight: bold;
                padding: 4px 8px;
                border: 1px solid #E57373;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #E57373;
            }
            QPushButton:pressed {
                background-color: #EF5350;
            }
            QPushButton:disabled {
                background-color: #e0e0e0;
                color: #a0a0a0;
            }
        """)
        top_layout.addWidget(self.run_btn)

        # === 新增：取消按钮和运行状态 ===
        self.cancel_btn = QPushButton(tr("build.cancel"))
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel_solver)
        self.cancel_btn.setStyleSheet("""
            QPushButton {
                background-color: #FFAB91;
                color: black;
                font-weight: bold;
                padding: 4px 8px;
                border: 1px solid #FF8A65;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #FF8A65;
            }
            QPushButton:pressed {
                background-color: #FF7043;
            }
            QPushButton:disabled {
                background-color: #e0e0e0;
                color: #a0a0a0;
            }
        """)
        top_layout.addWidget(self.cancel_btn)  # 插入到 Run 按钮之后

        # 运行状态管理
        self.solver_thread = None
        self.solver_worker = None
        self.is_running = False
        self._solver_shutdown_in_progress = False
        self._current_run_mode = None

        top_layout.addStretch()
        layout.addLayout(top_layout)

        # === 第二部分：文本编辑区 ===
        self.text_edit = self.CodeEditor()
        self.text_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.text_edit.setTabChangesFocus(False)
        # 关键：启用列选择模式
        self.text_edit.setTextInteractionFlags(
            self.text_edit.textInteractionFlags() | Qt.TextInteractionFlag.TextEditable
        )
        # 并设置：
        self.text_edit.setCenterOnScroll(False)
        # 设置等宽字体以确保字符对齐
        font = QFont()
        # 尝试使用常见的等宽字体，按优先级排序
        font_families = [
            "Consolas",
            "Courier New",
            "Monaco",
            "DejaVu Sans Mono",
            "monospace",
        ]
        for family in font_families:
            font.setFamily(family)
            if font.family() == family:  # 检查字体是否可用
                break
        font.setPointSize(10)
        self.text_edit.setFont(font)
        self._editor_base_font = QFont(font)
        # 强制白色背景，不随系统主题变化
        self.text_edit.setStyleSheet("""
            QPlainTextEdit {{
                background-color: {bg};  /* 淡灰色 */
                color: black;
                selection-background-color: #cce5ff;
                selection-color: black;
                padding: 4px;
                border: 1px solid #ccc;
                border-radius: 4px;
            }}
        """.format(bg=EDITOR_BACKGROUND))
        # 创建高亮器实例
        self.mindes_highlighter = MindesSyntaxHighlighter(self.text_edit.document())
        self.report_highlighter = ReportSyntaxHighlighter(self.text_edit.document())

        # 默认使用 .mindes 高亮器
        self.current_highlighter = self.mindes_highlighter
        self.mindes_highlighter.setDocument(self.text_edit.document())
        self.report_highlighter.setDocument(None)  # 禁用报告高亮器

        self.text_edit.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.text_edit.customContextMenuRequested.connect(self.show_context_menu)
        self.text_edit.copySelectionToEditorRequested.connect(
            self._append_debug_selection_to_edit
        )
        layout.addWidget(self.text_edit)

        # === 第三部分：状态提示栏 + 内嵌进度条 ===
        status_layout = QHBoxLayout()
        status_layout.setContentsMargins(0, 0, 0, 0)
        status_layout.setSpacing(6)

        self.note_label = QLabel(tr("build.note"))
        self.note_label.setStyleSheet("""
                QLabel {
                    background-color: #f0f0f0;
                    color: black;
                    padding: 2px 4px;
                    border: 1px solid #ccc;
                    border-radius: 2px;
                    font-weight: bold;
                }
            """)
        self.status_line = QLabel(tr("build.status.ready"))
        self.update_status(tr("build.status.ready"))  # 初始状态设置
        self.status_line.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.status_line.setCursor(Qt.CursorShape.IBeamCursor)

        # 右侧进度区域（上：文字，下：进度条）
        self.progress_overlay = ProgressOverlayWidget()
        self.progress_overlay.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )

        status_layout.addWidget(self.note_label)
        status_layout.addWidget(self.status_line, 1)  # note 文本控件
        status_layout.addWidget(self.progress_overlay, 1)  # 进度条控件（含上方文字）
        # status_layout.addStretch()
        layout.addLayout(status_layout)
        self._update_progress_overlay()

        # 内部状态
        self.is_showing_report = False  # 是否正在显示 input_report.txt

    def _get_solver_display_name(self) -> str:
        return (
            self.solver_combo.currentText().strip()
            if self.solver_combo.count() > 0
            else ""
        )

    def _get_mindes_display_name(self) -> str:
        return (
            os.path.basename(self.current_mindes_file)
            if self.current_mindes_file
            else ""
        )

    def _update_progress_overlay(
        self,
        progress_value: float | None = None,
        sim_step_value: str | None = None,
        stat_file_found: bool = False,
    ) -> None:
        solver_name = self._get_solver_display_name()
        mindes_name = self._get_mindes_display_name()

        # run 过程中：显示 statistic 文件相关信息
        if self.is_running and self._current_run_mode == "run":
            parts: list[str] = []
            if stat_file_found:
                if progress_value is not None:
                    parts.append(f"progress {progress_value * 100:.1f}%")
                else:
                    parts.append("progress none")
                if sim_step_value is not None and str(sim_step_value).strip():
                    parts.append(f"sim_step {sim_step_value}")
                else:
                    parts.append("sim_step none")
            else:
                # statistic 文件未找到：只显示字段名，不显示数值
                parts.append("progress none")
                parts.append("sim_step none")

            self.progress_overlay.set_progress_value(progress_value)
            self.progress_overlay.set_overlay_text("   ".join(parts))
            return
        # run 前 / run 结束后：显示 solver + 文件名
        self.progress_overlay.set_progress_value(None)
        self.progress_overlay.set_overlay_text(f"<{solver_name}> [{mindes_name}]")

    def _find_first_matching_column_index(
        self, header: list[str], candidates: list[str]
    ) -> int | None:
        header_map = {name.strip().lower(): idx for idx, name in enumerate(header)}
        for candidate in candidates:
            idx = header_map.get(candidate.strip().lower())
            if idx is not None:
                return idx
        return None

    def _reset_inline_progress(self) -> None:
        self._update_progress_overlay()

    def _switch_to_input_report_if_needed(self) -> None:
        """.mindes 文件 和 report 文件互相切换"""
        if self.current_mindes_file:
            if self.is_showing_report:
                self.show_mindes_file()
            else:
                self.save_current_content()
                self.show_input_report()

    def load_solvers(self) -> None:
        """扫描 solver/ 目录下的子文件夹，每个子文件夹视为一个求解器（含 MInDes.exe）"""
        if not self.solver_dir.exists():
            self.update_status(tr("build.status.solver_dir_missing"), error=True)
            return

        solvers: list[tuple[str, str]] = []
        for item in self.solver_dir.iterdir():
            if item.is_dir():
                exe_path = item / "MInDes.exe"
                if exe_path.exists():
                    solvers.append((item.name, str(exe_path.resolve())))
        solvers.sort(key=lambda x: x[0])

        self.solver_combo.clear()
        for name, path in solvers:
            self.solver_combo.addItem(name, path)

        if solvers:
            self.solver_combo.setCurrentIndex(0)
            self.selected_solver_path = solvers[0][1]
        else:
            self.update_status(tr("build.status.no_solvers"), warning=True)

    def on_solver_selected(self, name: str) -> None:
        data = self.solver_combo.currentData()
        if data:
            self.selected_solver_path = data
            self.update_status(tr("build.status.solver_selected", name=name))
        self._update_progress_overlay()

    def _update_editor_actions(self) -> None:
        has_file = bool(self.current_mindes_file)
        self.save_btn.setEnabled(has_file and not self.is_showing_report)
        self.debug_edit_btn.setEnabled(has_file)

    def _apply_editor_mode(self) -> None:
        """根据当前显示状态统一刷新编辑器的可编辑性与相关按钮状态。"""
        is_report_mode = bool(self.is_showing_report)
        self.text_edit.setReadOnly(is_report_mode)
        self.text_edit._find_bar.set_read_only(is_report_mode)
        self._apply_editor_font_scale()
        self._update_editor_actions()

    def _current_editor_view(self) -> str:
        return "debug" if self.is_showing_report else "edit"

    def _capture_editor_scroll_progress(self) -> None:
        view = self._current_editor_view()
        if self._pending_scroll_restore_view == view:
            return
        bar = self.text_edit.verticalScrollBar()
        maximum = bar.maximum()
        ratio = bar.value() / maximum if maximum > 0 else 0.0
        self._view_scroll_progress[view] = max(0.0, min(1.0, ratio))

    def _schedule_editor_scroll_restore(self, view: str) -> None:
        expected_file = self.current_mindes_file
        ratio = self._view_scroll_progress[view]
        self._scroll_restore_generation += 1
        generation = self._scroll_restore_generation
        self._pending_scroll_restore_view = view

        def restore() -> None:
            if generation != self._scroll_restore_generation:
                return
            if self.current_mindes_file != expected_file:
                return
            if self._current_editor_view() != view:
                return
            bar = self.text_edit.verticalScrollBar()
            bar.setValue(round(max(0.0, min(1.0, ratio)) * bar.maximum()))
            self._pending_scroll_restore_view = None

        QTimer.singleShot(0, restore)

    def set_editor_font_scales(self, edit_percent: int, debug_percent: int):
        self._edit_font_percent = max(20, min(300, int(edit_percent)))
        self._debug_font_percent = max(20, min(300, int(debug_percent)))
        self._apply_editor_font_scale()

    def _apply_editor_font_scale(self):
        if not hasattr(self, "text_edit") or not hasattr(self, "_editor_base_font"):
            return
        percent = (
            self._debug_font_percent
            if self.is_showing_report
            else self._edit_font_percent
        )
        font = QFont(self._editor_base_font)
        font.setPointSizeF(self._editor_base_font.pointSizeF() * percent / 100.0)
        self.text_edit.setFont(font)
        self.text_edit.line_number_area.setFont(font)
        self.text_edit.update_line_number_area_width()

    def _set_running_state(
        self,
        running: bool,
        message: str | None = None,
        *,
        error: bool = False,
        warning: bool = False,
        success: bool = False,
        info: bool = False,
    ) -> None:
        self.is_running = running
        has_file = bool(self.current_mindes_file)
        can_start = has_file and not running

        self.build_btn.setEnabled(can_start)
        self.run_btn.setEnabled(can_start)
        self.cancel_btn.setEnabled(running and self.solver_worker is not None)
        self.solver_combo.setEnabled(not running)
        self._update_editor_actions()

        if message:
            self.update_status(
                message,
                error=error,
                warning=warning,
                success=success,
                info=info,
            )

    def _clear_solver_refs(self) -> None:
        self._close_progress_dialog()
        self.solver_thread = None
        self.solver_worker = None
        self._solver_shutdown_in_progress = False
        self.cancel_btn.setEnabled(False)
        if self.current_mindes_file:
            self._set_running_state(False)
        else:
            self.is_running = False
            self.solver_combo.setEnabled(True)
            self._update_editor_actions()

    def set_mindes_content(self, file_path: str, content: str) -> None:
        """由主窗口调用：设置当前 .mindes 文件路径和内容"""
        self.current_mindes_file = os.path.abspath(file_path)
        self._project_path = Path(self.current_mindes_file).with_suffix("")
        self._view_scroll_progress = {"edit": 0.0, "debug": 0.0}
        self._pending_scroll_restore_view = None
        self.is_showing_report = False
        # 确保使用正确的 .mindes 高亮器
        self.switch_highlighter(False)
        self.text_edit.setPlainText(content)
        self.text_edit.document().setModified(False)
        self._apply_editor_mode()
        self._schedule_editor_scroll_restore("edit")
        self._set_running_state(
            self.is_running,
            tr("build.status.loaded", name=os.path.basename(file_path)),
        )
        self._update_progress_overlay()
        # TODO: 可在此处添加语法高亮/着色逻辑（预留）
        # self.highlight_text()

    def _find_progress_stat_file(self) -> Path | None:
        if not self._project_path or not self._project_path.exists():
            return None
        stat_candidates = get_existing_candidates_by_mtime(
            self._project_path, STAT_CANDIDATES
        )
        return stat_candidates[0] if stat_candidates else None

    def _read_latest_progress_info(
        self, stat_path: Path
    ) -> tuple[float | None, str | None]:
        try:
            with open(stat_path, "r", encoding="utf-8") as f:
                lines = [line.strip() for line in f if line.strip()]
        except OSError:
            return None, None

        if len(lines) < 2:
            return None, None

        header = re.split(r"\s+", lines[0].strip())

        progress_idx = self._find_first_matching_column_index(
            header, PROGRESS_COLUMN_CANDIDATES
        )
        sim_step_idx = self._find_first_matching_column_index(
            header, SIM_STEP_COLUMN_CANDIDATES
        )

        progress_value = None
        sim_step_value = None

        for line in reversed(lines[1:]):
            parts = re.split(r"\s+", line.strip())

            if (
                progress_value is None
                and progress_idx is not None
                and progress_idx < len(parts)
            ):
                try:
                    value = float(parts[progress_idx])
                    if 0.0 <= value <= 1.0:
                        progress_value = value
                except ValueError:
                    import traceback

                    traceback.print_exc()

            if (
                sim_step_value is None
                and sim_step_idx is not None
                and sim_step_idx < len(parts)
            ):
                value = parts[sim_step_idx].strip()
                if value:
                    sim_step_value = value

            if progress_value is not None and sim_step_value is not None:
                break

        return progress_value, sim_step_value

    def _poll_simulation_progress(self) -> None:
        if not self.is_running or self._current_run_mode != "run":
            return
        # 还没锁定统计文件，就持续查找
        self._progress_stat_path = self._find_progress_stat_file()
        if self._progress_stat_path is None:
            self._update_progress_overlay(stat_file_found=False)
            return
        progress_value, sim_step_value = self._read_latest_progress_info(
            self._progress_stat_path
        )
        self._update_progress_overlay(
            progress_value=progress_value,
            sim_step_value=sim_step_value,
            stat_file_found=True,
        )

    def _close_progress_dialog(self) -> None:
        if self._progress_timer.isActive():
            self._progress_timer.stop()
        self._progress_stat_path = None
        self._reset_inline_progress()

    def _stop_output_project_path_watch(self) -> None:
        if self._output_project_path_timer.isActive():
            self._output_project_path_timer.stop()
        self._pending_output_project_path = None

    def _start_output_project_path_watch(self, result_dir: str) -> None:
        self._pending_output_project_path = result_dir
        if not self._output_project_path_timer.isActive():
            self._output_project_path_timer.start()
        self._poll_output_project_path_ready()

    def _poll_output_project_path_ready(self) -> None:
        if not self._pending_output_project_path:
            self._stop_output_project_path_watch()
            return

        if os.path.isdir(self._pending_output_project_path):
            result_dir = self._pending_output_project_path
            self._stop_output_project_path_watch()
            self.outputProjectPathPrepared.emit(result_dir)

    def on_solver_started(self) -> None:
        """进程已成功启动，启用 Cancel 按钮"""
        self._set_running_state(True, tr("build.status.started"), success=True)

        if self._current_run_mode == "run":
            self._update_progress_overlay(stat_file_found=False)
            if not self._progress_timer.isActive():
                self._progress_timer.start()
            self._poll_simulation_progress()
        else:
            self._reset_inline_progress()

    def on_solver_finished(self) -> None:
        result_dir = (
            os.path.splitext(self.current_mindes_file)[0]
            if self.current_mindes_file
            else ""
        )
        self._poll_output_project_path_ready()
        self._close_progress_dialog()
        self._stop_output_project_path_watch()
        self._set_running_state(False, tr("build.status.finished"), success=True)
        if result_dir:
            self.simulationFinished.emit(result_dir)

    def on_solver_error(self, error_msg: str) -> None:
        self._close_progress_dialog()
        self._stop_output_project_path_watch()
        self._set_running_state(
            False, tr("build.status.error", error=error_msg), error=True
        )
        QMessageBox.critical(self, tr("build.dialog.solver_error"), error_msg)

    def _reset_buttons(self) -> None:
        """恢复按钮状态"""
        self._set_running_state(False)

    def cancel_solver(self) -> None:
        """取消正在运行的求解器"""
        if self.solver_worker and self.is_running:
            self.cancel_btn.setEnabled(False)
            self.update_status(tr("build.status.terminating"), warning=True)
            self.solver_worker.cancel()

    def execute_solver(self, mode: str) -> None:
        if not self.current_mindes_file:
            QMessageBox.warning(
                self,
                tr("build.dialog.no_file.title"),
                tr("build.dialog.no_file.body"),
            )
            return
        if not self.selected_solver_path:
            QMessageBox.warning(
                self,
                tr("build.dialog.no_solver.title"),
                tr("build.dialog.no_solver.body"),
            )
            return
        if self.is_running:
            QMessageBox.information(
                self,
                tr("build.dialog.busy.title"),
                tr("build.dialog.busy.running"),
            )
            return  # 防止重复点击
        if self.solver_worker or self.solver_thread:
            QMessageBox.information(
                self,
                tr("build.dialog.busy.title"),
                tr("build.dialog.busy.cleanup"),
            )
            return

        # 保存 .mindes 文件
        if not self.save_current_content():
            return

        mindes_abs = os.path.abspath(self.current_mindes_file)
        result_dir = os.path.splitext(mindes_abs)[0]
        solver_dir = os.path.dirname(self.selected_solver_path)
        omp_threads = max(1, (os.cpu_count() or 2) - 1)
        self._set_running_state(
            True, tr("build.status.launching", mode=mode), info=True
        )
        self._current_run_mode = mode

        # === 根据 mode 准备参数 ===
        cleanup_files = []  # 要在 solver 结束后删除的文件列表

        if mode == "build":
            # 生成 start.in（CRLF）
            start_in = os.path.join(solver_dir, "start.in")
            with open(start_in, "w", newline="\r\n", encoding="utf-8") as f:
                f.write(mindes_abs + "\n")
            # 生成 path.in（CRLF）
            path_in = os.path.join(solver_dir, "path.in")
            with open(path_in, "w", newline="\r\n", encoding="utf-8") as f:
                f.write(mindes_abs + "\n")
                f.write("-B\n")
            cleanup_files = [start_in, path_in]
            input_base_for_worker = None
            should_cleanup = True
        elif mode == "run":
            # Run 模式：直接传 .mindes 路径作为参数
            input_base_for_worker = mindes_abs
            should_cleanup = False
            cleanup_files = []
            # 先清掉旧的进度窗状态，等待 solver 启动后再轮询检测统计文件
            self._close_progress_dialog()
            self._progress_stat_path = None
            self._update_progress_overlay(stat_file_found=False)
        else:
            self._set_running_state(
                False, tr("build.status.unknown_mode", mode=mode), error=True
            )
            return

        # === 启动后台线程 ===
        self.solver_thread = QThread(self)
        self.solver_worker = SolverRunner(
            solver_path=self.selected_solver_path,
            input_base=input_base_for_worker,
            cwd=solver_dir,
            cleanup_files=cleanup_files if should_cleanup else [],
            omp_threads=omp_threads,
        )
        self.solver_worker.moveToThread(self.solver_thread)

        # 连接信号
        self.solver_thread.started.connect(self.solver_worker.run)
        self.solver_worker.started.connect(self.on_solver_started)
        self.solver_worker.finished.connect(self.on_solver_finished)
        self.solver_worker.error.connect(self.on_solver_error)
        self.solver_worker.canceled.connect(self.on_solver_canceled)

        # 清理
        self.solver_worker.finished.connect(self.solver_thread.quit)
        self.solver_worker.error.connect(self.solver_thread.quit)
        self.solver_worker.canceled.connect(self.solver_thread.quit)
        self.solver_thread.finished.connect(self.solver_worker.deleteLater)
        self.solver_thread.finished.connect(self.solver_thread.deleteLater)
        self.solver_thread.finished.connect(self._clear_solver_refs)

        self.cancel_btn.setEnabled(True)
        self.solver_thread.start()
        # Wait until the result directory exists before announcing it.
        self._start_output_project_path_watch(result_dir)

    def on_worker_done(self) -> None:
        """兼容旧接口：统一通过线程 finished 完成清理。"""
        if self.solver_thread and self.solver_thread.isRunning():
            self.solver_thread.quit()
            self.solver_thread.wait(2000)

    def shutdown_solver(self, timeout_ms: int = 5000) -> bool:
        """在主窗口关闭时安全停止后台 solver。"""
        self._close_progress_dialog()
        if not self.solver_worker or not self.solver_thread:
            return True
        if self._solver_shutdown_in_progress:
            return False

        self._solver_shutdown_in_progress = True
        if self.is_running:
            self.cancel_btn.setEnabled(False)
            self.update_status(tr("build.status.stopping"), warning=True)
            self.requestCancelSolver.emit()

        if self.solver_thread.isRunning():
            self.solver_thread.quit()
            if self.solver_thread.wait(timeout_ms):
                return True
            self.update_status(tr("build.status.stop_failed"), warning=True)
            return False
        return True

    def show_context_menu(self, pos: Any) -> None:
        """右键菜单处理"""
        menu = QMenu(self)
        cursor = self.text_edit.textCursor()
        has_selection = not cursor.selectedText().strip() == ""

        if not self.is_showing_report:
            # 显示 .mindes 文件时的菜单
            save_action = menu.addAction(tr("build.menu.save"))
            Build_action = menu.addAction(tr("build.menu.build"))
            read_report_action = menu.addAction(tr("build.menu.debug"))
            Run_action = menu.addAction(tr("build.menu.run"))
            Cancel_action = menu.addAction(tr("build.menu.cancel"))
            menu.addSeparator()
            if has_selection:
                copy_action = menu.addAction(tr("build.menu.copy"))
                cut_action = menu.addAction(tr("build.menu.cut"))
            else:
                menu.addAction(tr("common.no_selection")).setEnabled(False)
                copy_action = None
                cut_action = None
            paste_action = menu.addAction(tr("build.menu.paste"))
            menu.addSeparator()
            find_action = menu.addAction(tr("build.menu.find"))
            replace_action = menu.addAction(tr("build.menu.replace"))
            menu.addSeparator()
            custom_def_action = menu.addAction(tr("build.menu.custom_definitions"))
            input_helper_action = menu.addAction(tr("build.menu.input_helper"))
            if has_selection:
                selected_text = cursor.selectedText()
                if self._is_valid_for_input_helper(selected_text):
                    input_helper_action.setEnabled(True)
                else:
                    input_helper_action.setEnabled(False)
            else:
                input_helper_action.setEnabled(False)
            action = menu.exec(self.text_edit.mapToGlobal(pos))
            if action == read_report_action:
                self._switch_to_input_report_if_needed()
            elif action == save_action:
                self.save_current_content()
            elif action == Build_action:
                self.execute_solver(mode="build")
            elif action == Run_action:
                self.execute_solver(mode="run")
            elif action == Cancel_action:
                self.cancel_solver()
            elif action == custom_def_action:
                self._refresh_parsed_definitions()
                self.show_custom_definitions_popup()
            elif action == copy_action:
                self.text_edit.copy()
            elif action == cut_action:
                self.text_edit.cut()
            elif action == paste_action:
                self.text_edit.paste()
            elif action == find_action:
                self.text_edit.open_find_bar(show_replace=False)
            elif action == replace_action:
                self.text_edit.open_find_bar(show_replace=True)
            elif action == input_helper_action and has_selection:
                self._launch_input_helper(cursor.selectedText())
        else:
            if has_selection:
                copy_action = menu.addAction(tr("common.copy"))
                copy_to_edit_action = menu.addAction(tr("build.menu.copy_to_editor"))
            else:
                menu.addAction(tr("common.no_selection")).setEnabled(False)
                copy_action = None
                copy_to_edit_action = None
            find_action = menu.addAction(tr("build.menu.find"))
            replace_action = menu.addAction(tr("build.menu.replace"))
            menu.addSeparator()
            read_write_action = menu.addAction(tr("build.menu.edit_infile"))
            action = menu.exec(self.text_edit.mapToGlobal(pos))
            if action == copy_action and has_selection:
                self.text_edit.copy()
            elif action == copy_to_edit_action and has_selection:
                self._append_debug_selection_to_edit()
            elif action == find_action:
                self.text_edit.open_find_bar(show_replace=False)
            elif action == replace_action:
                self.text_edit.open_find_bar(show_replace=True)
            elif action == read_write_action:
                self._switch_to_input_report_if_needed()

    def _refresh_parsed_definitions(self) -> None:
        """重新读取 input_report.txt 并更新 self.parsed_definitions"""
        if not self.current_mindes_file:
            self.parsed_definitions = None
            return

        mindes_base = os.path.splitext(self.current_mindes_file)[0]
        report_path = os.path.join(mindes_base, "input_report.txt")

        if not os.path.exists(report_path):
            self.parsed_definitions = None
            return

        try:
            self.parsed_definitions = self.parse_input_report(report_path)
            self.update_status(tr("build.status.definitions_reloaded"), success=True)
        except Exception as e:
            self.update_status(
                tr("build.status.definitions_reload_failed", error=e), error=True
            )
            self.parsed_definitions = None

    def on_solver_canceled(self) -> None:
        self._close_progress_dialog()
        self._stop_output_project_path_watch()
        self._set_running_state(False, tr("build.status.canceled"), warning=True)

    def show_input_report(self) -> None:
        """显示 input_report.txt 文件"""
        if not self.current_mindes_file:
            return
        # 构建 input_report.txt 路径
        mindes_base = os.path.splitext(self.current_mindes_file)[0]
        report_path = os.path.join(mindes_base, "input_report.txt")
        if os.path.exists(report_path):
            try:
                with open(report_path, "r", encoding="utf-8") as f:
                    content = f.read()
                self._capture_editor_scroll_progress()
                self.is_showing_report = True
                # 切换高亮器
                self.switch_highlighter(True)
                self.text_edit.setPlainText(content)
                self.text_edit.document().setModified(False)
                self._apply_editor_mode()
                self._schedule_editor_scroll_restore("debug")
                self.update_status(tr("build.status.showing_report"))
            except Exception as e:
                self.update_status(
                    tr("build.status.report_read_failed", error=e), error=True
                )
        else:
            self.update_status(tr("build.status.report_missing"), warning=True)

    def _replace_selected_text(self, new_text: str):
        """替换当前选中文本"""
        cursor = self.text_edit.textCursor()
        cursor.insertText(new_text)
        self.text_edit.setTextCursor(cursor)

    def _append_debug_selection_to_edit(self) -> None:
        """将 Debug 窗口选中内容去前导标记后追加到 Edit 窗口末尾并切换。"""
        if not self.is_showing_report:
            return
        selected_text = self.text_edit.textCursor().selectedText()
        if not selected_text.strip():
            return
        text = selected_text.replace("\u2029", "\n")
        text = DEBUG_COPY_PREFIX_PATTERN.sub("", text).strip("\n")
        if not text.strip():
            return

        self.show_mindes_file()
        if self.is_showing_report:
            return  # 切换失败
        # 取消切换到 Edit 时的旧滚动位置恢复，确保能看到末尾追加的内容
        self._scroll_restore_generation += 1
        self._pending_scroll_restore_view = None

        editor = self.text_edit
        current_content = editor.toPlainText()
        separator = "\n" if current_content and not current_content.endswith("\n") else ""
        cursor = editor.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(separator + text)
        editor.setTextCursor(cursor)
        editor.document().setModified(True)
        editor.ensureCursorVisible()
        editor.setFocus()
        self._update_editor_actions()
        self.update_status(tr("build.status.copied_to_editor"), success=True)

    def show_mindes_file(self) -> None:
        """切换回 .mindes 文件显示"""
        if not self.current_mindes_file:
            return
        try:
            with open(self.current_mindes_file, "r", encoding="utf-8") as f:
                content = f.read()
            self._capture_editor_scroll_progress()
            self.is_showing_report = False
            # 切换高亮器
            self.switch_highlighter(False)
            self.text_edit.setPlainText(content)
            self.text_edit.document().setModified(False)
            self._apply_editor_mode()
            self._schedule_editor_scroll_restore("edit")
            self.update_status(
                tr(
                    "build.status.editing",
                    name=os.path.basename(self.current_mindes_file),
                )
            )
        except Exception as e:
            self.update_status(tr("build.status.reload_failed", error=e), error=True)

    def update_status(
        self,
        message: str,
        error: bool = False,
        warning: bool = False,
        success: bool = False,
        info: bool = False,
    ) -> None:
        """更新状态栏消息和颜色"""
        self.status_line.setText(message)

        if error:
            self.status_line.setStyleSheet("""
                QLabel {
                    background-color: #f0f0f0;  /* 淡灰色 */
                    color: red;
                    padding: 2px 4px;
                    border: 1px solid #ccc;
                    border-radius: 2px;
                    font-weight: bold;
                }
            """)
        elif warning:
            self.status_line.setStyleSheet("""
                QLabel {
                    background-color: #f0f0f0;
                    color: orange;
                    padding: 2px 4px;
                    border: 1px solid #ccc;
                    border-radius: 2px;
                    font-weight: bold;
                }
            """)
        elif success:
            self.status_line.setStyleSheet("""
                QLabel {
                    background-color: #f0f0f0;
                    color: green;
                    padding: 2px 4px;
                    border: 1px solid #ccc;
                    border-radius: 2px;
                    font-weight: bold;
                }
            """)
        elif info:
            self.status_line.setStyleSheet("""
                QLabel {
                    background-color: #f0f0f0;
                    color: blue;
                    padding: 2px 4px;
                    border: 1px solid #ccc;
                    border-radius: 2px;
                    font-weight: bold;
                }
            """)
        else:
            self.status_line.setStyleSheet("""
                QLabel {
                    background-color: #f0f0f0;
                    color: gray;
                    padding: 2px 4px;
                    border: 1px solid #ccc;
                    border-radius: 2px;
                    font-weight: bold;
                }
            """)

    def get_current_content(self) -> str:
        """获取当前文本编辑器的内容"""
        return self.text_edit.toPlainText()

    def has_unsaved_changes(self) -> bool:
        return bool(
            self.current_mindes_file
            and not self.is_showing_report
            and self.text_edit.document().isModified()
        )

    def save_current_content(self) -> bool:
        """保存当前内容到 .mindes 文件（如果存在）"""
        if self.current_mindes_file and not self.is_showing_report:
            try:
                content = self.get_current_content()
                with open(
                    self.current_mindes_file, "w", newline="\n", encoding="utf-8"
                ) as f:
                    f.write(content)
                self.text_edit.document().setModified(False)
                self.update_status(tr("build.status.saved"), success=True)
                return True
            except Exception as e:
                self.update_status(tr("build.status.save_failed", error=e), error=True)
                return False
        return False

    def parse_input_report(self, report_path: str) -> dict[str, list[dict[str, Any]]]:
        """增强版解析：通过定位权威区块位置，避免用户输入干扰"""
        with open(report_path, "r", encoding="utf-8") as f:
            lines = [line.rstrip("\n") for line in f.readlines()]

        # === 第一阶段：扫描所有关键标题的行号 ===
        macro_first_line = None
        default_func_first_line = None
        var_last_line = None
        func_last_line = None
        param_last_line = None

        for i, line in enumerate(lines):
            if "M a c r o" in line and macro_first_line is None:
                macro_first_line = i
            if "default functions" in line and default_func_first_line is None:
                default_func_first_line = i
            if "NO.\t\tVARIABLE\t|VALUE" in line:
                var_last_line = i  # 覆盖之前的，保留最后一个
            if "NO.\t\tFUNCTIONS\t|CONTENT" in line:
                func_last_line = i
            if "Parameters Definition" in line:
                param_last_line = i

        # === 提取内置函数（从第一个 default functions 行）===
        builtin_funcs = self._extract_builtin_functions_from_line(
            lines[default_func_first_line]
            if default_func_first_line is not None
            else ""
        )

        # === 初始化结果容器 ===
        variables: list[dict[str, Any]] = []
        functions: list[dict[str, Any]] = []
        parameters: list[dict[str, str]] = []
        macros: list[dict[str, str]] = []
        func_names: set[str] = set()

        # === 第二阶段：按区块位置解析 ===

        # ---- 1. Macros (从第一个 "M a c r o" 到下一个分隔线) ----
        if macro_first_line is not None:
            i = macro_first_line + 1
            while i < len(lines) and not self._is_section_separator(lines[i]):
                self._parse_macro_line(lines[i], macros)
                i += 1

        # ---- 2. Variables (从最后一个 "VARIABLE" 表头后开始，到分隔线结束) ----
        if var_last_line is not None:
            i = (
                var_last_line + 2
            )  # 跳过表头和分隔线（如 "-0| VarName|0.1" 前有一行 "----"）
            while i < len(lines) and not self._is_section_separator(lines[i]):
                self._parse_variable_line(lines[i], variables, func_names)
                i += 1

        # ---- 3. Functions (从最后一个 "FUNCTIONS" 表头后开始) ----
        if func_last_line is not None:
            i = func_last_line + 2
            while i < len(lines) and not self._is_section_separator(lines[i]):
                self._parse_function_line(
                    lines[i], functions, func_names, builtin_funcs
                )
                i += 1

        # ---- 4. Parameters (从最后一个 "Parameters Definition" 后的第一个 "> ..." 行开始) ----
        if param_last_line is not None:
            i = param_last_line + 1
            # 跳过空行和注释，直到遇到以 "> " 开头的行
            while i < len(lines):
                stripped = lines[i].strip()
                if stripped.startswith(">"):
                    break
                i += 1
            # 从该行开始，一直解析到文件结束（参数区无显式结束标记）
            while i < len(lines):
                stripped = lines[i].strip()
                if stripped.startswith(">"):
                    self._parse_parameter_line(stripped, parameters)
                i += 1

        return {
            "variables": variables,
            "functions": functions,
            "parameters": parameters,
            "macros": macros,
        }

    def _extract_builtin_functions_from_line(self, line: str) -> set[str]:
        """从单行 'default functions : "..."' 中提取函数名"""
        default_hardcoded = {
            "pow",
            "sin",
            "cos",
            "exp",
            "log",
            "sqrt",
            "ln",
            "abs",
            "tan",
            "asin",
            "acos",
            "atan",
        }
        if not line or "default functions" not in line:
            return default_hardcoded

        import re

        matches = re.findall(r'"([^"]+)"', line)
        builtin_set: set[str] = set()
        for match in matches:
            func_name = match.split("(", 1)[0].strip()
            if func_name:
                builtin_set.add(func_name)
        return builtin_set if builtin_set else default_hardcoded

    def _is_section_separator(self, line: str) -> bool:
        """判断一行是否为区块分隔线（支持 ==== 或 ----- 等）"""
        s = line.strip()
        if not s:
            return False
        # 全是 = 或 -（允许中间有空格？但通常没有）
        if all(c == "=" for c in s) or all(c == "-" for c in s):
            return True
        # 或以多个 = / - 开头（如 debug 分隔线）
        if s.startswith("===") or s.startswith("---"):
            return True
        return False

    def _parse_function_line(
        self,
        line: str,
        functions: list[dict[str, Any]],
        func_names: set[str],
        builtin_funcs: set[str],
    ) -> None:
        parts = [p.strip().replace("\t", " ") for p in line.split("|")]
        parts = [p for p in parts if p]
        if len(parts) >= 3:
            no_str, name, expr = parts[0], parts[1], parts[2]
            if no_str.isdigit():
                no = int(no_str)
                if name not in builtin_funcs:
                    cleaned_expr = self.clean_function_expression(expr)
                    functions.append({"no": no, "name": name, "expr": cleaned_expr})
                    func_names.add(name)

    def _parse_variable_line(
        self, line: str, variables: list[dict[str, Any]], func_names: set[str]
    ) -> None:
        parts = [p.strip().replace("\t", " ") for p in line.split("|")]
        parts = [p for p in parts if p]
        if len(parts) >= 3:
            no_str, name, value = parts[0], parts[1], parts[2]
            if no_str.isdigit():
                no = int(no_str)
                # 跳过纯数字名 和 已知函数名
                if not name.isdigit() and name not in func_names:
                    variables.append({"no": no, "name": name, "value": value})

    def _parse_parameter_line(
        self, line: str, parameters: list[dict[str, str]]
    ) -> None:
        import re

        match = re.match(r">\s*\[([^\]]+)\]\s*([^=]+?)\s*=\s*(.+)", line)
        if match:
            tag, name, value = match.groups()
            name = name.strip()
            value = value.strip()
            # 跳过带索引的参数名，如 a(1), b[2], c{3}
            if re.search(r"[\(\[\{]\d+[\)\]\}]$", name) or re.search(
                r"\w+\(\d+\)$", name
            ):
                return
            parameters.append({"tag": tag, "name": name, "value": value})

    def _parse_macro_line(self, line: str, macros: list[dict[str, str]]) -> None:
        """
        解析宏定义行，支持一行多个宏（以逗号分隔的 $...$ = ... 模式）
        示例：
          '1.tube , $TUBE[1,10,2]$ = 1,3,5,7,9'
          '2.rand , $RAND_INT[1,10]$ = 1 - 10 , $RAND_REAL[1,10]$ = 1.000000 - 10.000000'
        """
        import re

        # 移除行首编号（如 "1.", "2."）
        line = re.sub(r"^\d+\.\w*\s*,?\s*", "", line)

        # 分割逗号，但注意值中可能含逗号（如 "1,3,5"），所以不能简单 split(',')
        # 改为：用正则匹配所有 $NAME[...]$ = value 模式
        # 注意：value 可能包含空格、连字符、数字、小数等

        # 先找出所有 $...$ 部分
        macro_pattern = r"\$([A-Za-z_]\w*)$$([^$$]*)\$\s*=\s*(.*?)(?=\s*,\s*\$|$)"
        # 解释：
        # - \$([A-Za-z_]\w*)$$([^$$]*)\$  → 捕获 NAME 和 [...]（不含 $）
        # - \s*=\s*                        → 等号
        # - (.*?)                          → 非贪婪捕获值
        # - (?=\s*,\s*\$|$)               → 后瞻：直到下一个 ", $" 或行尾

        matches = re.findall(macro_pattern, line)
        for name, signature, value in matches:
            macros.append(
                {
                    "name": name,
                    "signature": signature,  # 如 "[1,10,2]"
                    "value": value.strip(),
                }
            )

    def switch_highlighter(self, is_report_file: bool):
        """切换语法高亮器

        Args:
            is_report_file: True 表示切换到 report 高亮器，False 表示切换到 mindes 高亮器
        """
        if is_report_file:
            if self.current_highlighter != self.report_highlighter:
                # 切换到报告高亮器
                if self.mindes_highlighter is not None:
                    self.mindes_highlighter.setDocument(None)
                if self.report_highlighter is not None:
                    self.report_highlighter.setDocument(self.text_edit.document())
                self.current_highlighter = self.report_highlighter
        else:
            if self.current_highlighter != self.mindes_highlighter:
                # 切换到 .mindes 高亮器
                if self.report_highlighter is not None:
                    self.report_highlighter.setDocument(None)
                if self.mindes_highlighter is not None:
                    self.mindes_highlighter.setDocument(self.text_edit.document())
                self.current_highlighter = self.mindes_highlighter

    def _build_merged_definitions_data(
        self, variables: list[dict[str, Any]], functions: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """
        将变量列表和函数列表按名称合并，生成用于表格显示的统一数据列表。

        返回: List[Dict]，每个 dict 包含:
            - no: int
            - name: str
            - expression: str ('-' if no function)
            - value: str ('-' if no variable)
            - has_var: bool
            - has_func: bool
        """
        name_map: dict[str, dict[str, Any]] = {}

        # 处理变量
        for var in variables:
            name = var["name"]
            name_map[name] = {
                "no": var["no"],
                "name": name,
                "expression": "-",
                "value": var["value"],
                "has_var": True,
                "has_func": False,
            }

        # 处理函数（可能与变量同名）
        for func in functions:
            name = func["name"]
            if name in name_map:
                # 同名：补充表达式
                name_map[name]["expression"] = func["expr"]
                name_map[name]["has_func"] = True
            else:
                # 纯函数
                name_map[name] = {
                    "no": func["no"],
                    "name": name,
                    "expression": func["expr"],
                    "value": "-",
                    "has_var": False,
                    "has_func": True,
                }

        # 转为列表并排序
        all_items = list(name_map.values())
        all_items.sort(key=lambda x: x["no"])
        return all_items

    def _populate_definition_table(
        self, table: QTableWidget, items: list[dict[str, Any]]
    ) -> None:
        """
        将合并后的定义项列表填充到 QTableWidget 中。

        :param table: 目标表格控件
        :param items: 来自 _build_merged_definitions_data 的列表
        """
        table.setRowCount(len(items))
        for row, item in enumerate(items):
            name_item = QTableWidgetItem(item["name"])
            # 仅纯函数名称加粗（变量或合并项不加粗）
            if item["has_func"] and not item["has_var"]:
                font = name_item.font()
                font.setBold(True)
                name_item.setFont(font)
            elif item["has_func"] and item["has_var"]:
                font = name_item.font()
                font.setBold(True)
                name_item.setFont(font)
            table.setItem(row, 0, name_item)
            table.setItem(row, 1, QTableWidgetItem(item["value"]))
            table.setItem(row, 2, QTableWidgetItem(item["expression"]))

    def show_custom_definitions_popup(self) -> None:
        variables = (
            self.parsed_definitions.get("variables", [])
            if self.parsed_definitions
            else []
        )
        functions = (
            self.parsed_definitions.get("functions", [])
            if self.parsed_definitions
            else []
        )

        if not variables and not functions:
            QMessageBox.information(
                self,
                tr("build.definitions.title"),
                tr("build.definitions.empty"),
            )
            return

        # 创建非模态浮动窗口
        popup = QWidget(self, Qt.WindowType.Window)
        popup.setWindowTitle(tr("build.definitions.title"))
        popup.resize(500, 400)
        layout = QVBoxLayout(popup)

        # 创建表格
        table = QTableWidget()
        table.setColumnCount(3)
        table.setHorizontalHeaderLabels(
            [tr("common.name"), tr("common.value"), tr("common.expression")]
        )
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectItems
        )  # 允许选中单个单元格
        table.setSortingEnabled(True)

        all_items = self._build_merged_definitions_data(variables, functions)
        all_items.sort(key=lambda x: x["no"])

        self._populate_definition_table(table, all_items)

        # === 列宽调整策略 ===
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)  # Name
        header.setSectionResizeMode(
            1, QHeaderView.ResizeMode.Interactive
        )  # Expression (可拖)
        header.setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )  # Value (填充剩余)

        # 存储引用，用于刷新（使用 setattr 以避免类型检查错误）
        setattr(popup, "table", table)
        setattr(
            popup, "all_items", all_items
        )  # 初始数据（仅用于类型判断，实际刷新会重载）

        # === 右键菜单 ===
        def show_context_menu(pos: Any) -> None:
            context_menu = QMenu(popup)
            copy_action = context_menu.addAction(tr("common.copy"))
            refresh_action = context_menu.addAction(tr("common.refresh"))

            action = context_menu.exec(table.viewport().mapToGlobal(pos))
            if action == copy_action:
                selected = table.selectedItems()
                if selected:
                    text = selected[0].text()
                    QApplication.clipboard().setText(text)
            elif action == refresh_action:
                self._refresh_custom_definitions_table(popup)

        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(show_context_menu)

        layout.addWidget(table)
        close_btn = QPushButton(tr("common.close"))
        close_btn.clicked.connect(popup.close)
        layout.addWidget(close_btn)

        popup.show()
        popup.raise_()
        popup.activateWindow()

    def _refresh_custom_definitions_table(self, popup_widget: QWidget) -> None:
        """刷新弹窗中的表格内容，并保持与主弹窗一致的合并逻辑"""
        if self.current_mindes_file is None:
            print("current_mindes_file lost")
            return
        mindes_base = os.path.splitext(self.current_mindes_file)[0]
        report_path = os.path.join(mindes_base, "input_report.txt")

        if not os.path.exists(report_path):
            QMessageBox.warning(
                popup_widget,
                tr("build.definitions.refresh_failed"),
                tr("build.definitions.report_missing"),
            )
            return

        try:
            new_parsed = self.parse_input_report(report_path)
            variables = new_parsed.get("variables", [])
            functions = new_parsed.get("functions", [])

            all_items = self._build_merged_definitions_data(variables, functions)
            all_items.sort(key=lambda x: x["no"])

            # 清空并重填表格
            table: Any = getattr(popup_widget, "table", None)
            if table is None:
                print("popup widget doesn't have attribute 'table'")
                return

            self._populate_definition_table(table, all_items)

            # 关键：同步主状态，确保下次打开弹窗也是最新合并数据
            self.parsed_definitions = new_parsed
            self.update_status(tr("build.definitions.refreshed"), success=True)

        except Exception as e:
            QMessageBox.critical(
                popup_widget,
                tr("build.definitions.refresh_error"),
                tr("build.definitions.refresh_error_body", error=e),
            )
            self.update_status(
                tr("build.definitions.refresh_status_failed", error=e), error=True
            )

    def clean_function_expression(self, expr: str) -> str:
        """
        清理函数表达式中的调试标记
        示例:
          输入: '+{+[(VarName)*pow(VarName,2)]}'
          输出: 'VarName * pow(VarName, 2)'
        """
        s = expr.strip()
        if not s:
            return expr

        # 移除最外层的 { } 或 [ ]（递归移除）
        while (s.startswith("{") and s.endswith("}")) or (
            s.startswith("[") and s.endswith("]")
        ):
            s = s[1:-1].strip()

        # 移除所有前导 '+'（包括 "+(" 和 "+Var"）
        import re

        # 处理 "+(...)" → "(...)"
        s = re.sub(r"\+\s*\(", "(", s)
        # 处理 "+变量" → "变量"
        s = re.sub(r"\+\s*([a-zA-Z_]\w*)", r"\1", s)
        # 处理 "+数字" → "数字"
        s = re.sub(r"\+\s*(\d+(?:\.\d+)?)", r"\1", s)
        # 移除孤立的 '+'（如结尾）
        s = re.sub(r"\+\s*", " ", s)

        # 可选：美化运算符（增加空格）
        s = re.sub(r"(\w)\*", r"\1 * ", s)
        s = re.sub(r"\*(\w)", r" * \1", s)

        # 合并多余空格
        s = re.sub(r"\s+", " ", s).strip()

        return s if s else expr

    ###################################################################################
    # INPUT HELPER MANAGER
    def _is_valid_for_input_helper(self, text: str) -> bool:
        """判断选中文本是否符合任一 Input Helper 的触发条件"""
        return self._is_tuple_pattern(text)

    def _launch_input_helper(self, selected_text: str) -> None:
        """根据选中文本类型，启动对应的 Input Helper 弹窗"""
        text = selected_text.strip()

        if self._is_tuple_pattern(text):
            self._show_tuple_helper(text)
        else:
            QMessageBox.information(
                self,
                tr("build.input_helper.title"),
                tr("build.input_helper.unavailable"),
            )

    # ----------------------------------------------------------------------------------
    def _is_tuple_pattern(self, text: str) -> bool:
        # 匹配 (a, b, c) 形式的元组
        return re.fullmatch(r"\([^)]+\)", text.strip()) is not None

    def _show_tuple_helper(self, current_text: str) -> None:
        """辅助生成元组 (a, b, c)"""
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("build.tuple_helper.title"))
        layout = QVBoxLayout(dialog)

        label = QLabel(tr("build.tuple_helper.label"))
        layout.addWidget(label)

        text_edit = QTextEdit()
        # 解析当前值（如 "(1, 2, 3)" → ["1", "2", "3"]）
        inner = current_text.strip()[1:-1] if len(current_text) > 2 else ""
        items = [x.strip() for x in inner.split(",")] if inner else []
        text_edit.setPlainText("\n".join(items))
        layout.addWidget(text_edit)

        btn_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        btn_box.accepted.connect(dialog.accept)
        btn_box.rejected.connect(dialog.reject)
        layout.addWidget(btn_box)

        if dialog.exec() == QDialog.DialogCode.Accepted:
            lines = text_edit.toPlainText().splitlines()
            new_tuple = (
                "(" + ", ".join(line.strip() for line in lines if line.strip()) + ")"
            )
            self._replace_selected_text(new_tuple)


###################################################################################
