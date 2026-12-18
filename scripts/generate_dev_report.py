r"""Generate the MInDes-UI VTS viewer development summary PDF.

The report is assembled from:
* user-provided UI screenshots stored in the VS Code chat image folder;
* diagrams generated with matplotlib;
* real B74 VTS data (when available) for tensor magnitude / warp illustrations.

Run with the project's Python environment:

    .venv\Scripts\python.exe scripts\generate_dev_report.py
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.font_manager import FontProperties, fontManager
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Polygon, Rectangle
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "docs"
ASSET_DIR = ROOT / "build" / "report_assets"
PDF_PATH = OUT_DIR / "MInDes-UI_VTS_开发总结.pdf"

CHAT_IMAGES = Path(
    r"C:\Users\admin\AppData\Roaming\Code\User\workspaceStorage\vscode-chat-images"
)
B74_FILE = Path(
    r"C:\Users\admin\Desktop\B74_2D_poly_cubic_shear\block_023.vts"
)

FONT_REGULAR_PATH = r"C:\Windows\Fonts\msyh.ttc"
FONT_BOLD_PATH = r"C:\Windows\Fonts\msyhbd.ttc"

A4_W, A4_H = 8.27, 11.69
MARGIN_L = 0.085
MARGIN_R = 0.085
TOP = 0.925
BOTTOM = 0.065
CONTENT_W = 1.0 - MARGIN_L - MARGIN_R
CONTENT_W_IN = CONTENT_W * A4_W

color_primary = "#1F3864"
color_accent = "#2E75B6"
color_text = "#222222"
color_muted = "#555555"


# ---------------------------------------------------------------------------
# Fonts
# ---------------------------------------------------------------------------
for font_path in (FONT_REGULAR_PATH, FONT_BOLD_PATH):
    if os.path.isfile(font_path):
        fontManager.addfont(font_path)

FONT = FontProperties(fname=FONT_REGULAR_PATH)
FONT_BOLD = FontProperties(fname=FONT_BOLD_PATH)

plt.rcParams["font.family"] = FONT.get_name()
plt.rcParams["axes.unicode_minus"] = False


# ---------------------------------------------------------------------------
# Generated figures
# ---------------------------------------------------------------------------
def _load_b74():
    import vtk
    from vtkmodules.util.numpy_support import vtk_to_numpy

    if not B74_FILE.is_file():
        return None
    reader = vtk.vtkXMLStructuredGridReader()
    reader.SetFileName(str(B74_FILE))
    reader.Update()
    grid = reader.GetOutput()
    dims = [0, 0, 0]
    grid.GetDimensions(dims)
    nx, ny, nz = int(dims[0]), int(dims[1]), int(dims[2])
    point_data = grid.GetPointData()
    data = {
        "nx": nx,
        "ny": ny,
        "nz": nz,
        "points": vtk_to_numpy(grid.GetPoints().GetData()).reshape(ny, nx, 3),
        "finite_sigma": vtk_to_numpy(
            point_data.GetArray("finite_sigma")
        ).reshape(ny, nx, 9),
        "finite_F": vtk_to_numpy(point_data.GetArray("finite_F")).reshape(ny, nx, 9),
        "finite_J": vtk_to_numpy(point_data.GetArray("finite_J")).reshape(ny, nx),
        "displacement": vtk_to_numpy(
            point_data.GetArray("finite_displacement")
        ).reshape(ny, nx, 3),
    }
    return data


def _save(fig, name: str) -> str:
    ASSET_DIR.mkdir(parents=True, exist_ok=True)
    path = ASSET_DIR / name
    fig.savefig(path, dpi=190, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return str(path)


def _box(ax, x, y, w, h, text, face="#EAF2FB", edge="#2E75B6", size=9.5, weight=False):
    patch = FancyBboxPatch(
        (x, y),
        w,
        h,
        boxstyle="round,pad=0.012,rounding_size=0.02",
        facecolor=face,
        edgecolor=edge,
        linewidth=1.1,
        zorder=2,
    )
    ax.add_patch(patch)
    ax.text(
        x + w / 2,
        y + h / 2,
        text,
        ha="center",
        va="center",
        fontproperties=FONT_BOLD if weight else FONT,
        fontsize=size,
        color="#1F1F1F",
        zorder=3,
        linespacing=1.3,
    )


def _arrow(ax, x1, y1, x2, y2, color="#555555", style="-|>", lw=1.2, ls="-"):
    ax.add_patch(
        FancyArrowPatch(
            (x1, y1),
            (x2, y2),
            arrowstyle=style,
            mutation_scale=11,
            linewidth=lw,
            color=color,
            linestyle=ls,
            shrinkA=1,
            shrinkB=1,
            zorder=1,
        )
    )


def make_architecture_figure() -> str:
    fig = plt.figure(figsize=(9.6, 5.4))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")

    _box(
        ax,
        20,
        84,
        60,
        11,
        "VTS 数据查看器  VTSViewerWidget\n(QWidget + 5 个 Mixin)",
        face="#D9E2F3",
        edge="#1F3864",
        size=10.5,
        weight=True,
    )

    _box(
        ax,
        2,
        54,
        30,
        16,
        "ControlPanelMixin\nui_control_panel.py\n· 控件构建 / 禁用与启用\n· Warp 下拉框 / 滚动条保持",
    )
    _box(
        ax,
        35,
        54,
        30,
        16,
        "VTSDataLoaderMixin\ndata_loader.py\n· 文件夹扫描 / 候选弹窗\n· PVD / PVTS / 系列加载",
    )
    _box(
        ax,
        68,
        54,
        30,
        16,
        "VisualizationMixin\nvisualization.py\n· 表面 / 裁剪 / 等值面 / Glyph\n· [T] magnitude / Warp 变形",
    )

    for x in (17, 50, 83):
        _arrow(ax, x, 84, x, 70.5, color="#2E75B6")

    _box(
        ax,
        2,
        20,
        20,
        20,
        "mesh_io.py\n字符串加载 / 解析\n· VTS / XDMF / PVD\n· PVTS 合并\n· read_frame",
        face="#EDF7ED",
        edge="#548235",
        size=9,
    )
    _box(
        ax,
        26,
        20,
        19,
        20,
        "file_browser\n_widget.py\n· 项目树文件类型\n· 右键加载数据",
        face="#EDF7ED",
        edge="#548235",
        size=9,
    )
    _box(
        ax,
        49,
        20,
        19,
        20,
        "i18n\n9 种语言目录\n· vts.* 与 filter.*\n· 语言回退",
        face="#EDF7ED",
        edge="#548235",
        size=9,
    )
    _box(
        ax,
        72,
        20,
        26,
        20,
        "tests/\ntest_vts_viewer_regressions.py\n· 张量 / Warp / 滚动\n· PVD / 并行合并\n（共新增 21 个用例）",
        face="#FDF2E9",
        edge="#C55A11",
        size=8.7,
    )

    _arrow(ax, 50, 54, 16, 40.5, color="#548235")
    _arrow(ax, 50, 54, 35, 40.5, color="#548235")
    _arrow(ax, 50, 54, 58, 40.5, color="#548235")
    _arrow(ax, 17, 20, 50, 11, color="#7F7F7F", ls="--")
    _arrow(ax, 85, 20, 50, 11, color="#7F7F7F", ls="--")

    _box(
        ax,
        13,
        2,
        74,
        9,
        "docs/parallel-vts-output-format.md  ·  并行 VTS 输出端格式约定（布局 A / 布局 B）",
        face="#FAFAFA",
        edge="#7F7F7F",
        size=9.2,
    )
    return _save(fig, "fig_architecture.png")


def make_field_type_figure() -> str:
    fig = plt.figure(figsize=(9.6, 3.1))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")

    blocks = [
        (
            2,
            "[S] 标量字段",
            "分量数 = 1\n例如 grain_id、finite_J\n\n直接按数组值着色\n自动范围 / 颜色条",
            "#EAF2FB",
            "#2E75B6",
        ),
        (
            35,
            "[V] 向量字段",
            "分量数 = 3\n例如 finite_displacement\n\n· 默认渲染 X_magnitude\n· 可选“矢量箭头”Glyph\n· 可作为 Warp by Vector 候选",
            "#EDF7ED",
            "#548235",
        ),
        (
            68,
            "[T] 张量字段",
            "分量数 = 9 (3×3 行优先)\n例如 finite_sigma、crystal_Q\n\n· 渲染 Frobenius magnitude\n  |T| = sqrt(Σ a_k²)\n· 不单独处理每个分量",
            "#FDF2E9",
            "#C55A11",
        ),
    ]
    for x, title, body, face, edge in blocks:
        _box(ax, x, 12, 30, 78, "", face=face, edge=edge)
        ax.text(
            x + 15,
            81,
            title,
            ha="center",
            va="center",
            fontproperties=FONT_BOLD,
            fontsize=11.5,
            color="#1F3864" if edge == "#2E75B6" else "#333333",
        )
        ax.text(
            x + 15,
            53,
            body,
            ha="center",
            va="center",
            fontproperties=FONT,
            fontsize=9.2,
            color="#222222",
            linespacing=1.55,
        )
    return _save(fig, "fig_field_types.png")


def make_tensor_figure(data) -> str | None:
    if data is None:
        return None
    import numpy as np

    sigma_mag = np.sqrt((data["finite_sigma"] ** 2).sum(axis=2))
    f_mag = np.sqrt((data["finite_F"] ** 2).sum(axis=2))
    fig, axes = plt.subplots(1, 2, figsize=(9.6, 4.1))
    panels = [
        (sigma_mag, "[T] finite_sigma 的 magnitude（Frobenius 范数）"),
        (f_mag, "[T] finite_F 的 magnitude（Frobenius 范数）"),
    ]
    for ax, (values, title) in zip(axes, panels):
        im = ax.imshow(
            values,
            origin="lower",
            extent=(0, data["nx"] - 1, 0, data["ny"] - 1),
            aspect="equal",
            cmap="viridis",
        )
        ax.set_title(title, fontproperties=FONT, fontsize=10)
        ax.set_xlabel("x 网格索引", fontproperties=FONT, fontsize=8.5)
        ax.set_ylabel("y 网格索引", fontproperties=FONT, fontsize=8.5)
        cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.03)
        cbar.ax.tick_params(labelsize=8)
        cbar.set_label("magnitude", fontproperties=FONT, fontsize=8.5)
    fig.suptitle(
        "B74_2D_poly_cubic_shear / block_023.vts：张量字段以单个标量 magnitude 渲染",
        fontproperties=FONT,
        fontsize=9.5,
        color="#555555",
        y=1.02,
    )
    fig.tight_layout()
    return _save(fig, "fig_tensor_magnitude.png")


def make_warp_figure(data) -> str | None:
    if data is None:
        return None
    import numpy as np

    points = data["points"]
    disp = data["displacement"]
    x = points[:, :, 0]
    y = points[:, :, 1]
    xw = x + disp[:, :, 0]
    yw = y + disp[:, :, 1]
    mag = np.sqrt((disp**2).sum(axis=2))

    fig, axes = plt.subplots(1, 2, figsize=(9.8, 4.4))
    im = axes[0].pcolormesh(
        x, y, mag, shading="nearest", cmap="plasma"
    )
    axes[0].set_title("原始网格（Warp 前）", fontproperties=FONT, fontsize=10.5)
    axes[1].pcolormesh(xw, yw, mag, shading="nearest", cmap="plasma")
    axes[1].set_title(
        "Warp by Vector：finite_displacement", fontproperties=FONT, fontsize=10.5
    )
    for ax in axes:
        ax.set_aspect("equal")
        ax.set_xlabel("x", fontsize=8.5)
        ax.tick_params(labelsize=8)
    axes[0].set_ylabel("y", fontsize=8.5)
    cbar = fig.colorbar(im, ax=axes, fraction=0.03, pad=0.03)
    cbar.set_label("|finite_displacement|", fontproperties=FONT, fontsize=8.8)
    fig.suptitle(
        "B74 block_023.vts：Warp by Vector 将网格点沿 [V] finite_displacement 变形",
        fontproperties=FONT,
        fontsize=9.8,
        color="#555555",
    )
    return _save(fig, "fig_warp.png")


def make_pvd_flow_figure() -> str:
    fig = plt.figure(figsize=(9.6, 5.4))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")

    _box(
        ax,
        34,
        88,
        32,
        9,
        "选择结果文件夹\n（按钮 / 项目树右键“加载 VTS 数据”）",
        face="#D9E2F3",
        edge="#1F3864",
        size=9.5,
        weight=True,
    )
    _arrow(ax, 50, 88, 50, 80.5, color="#2E75B6")
    _box(
        ax,
        16,
        68,
        68,
        12,
        "扫描文件夹：\n.pvd 文件  ·  .pvts 文件  ·  .vts/.xdmf 系列前缀（排除属于多 part pvd/pvts 的 piece）",
        size=9,
    )
    _arrow(ax, 38, 68, 22, 58.5)
    _arrow(ax, 50, 68, 50, 58.5)
    _arrow(ax, 62, 68, 78, 58.5)

    _box(ax, 2, 42, 26, 16, "候选数量 = 0\n\n沿用原有提示：\n“没有文件” / “没有有效序列”", face="#FDECEA", edge="#C00000", size=8.8)
    _box(ax, 36, 42, 28, 16, "候选数量 = 1\n\n不弹窗，直接加载\n（.pvd / .pvts 系列 / .vts 系列）", face="#EDF7ED", edge="#548235", size=8.8)
    _box(ax, 72, 42, 26, 16, "候选数量 ≥ 2\n\n弹出“选择要打开的数据”\n下拉列表提供选择", face="#FDF2E9", edge="#C55A11", size=8.8)

    _arrow(ax, 85, 42, 85, 31.5, color="#C55A11")
    _box(
        ax,
        8,
        3,
        84,
        27,
        "对话框候选项示例（B74_2D_poly_cubic_shear 文件夹）：\n\n"
        "  [PVD] series.pvd        →  read_pvd_frames() / _load_pvd_file()：按 pvd 时间索引加载\n"
        "  [PVTS] case_ (24)       →  _load_pvts_series()：逐帧读取 .pvts 并合并 piece\n"
        "  [VTS] block_ (24)       →  load_vts_from_folder()：按文件名编号系列加载\n\n"
        "取消 → 不加载，保持当前视图",
        face="#FAFAFA",
        edge="#999999",
        size=9,
    )
    return _save(fig, "fig_pvd_flow.png")


def make_layouts_figure() -> str:
    fig = plt.figure(figsize=(9.8, 5.4))
    gs = fig.add_gridspec(1, 2, wspace=0.12, left=0.02, right=0.98, top=0.88, bottom=0.06)
    ax1 = fig.add_subplot(gs[0, 0])
    ax2 = fig.add_subplot(gs[0, 1])
    for ax in (ax1, ax2):
        ax.set_xlim(0, 100)
        ax.set_ylim(0, 100)
        ax.axis("off")

    # Layout A
    ax1.set_title("布局 A：.pvd → .pvts → .vts piece（推荐）", fontproperties=FONT_BOLD, fontsize=10.5, color=color_primary)
    _box(ax1, 3, 82, 94, 11, "series.pvd\n<DataSet timestep=\"0\" part=\"0\" file=\"case_000.pvts\"/>", face="#EAE4F2", edge="#7030A0", size=8.2)
    _arrow(ax1, 50, 82, 50, 73.5, color="#7030A0")
    _box(ax1, 12, 58, 76, 14, "case_000.pvts\nWholeExtent=\"0 63 0 63 0 0\"  GhostLevel=\"0\"\n<Piece Extent=\"0 32 0 63 0 0\" Source=\"case_000_rank0.vts\"/>\n<Piece Extent=\"32 63 0 63 0 0\" Source=\"case_000_rank1.vts\"/>", face="#EAF2FB", edge="#2E75B6", size=7.6)
    _arrow(ax1, 35, 58, 27, 47.5, color="#2E75B6")
    _arrow(ax1, 65, 58, 73, 47.5, color="#2E75B6")
    _box(ax1, 3, 25, 42, 21, "case_000_rank0.vts\nExtent 0 32 0 63 0 0\ni: 0..32（含共享层 i=32）", face="#EDF7ED", edge="#548235", size=8.2)
    _box(ax1, 55, 25, 42, 21, "case_000_rank1.vts\nExtent 32 63 0 63 0 0\ni: 32..63（含共享层 i=32）", face="#EDF7ED", edge="#548235", size=8.2)
    _arrow(ax1, 50, 58, 50, 16.5, color="#555555", ls="--")
    _box(ax1, 2, 1, 96, 15, "MInDes-UI 读取 .pvts → 加载各 piece\nmerge_aligned_structured_pieces() 合并\n→ 全局 vtkStructuredGrid（0 63 0 63 0 0）", face="#FDF2E9", edge="#C55A11", size=8.0)

    # Layout B
    ax2.set_title("布局 B：.pvd 按 timestep + part 直接列 piece", fontproperties=FONT_BOLD, fontsize=10.5, color=color_primary)
    _box(ax2, 3, 82, 94, 11, "series.pvd\n<DataSet timestep=\"0\" part=\"0\" file=\"case_000_rank0.vts\"/>\n<DataSet timestep=\"0\" part=\"1\" file=\"case_000_rank1.vts\"/>", face="#EAE4F2", edge="#7030A0", size=7.8)
    _arrow(ax2, 35, 82, 25, 61.5, color="#7030A0")
    _arrow(ax2, 65, 82, 75, 61.5, color="#7030A0")
    _box(ax2, 3, 36, 42, 24, "case_000_rank0.vts\nExtent 0 32 0 63 0 0\n（piece .vts 自带全局 extent）\npart = 0", face="#EDF7ED", edge="#548235", size=8.2)
    _box(ax2, 55, 36, 42, 24, "case_000_rank1.vts\nExtent 32 63 0 63 0 0\n（piece .vts 自带全局 extent）\npart = 1", face="#EDF7ED", edge="#548235", size=8.2)
    _arrow(ax2, 24, 36, 42, 21.5, color="#548235")
    _arrow(ax2, 76, 36, 58, 21.5, color="#548235")
    _box(ax2, 2, 1, 96, 17, "MInDes-UI：read_pvd_frames() 按 timestep 分组\n同一 timestep 下多个 part → DatasetFrame.parts\nload_frame() → _load_parallel_parts() → 合并", face="#FDF2E9", edge="#C55A11", size=8.0)

    return _save(fig, "fig_layouts.png")


def make_extent_figure() -> str:
    fig = plt.figure(figsize=(9.8, 4.0))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")

    ax.text(2, 97, "Extent 拼接规则示意：按 cell 空间无空洞、无重叠，相邻块共享 1 层边界点", fontproperties=FONT_BOLD, fontsize=11, color=color_primary, va="top")

    x0, x1 = 8, 92
    def idx_x(i):
        return x0 + (x1 - x0) * i / 64.0

    # rank 0 bar above the axis
    ax.add_patch(Rectangle((idx_x(0), 72), idx_x(32) - idx_x(0), 9, facecolor="#D9E2F3", edgecolor="#2E75B6", lw=1.1))
    ax.text((idx_x(0) + idx_x(32)) / 2, 76.5, "rank 0：Extent 0 32（cells 0..31）", ha="center", va="center", fontproperties=FONT, fontsize=9)

    # shared boundary layer annotation above bars
    ax.text(idx_x(32), 88, "共享边界点层 i=32（两块中坐标/场值必须一致）", ha="center", va="bottom", fontproperties=FONT_BOLD, fontsize=9, color="#C00000")

    # axis line with tick labels placed in the clear band below the axis
    y_axis = 60
    ax.annotate("", xy=(x1 + 2, y_axis), xytext=(x0, y_axis), arrowprops=dict(arrowstyle="-|>", color="#333333", lw=1.4))
    for i in range(0, 65, 8):
        x = idx_x(i)
        ax.plot([x, x], [y_axis - 1.5, y_axis + 1.5], color="#333333", lw=0.8)
        ax.text(x, y_axis - 7, str(i), ha="center", va="center", fontproperties=FONT, fontsize=8.4, color="#333333")
    ax.text(x1 + 3, y_axis, "i", ha="left", va="center", fontproperties=FONT_BOLD, fontsize=10)

    # rank 1 bar below the axis labels
    ax.add_patch(Rectangle((idx_x(32), 34), idx_x(63) - idx_x(32), 9, facecolor="#E2EFDA", edgecolor="#548235", lw=1.1))
    ax.text((idx_x(32) + idx_x(63)) / 2, 38.5, "rank 1：Extent 32 63（cells 32..62）", ha="center", va="center", fontproperties=FONT, fontsize=9)

    # shared boundary dashed line
    ax.plot([idx_x(32), idx_x(32)], [30, 90], color="#C00000", lw=1.5, ls="--")

    ax.text(4, 26, "• 全局：WholeExtent=\"0 63 0 63 0 0\"；合并后 64×64 = 4096 点、63×63 = 3969 cell", fontproperties=FONT, fontsize=9.2, color="#222222", va="top")
    ax.text(4, 16, "• 错误写法：rank0 \"0 31\" + rank1 \"32 63\" 会缺少 i=31→32 之间的 cell，合并校验会拒绝（返回 None）", fontproperties=FONT, fontsize=9.2, color="#C00000", va="top")
    ax.text(4, 6, "• 其它约束：点坐标为全局坐标、无 ghost/非零 vtkGhostType、各块 PointData 数组名/分量/类型一致", fontproperties=FONT, fontsize=9.2, color="#222222", va="top")

    return _save(fig, "fig_extent.png")


def make_scroll_figure() -> str:
    fig = plt.figure(figsize=(9.6, 4.8))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")

    ax.text(25, 95, "修复前：滚动条跳到底部", ha="center", fontproperties=FONT_BOLD, fontsize=11, color="#C00000")
    ax.text(75, 95, "修复后：保持原滚动位置", ha="center", fontproperties=FONT_BOLD, fontsize=11, color="#548235")

    steps_left = [
        (76, "点击“播放”/勾选“自动更新”"),
        (59, "触发 _disable_all_interactive_controls(True)"),
        (42, "当前焦点控件（按钮/复选框）被 setDisabled(True)"),
        (25, "Qt 转移焦点到 QScrollArea / 其他可聚焦控件"),
        (8, "QScrollArea 自动滚动让焦点可见：vbar 50 → 854"),
    ]
    for i, (y, text) in enumerate(steps_left):
        _box(ax, 2, y, 46, 12, text, face="#FDECEA", edge="#C00000", size=8.8)
        if i < len(steps_left) - 1:
            _arrow(ax, 25, y, 25, steps_left[i + 1][0] + 12, color="#C00000")

    steps_right = [
        (76, "进入 _disable_all_interactive_controls\n先记录 scroll_bar.value()"),
        (53, "批量禁用 / 启用控件（Qt 焦点可能变化）"),
        (30, "循环结束后 scroll_bar.setValue(saved)"),
        (10, "滚动位置保持不变\n（_save/_restore_scroll_position 也改为操作真实 scroll 区域）"),
    ]
    for i, (y, text) in enumerate(steps_right):
        _box(ax, 52, y, 46, 15, text, face="#EDF7ED", edge="#548235", size=8.8)
        if i < len(steps_right) - 1:
            _arrow(ax, 75, y, 75, steps_right[i + 1][0] + 15, color="#548235")

    ax.plot([50, 50], [2, 92], color="#BFBFBF", lw=0.8, ls=":")
    return _save(fig, "fig_scroll_fix.png")


def make_field_magnitude_table_figure() -> str | None:
    return None


# ---------------------------------------------------------------------------
# PDF report builder
# ---------------------------------------------------------------------------
class Report:
    def __init__(self, pdf_path: Path):
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        self.pdf = PdfPages(str(pdf_path))
        self.page_no = 0
        self.fig = None
        self.ax = None
        self.y = TOP
        self.new_page(first=True)

    # -- page management ---------------------------------------------------
    def new_page(self, first: bool = False):
        if self.fig is not None:
            self._finish_page()
        self.page_no += 1
        self.fig = plt.figure(figsize=(A4_W, A4_H))
        self.ax = self.fig.add_axes([0, 0, 1, 1])
        self.ax.set_xlim(0, 1)
        self.ax.set_ylim(0, 1)
        self.ax.axis("off")
        self.ax.add_patch(
            Rectangle((0, 0), 1, 1, transform=self.ax.transAxes, facecolor="white", edgecolor="none", zorder=-10)
        )
        self.y = TOP
        if not first:
            self.fig.text(
                MARGIN_L,
                0.962,
                "MInDes-UI  ·  VTS 数据查看器开发总结  ·  2026-12-18",
                ha="left",
                va="center",
                fontproperties=FONT,
                fontsize=7.8,
                color=color_muted,
            )
            self.ax.plot([MARGIN_L, 1 - MARGIN_R], [0.953, 0.953], color="#C9D3E0", lw=0.8)
        self.fig.text(
            0.5,
            0.032,
            f"第 {self.page_no} 页",
            ha="center",
            va="center",
            fontproperties=FONT,
            fontsize=8,
            color="#777777",
        )

    def _finish_page(self):
        self.pdf.savefig(self.fig)
        plt.close(self.fig)

    def close(self):
        if self.fig is not None:
            self._finish_page()
            self.fig = None
        self.pdf.close()

    # -- text helpers ------------------------------------------------------
    @staticmethod
    def _unit_width(ch: str) -> float:
        return 1.0 if ord(ch) > 127 else 0.55

    def _wrap(self, text: str, size: float, width_norm: float | None = None) -> list[str]:
        if width_norm is None:
            width_norm = CONTENT_W
        max_units = max(8.0, width_norm * A4_W * 72.0 / size * 0.95)
        lines: list[str] = []
        for paragraph in text.split("\n"):
            if not paragraph:
                lines.append("")
                continue
            current = ""
            units = 0.0
            for ch in paragraph:
                w = self._unit_width(ch)
                if units + w > max_units and current:
                    lines.append(current)
                    current = ch
                    units = w
                else:
                    current += ch
                    units += w
            if current:
                lines.append(current)
        return lines

    def _line_h(self, size: float) -> float:
        return size * 1.55 / 72.0 / A4_H

    def ensure(self, height_norm: float):
        if self.y - height_norm < BOTTOM:
            self.new_page()

    def h1(self, text: str):
        self.ensure(0.24)
        self.fig.text(MARGIN_L, self.y, text, ha="left", va="top", fontproperties=FONT_BOLD, fontsize=16.5, color=color_primary)
        self.y -= 0.052
        self.ax.plot([MARGIN_L, 1 - MARGIN_R], [self.y + 0.008, self.y + 0.008], color=color_accent, lw=1.5)
        self.y -= 0.028

    def h2(self, text: str):
        self.ensure(0.12)
        self.fig.text(MARGIN_L, self.y, text, ha="left", va="top", fontproperties=FONT_BOLD, fontsize=12.8, color=color_accent)
        self.y -= 0.039

    def h3(self, text: str):
        self.ensure(0.045)
        self.fig.text(MARGIN_L, self.y, text, ha="left", va="top", fontproperties=FONT_BOLD, fontsize=10.6, color="#333333")
        self.y -= 0.030

    def para(self, text: str, size: float = 10.0, color: str = color_text, indent: float = 0.0, gap_after: float = 0.010, bold: bool = False):
        width_norm = CONTENT_W - indent
        lines = self._wrap(text, size, width_norm)
        lh = self._line_h(size)
        fp = FONT_BOLD if bold else FONT
        for line in lines:
            self.ensure(lh)
            self.fig.text(MARGIN_L + indent, self.y, line, ha="left", va="top", fontproperties=fp, fontsize=size, color=color)
            self.y -= lh
        self.y -= gap_after

    def bullet(self, text: str, size: float = 9.8, level: int = 0, gap_after: float = 0.005):
        prefix = "• " if level == 0 else "– "
        base_indent = indent = 0.014 + 0.022 * level
        width_norm = CONTENT_W - indent - 0.01
        lines = self._wrap(text, size, width_norm)
        lh = self._line_h(size)
        for idx, line in enumerate(lines):
            self.ensure(lh)
            if idx == 0:
                self.fig.text(
                    MARGIN_L + 0.003 + 0.022 * level,
                    self.y,
                    prefix,
                    ha="left",
                    va="top",
                    fontproperties=FONT,
                    fontsize=size,
                    color=color_accent,
                )
            self.fig.text(
                MARGIN_L + indent + 0.008,
                self.y,
                line,
                ha="left",
                va="top",
                fontproperties=FONT,
                fontsize=size,
                color=color_text,
            )
            self.y -= lh
        self.y -= gap_after

    def note(self, text: str, size: float = 9.2):
        lines = self._wrap(text, size, CONTENT_W - 0.02)
        lh = self._line_h(size)
        box_h = len(lines) * lh + 0.018
        self.ensure(box_h + 0.015)
        y_top = self.y
        self.ax.add_patch(
            Rectangle((MARGIN_L, y_top - box_h), CONTENT_W, box_h, facecolor="#F4F7FB", edgecolor="#C9D3E0", linewidth=0.8, zorder=0)
        )
        y = y_top - 0.010
        for line in lines:
            self.fig.text(MARGIN_L + 0.010, y, line, ha="left", va="top", fontproperties=FONT, fontsize=size, color="#333333", zorder=3)
            y -= lh
        self.y = y_top - box_h - 0.014

    def code(self, text: str, size: float = 8.6):
        lines = text.split("\n")
        lh = self._line_h(size)
        box_h = len(lines) * lh + 0.018
        self.ensure(box_h + 0.01)
        y_top = self.y
        self.ax.add_patch(
            Rectangle((MARGIN_L, y_top - box_h), CONTENT_W, box_h, facecolor="#F7F7F7", edgecolor="#DDDDDD", linewidth=0.7, zorder=0)
        )
        y = y_top - 0.009
        for line in lines:
            self.fig.text(MARGIN_L + 0.010, y, line, ha="left", va="top", fontproperties=FONT, fontsize=size, color="#333333", zorder=3)
            y -= lh
        self.y = y_top - box_h - 0.010

    def image(self, path: str | Path, width_frac: float = 0.75, caption: str | None = None, max_height_frac: float = 0.42):
        path = Path(path)
        if not path.is_file():
            self.para(f"[缺失图片：{path.name}]", size=8.8, color="#C00000")
            return
        with Image.open(path) as im:
            w, h = im.size
        width_norm = CONTENT_W * width_frac
        height_norm = width_norm * A4_W * (h / w) / A4_H
        if height_norm > max_height_frac:
            scale = max_height_frac / height_norm
            width_norm *= scale
            height_norm *= scale
        caption_h = 0.028 if caption else 0.008
        self.ensure(height_norm + caption_h + 0.012)
        x = MARGIN_L + (CONTENT_W - width_norm) / 2
        y_bottom = self.y - height_norm
        img_ax = self.fig.add_axes([x, y_bottom, width_norm, height_norm])
        img_ax.imshow(plt.imread(str(path)), interpolation="bilinear")
        img_ax.axis("off")
        img_ax.set_zorder(5)
        self.ax.add_patch(
            Rectangle((x, y_bottom), width_norm, height_norm, facecolor="none", edgecolor="#BBBBBB", linewidth=0.8, zorder=6)
        )
        self.y = y_bottom - 0.008
        if caption:
            self.fig.text(
                0.5,
                self.y,
                caption,
                ha="center",
                va="top",
                fontproperties=FONT,
                fontsize=8.4,
                color=color_muted,
            )
            self.y -= 0.025
        self.y -= 0.008

    def table(self, headers: list[str], rows: list[list[str]], col_fracs: list[float], font_size: float = 8.8, first_col_bold: bool = False):
        total_frac = sum(col_fracs)
        col_widths = [CONTENT_W * f / total_frac for f in col_fracs]

        def wrap_cell(text: str, width_norm: float) -> list[str]:
            max_units = max(4.0, width_norm * A4_W * 72.0 / font_size * 0.92)
            lines: list[str] = []
            cur = ""
            units = 0.0
            for ch in str(text):
                w = self._unit_width(ch)
                if units + w > max_units and cur:
                    lines.append(cur)
                    cur = ch
                    units = w
                else:
                    cur += ch
                    units += w
            if cur:
                lines.append(cur)
            return lines or [""]

        wrapped_rows = []
        for r_idx, row in enumerate([headers] + rows):
            cells = [wrap_cell(cell, width) for cell, width in zip(row, col_widths)]
            n_lines = max(len(cell) for cell in cells)
            wrapped_rows.append((cells, n_lines))

        lh = self._line_h(font_size)
        pad = 0.006
        row_heights = [(n_lines * lh + 2 * pad) for _cells, n_lines in wrapped_rows]
        table_h = sum(row_heights) + 0.004
        self.ensure(table_h + 0.012)
        y_top = self.y
        y = y_top
        for r_idx, ((cells, _n_lines), row_h) in enumerate(zip(wrapped_rows, row_heights)):
            y -= row_h
            if r_idx == 0:
                bg = "#D9E2F3"
                fp = FONT_BOLD
                color = color_primary
            else:
                bg = "#FFFFFF" if r_idx % 2 == 1 else "#F2F6FC"
                fp = FONT_BOLD if (first_col_bold and r_idx > 0) else FONT
                color = color_text
            self.ax.add_patch(
                Rectangle((MARGIN_L, y), CONTENT_W, row_h, facecolor=bg, edgecolor="#BFC9D6", linewidth=0.6, zorder=1)
            )
            x = MARGIN_L
            for c_idx, (cell_lines, width) in enumerate(zip(cells, col_widths)):
                ty = y + row_h - pad
                for line in cell_lines:
                    self.fig.text(x + 0.006, ty, line, ha="left", va="top", fontproperties=fp, fontsize=font_size, color=color, zorder=3)
                    ty -= lh
                if c_idx > 0:
                    self.ax.plot([x, x], [y, y + row_h], color="#D0D7E2", lw=0.5, zorder=2)
                x += width
        self.y = y - 0.014

    # -- cover -------------------------------------------------------------
    def cover(self):
        # top color band
        self.ax.add_patch(
            Rectangle((0, 0.74), 1, 0.26, facecolor="#1F3864", edgecolor="none", zorder=-5)
        )
        self.ax.add_patch(
            Rectangle((0, 0.735), 1, 0.012, facecolor="#2E75B6", edgecolor="none", zorder=-4)
        )
        self.fig.text(
            0.09,
            0.92,
            "MInDes-UI",
            ha="left",
            va="center",
            fontproperties=FONT_BOLD,
            fontsize=20,
            color="#D9E2F3",
        )
        self.fig.text(
            0.09,
            0.86,
            "VTS 数据查看器开发总结",
            ha="left",
            va="center",
            fontproperties=FONT_BOLD,
            fontsize=27,
            color="white",
        )
        self.fig.text(
            0.09,
            0.795,
            "基于 2026-12-18 会话的功能开发、缺陷修复与文档整理",
            ha="left",
            va="center",
            fontproperties=FONT,
            fontsize=11.5,
            color="#D9E2F3",
        )
        self.fig.text(
            0.09,
            0.70,
            "日期：2026-12-18    项目：MInDes-UI（e:\\GITHUB\\hq5088028\\MInDes-UI）",
            ha="left",
            va="center",
            fontproperties=FONT,
            fontsize=9.3,
            color=color_muted,
        )

        # summary cards
        cards = [
            ("7 项", "主要功能/修复"),
            ("21 个", "新增回归测试"),
            ("9 种", "界面语言适配"),
            ("2 种", "并行 VTS 输出布局"),
        ]
        card_w = (CONTENT_W - 0.04) / 4
        for idx, (value, label) in enumerate(cards):
            x = MARGIN_L + idx * (card_w + 0.013)
            self.ax.add_patch(
                FancyBboxPatch(
                    (x, 0.555),
                    card_w,
                    0.095,
                    boxstyle="round,pad=0.004,rounding_size=0.012",
                    facecolor="#F2F6FC",
                    edgecolor="#C9D3E0",
                    linewidth=0.9,
                    zorder=1,
                )
            )
            self.fig.text(x + card_w / 2, 0.625, value, ha="center", va="center", fontproperties=FONT_BOLD, fontsize=16, color=color_primary, zorder=3)
            self.fig.text(x + card_w / 2, 0.583, label, ha="center", va="center", fontproperties=FONT, fontsize=8.8, color=color_muted, zorder=3)

        # TOC
        self.fig.text(MARGIN_L, 0.485, "目录", ha="left", va="center", fontproperties=FONT_BOLD, fontsize=14, color=color_primary)
        toc = [
            "1. 开发总览与模块关系",
            "2. [T] 张量字段识别与 magnitude 渲染",
            "3. Warp by Vector 矢量变形",
            "4. 播放/自动更新时控制面板滚动条跳底修复",
            "5. 文件夹加载逻辑：.pvd / .pvts / .vts 系列检索与选择",
            "6. “显示边界”默认未勾选",
            "7. 并行 VTS 输出支持（布局 A / 布局 B）",
            "8. 多语言适配（i18n）",
            "9. 输出端格式文档与测试验证",
        ]
        y = 0.435
        for item in toc:
            self.fig.text(MARGIN_L + 0.008, y, item, ha="left", va="center", fontproperties=FONT, fontsize=10.2, color=color_text)
            y -= 0.032

        self.fig.text(
            MARGIN_L,
            0.105,
            "说明：本文档整理本次会话在 MInDes-UI 中的全部开发内容，按功能模块划分；",
            ha="left",
            va="center",
            fontproperties=FONT,
            fontsize=8.8,
            color=color_muted,
        )
        self.fig.text(
            MARGIN_L,
            0.083,
            "配图包括用户提供的界面截图、由真实 B74 数据生成的可视化图以及流程/结构示意图。",
            ha="left",
            va="center",
            fontproperties=FONT,
            fontsize=8.8,
            color=color_muted,
        )


# ---------------------------------------------------------------------------
# Report content
# ---------------------------------------------------------------------------
def build_report(assets: dict[str, str | None]):
    report = Report(PDF_PATH)
    report.cover()

    # ---------------------------------------------------------------- 1
    report.new_page()
    report.h1("1. 开发总览与模块关系")
    report.para(
        "本次会话围绕 MInDes-UI 的“VTS 数据查看器”展开，共完成 7 项功能/修复，覆盖字段类型识别、"
        "交互渲染、播放体验、文件夹加载逻辑、默认控件状态、并行数据支持与多语言适配，并补充了输出端格式文档和回归测试。"
    )
    report.h2("1.1 功能清单")
    report.table(
        ["#", "功能", "主要文件", "验证"],
        [
            ["1", "[T] 张量字段识别与 magnitude 渲染", "vts_viewer/data_loader.py、visualization.py", "B74 实测 + 5 个测试"],
            ["2", "Warp by Vector 下拉框与网格变形", "ui_control_panel.py、data_loader.py、visualization.py、_types.py、vts_viewer_widget.py", "B74 实测 + 5 个测试"],
            ["3", "播放/自动更新滚动条跳底修复", "ui_control_panel.py、data_loader.py", "最小 Qt 复现 + 2 个测试"],
            ["4", ".pvd / .vts 文件夹检索与选择弹窗", "mesh_io.py、data_loader.py、file_browser_widget.py、i18n/*", "B74 实测 + 7 个测试"],
            ["5", "“显示边界”默认取消勾选", "ui_control_panel.py、data_loader.py", "代码走查"],
            ["6", "并行 VTS 输出支持（布局 A / B）", "mesh_io.py（解析+合并）、data_loader.py、file_browser_widget.py、i18n/*", "合成并行数据 + 7 个测试"],
            ["7", "多语言适配 + 输出端格式文档", "i18n 9 个语言目录、docs/parallel-vts-output-format.md", "test_i18n 9 项通过"],
        ],
        col_fracs=[0.04, 0.24, 0.46, 0.26],
        font_size=8.2,
    )
    report.ensure(0.34)
    report.h2("1.2 模块关系")
    if assets.get("architecture"):
        report.image(assets["architecture"], width_frac=0.82, caption="图 1  本次开发涉及的模块与协作关系")

    # ---------------------------------------------------------------- 2
    report.h1("2. [T] 张量字段识别与 magnitude 渲染")
    report.h2("2.1 需求与效果")
    report.para(
        "改造前，VTS 查看器的“数据字段”下拉框只识别 1 分量标量与 3 分量向量，9 分量张量字段（crystal_Q、finite_F、finite_P、finite_sigma）"
        "不会出现在列表中（见下图）。本次将其识别为 [T]，并以单个标量 magnitude 参与渲染，不与分量逐个处理。"
    )
    report.image(
        CHAT_IMAGES / "image-1797577325291.png",
        width_frac=0.42,
        caption="图 2  改造前字段列表：只有 [S]/[V]，看不到张量字段",
        max_height_frac=0.38,
    )
    report.h2("2.2 实现方式")
    report.bullet("data_loader.py::populate_field_combos：分量数 1 → [S]，3 → [V]，9 → [T]；字段按“标量 → 向量 → 张量”排序，同类型按名称排序；恢复选中项时同时解析 [S]/[V]/[T] 前缀。")
    report.bullet("visualization.py::compute_magnitude_array：3 分量向量取欧氏模长；9 分量张量取 Frobenius 范数 |T| = sqrt(Σ a_k²)（行优先 3×3 的 9 个分量平方和开方）。")
    report.bullet("visualization.py::update_visualization：uses_magnitude = is_vector or is_tensor；[T] 字段生成/复用 <name>_magnitude 作为活动标量，Surface / Surface with Grid / Clip / Contour 与颜色条、自动范围对其完全复用；NaN/Inf 仍走 sanitized 渲染副本。")
    report.bullet("ui_control_panel.py::update_range_inputs：非 [S] 字段统一通过 magnitude 计算自动范围。")
    if assets.get("field_types"):
        report.image(assets["field_types"], width_frac=0.94, caption="图 3  字段类型与渲染路径：[S] 直接着色，[V]/[T] 使用 magnitude", max_height_frac=0.30)

    report.ensure(0.50)
    report.h2("2.3 实测结果（B74_2D_poly_cubic_shear）")
    report.para(
        "加载 B74 文件夹后字段列表变为：[S] finite_J / finite_energy / grain_id / grain_mean_strain / load_strain，"
        "[V] crystal_axis_1 / finite_displacement，[T] crystal_Q / finite_F / finite_P / finite_sigma。"
        "选中 [T] finite_sigma 时生成的 finite_sigma_magnitude 与手工 Frobenius 范数一致，block_023 的范围为 2.5067 ~ 9.1904。"
    )
    if assets.get("tensor"):
        report.image(assets["tensor"], width_frac=0.96, caption="图 4  由真实 B74 block_023.vts 计算并渲染的有限变形张量 magnitude 场", max_height_frac=0.42)

    # ---------------------------------------------------------------- 3
    report.h1("3. Warp by vector 矢量变形")
    report.h2("3.1 界面与交互")
    report.para(
        "在“播放控制”区域的“显示边界”复选框下方新增“矢量变形：”下拉框。下拉框仅列出当前数据中的 [V] 3 分量向量字段，首项固定为“无”；"
        "当数据集没有 [V] 字段时下拉框仅保留“无”。切换帧时尽量保持已选向量，加载新序列或重置查看器时恢复为“无”。"
    )
    report.image(
        CHAT_IMAGES / "image-1797577588494.png",
        width_frac=0.40,
        caption="图 5  Warp 下拉框加入前“显示边界”下方区域（新控件位于其下）",
        max_height_frac=0.30,
    )
    report.bullet("ui_control_panel.py：新增 warp_layout / warp_combo 与 on_warp_vector_changed()，选择变化触发 update_visualization；控件已加入禁启用列表，播放/自动更新时正确禁用。")
    report.bullet("data_loader.py：新增 _populate_warp_combo()，扫描当前帧 PointData 中的 3 分量 [V] 字段；在 populate_field_combos、reset_viewer、_reset_series_state 中维护默认值与选择保持。")
    report.bullet("visualization.py：新增 _selected_warp_vector() 与 _warp_grid_by_vector()，使用 vtkWarpVector（ScaleFactor = 1.0，按点数组名 SetInputArrayToProcess）在边界裁剪之后、标量渲染之前对网格变形；_warp_filter 保存引用；surface / wire / clip / contour / glyph / bounds 全部作用于变形后的网格。")

    report.ensure(0.38)
    report.h2("3.2 实测结果")
    report.para(
        "B74 数据中 Warp 下拉框列出：无、[V] crystal_axis_1、[V] finite_displacement。选择 finite_displacement 后，"
        "网格 bounds 由 (0, 63, 0, 63, 0, 0) 变为 (0.39, 106.91, -0.96, 64.08, 0, 0)，mapper 使用变形后的网格且 rendered magnitude 标量仍在。"
    )
    if assets.get("warp"):
        report.image(assets["warp"], width_frac=0.82, caption="图 6  B74 block_023 的 Warp by Vector 效果：沿有限位移场变形网格", max_height_frac=0.34)

    # ---------------------------------------------------------------- 4
    report.h1("4. 播放/自动更新时控制面板滚动条跳底修复")
    report.h2("4.1 现象与根因")
    report.para(
        "现象：每次点击“播放”或勾选“自动更新”后，左侧控制面板的垂直滚动条会自动跳到底部。"
    )
    report.image(
        CHAT_IMAGES / "image-1797578088463.png",
        width_frac=0.42,
        caption="图 7  播放控制区域（播放/自动更新按钮）",
        max_height_frac=0.22,
    )
    report.bullet("播放/自动更新都会调用 _disable_all_interactive_controls(True) 批量禁用面板控件；此时焦点正落在被点击的 Play 按钮或 Auto Update 复选框上。")
    report.bullet("控件被 setDisabled(True) 后，Qt 将焦点移走（到 QScrollArea 或下一个可聚焦控件），QScrollArea 为了让当前焦点控件可见而自动滚动，直接把滚动条拉到最大值。")
    report.bullet("最小 Qt 复现：滚动条值为 50，焦点在第 6 个按钮，批量禁用后滚动条立即变为 854（最大值）。")
    report.bullet("附带问题：_save_scroll_position()/_restore_scroll_position() 使用 self.control_scroll_area，但该属性此前从未赋值（实际滚动区是 self.scroll），导致自动更新时的滚动保存/恢复一直是空操作。")

    report.ensure(0.66)
    report.h2("4.2 修复内容")
    report.bullet("_disable_all_interactive_controls()：执行前记录垂直滚动条位置，批量禁用/启用与 group 控件处理后恢复 setValue(saved)。")
    report.bullet("_create_control_panel()：将 self.control_scroll_area 绑定到真实 QScrollArea（self.scroll）；新增 _control_vertical_scroll_bar() 兼容 control_scroll_area / scroll 两个属性。")
    report.bullet("_reset_series_state()/reset_viewer() 中的控件状态重置同步维护；自动更新的 save/restore 现在操作真实滚动条。")
    report.bullet("验证：在真实 Qt QScrollArea 场景下（滚动条 50、焦点在 Play 按钮）调用禁用/启用流程，前后滚动条均保持 50；新增 2 个回归测试（VTSScrollPositionTests）。")
    if assets.get("scroll_fix"):
        report.image(assets["scroll_fix"], width_frac=0.95, caption="图 8  滚动条跳动原因与修复机制对比", max_height_frac=0.42)

    # ---------------------------------------------------------------- 5
    report.h1("5. 文件夹加载逻辑：.pvd / .pvts / .vts 系列检索与选择")
    report.h2("5.1 需求与入口")
    report.para(
        "调整“加载 .vts 序列文件夹”按钮以及左侧项目窗口右键“加载 VTS 数据”的检索逻辑：同时检索 .pvd 文件与 .vts 系列，并在弹窗中提供选择，"
        "支持以想要的 .pvd 或 .vts 系列打开；都没有时沿用之前提示。后续又扩展了 .pvts 文件与 .pvts 系列候选。"
    )
    report.image(CHAT_IMAGES / "image-1797577295650.png", width_frac=0.48, caption="图 9  VTS 页面加载结果文件 / 加载序列文件夹入口", max_height_frac=0.15)
    if assets.get("pvd_flow"):
        report.image(assets["pvd_flow"], width_frac=0.94, caption="图 10  文件夹候选扫描、数量判断与选择弹窗流程", max_height_frac=0.46)

    report.ensure(0.46)
    report.h2("5.2 实现要点")
    report.bullet("mesh_io.py：新增 PVD_EXTENSION / is_pvd_file() / read_pvd_frames()；resolve_dataset_path() 接受 .pvd；read_series_frames() 将 .pvd 展开为帧列表；load_dataset() 对 .pvd 返回 None（集合不是单数据集）。")
    report.bullet("data_loader.py：_scan_pvd_files()、_scan_folder_candidates()、_choose_folder_candidate()、_load_folder_candidate()、_load_pvd_file()；_is_vts_folder_ready() 把 .pvd 算作就绪；load_result_file() 增加 .pvd 分支。")
    report.bullet("单候选直接加载（保持旧体验）；多候选弹出“选择要打开的数据”对话框，候选项格式为 [PVD] 文件名 / [VTS] 前缀 (文件数)。")
    report.bullet("无 .pvd 也无数据文件 → 沿用“没有文件”提示；有数据文件但无有效序列 → 沿用“没有有效序列”提示。")
    report.bullet("file_browser_widget.py：ALLOWED_EXTENSIONS / DATA_OPEN_EXTENSIONS 加入 .pvd，项目树可见，支持右键数据文件加载与双击打开。")
    report.bullet("i18n：9 个语言目录新增 vts.select_dataset.title/body、vts.candidate.pvd/series、vts.dialog.pvd_empty；filter.vts_files 加入 *.pvd。")
    report.para(
        "实测（B74_2D_poly_cubic_shear）：弹窗候选为 ['[PVD] series.pvd', '[VTS] block_ (24)']；"
        "选择 pvd → 加载 24 帧（t = 0..23）；选择 VTS 系列 → 按 block_ 编号加载；仅 pvd 的文件夹自动打开；空文件夹沿用旧提示。"
    )

    # ---------------------------------------------------------------- 6
    report.h1("6. “显示边界”默认取消勾选")
    report.para("将“显示边界”复选框默认状态改为未勾选：未勾选时调用 trim_boundary_layer 裁掉求解器最外层边界层，勾选时保留完整边界层。")
    report.image(CHAT_IMAGES / "image-1797579107309.png", width_frac=0.22, caption="图 11  “显示边界”默认取消勾选", max_height_frac=0.10)
    report.bullet("ui_control_panel.py：控件创建时 setChecked(False)。")
    report.bullet("data_loader.py：_reset_series_state() 重置为 False；reset_viewer() 增加 blockSignals + setChecked(False)。")

    # ---------------------------------------------------------------- 7
    report.h1("7. 并行 VTS 输出支持（布局 A / 布局 B）")
    report.h2("7.1 两种布局")
    report.para(
        "布局 A（推荐，标准 ParaView/VTK 并行格式）：.pvd 每个时间步指向一个 .pvts，.pvts 描述 WholeExtent 及各 <Piece Extent/Source> 指向各进程 .vts。\n"
        "布局 B（无 .pvts）：.pvd 在同一 timestep 下用 part 属性直接列出各进程 .vts piece，由 UI 按 timestep 分组并合并。"
    )
    if assets.get("layouts"):
        report.image(assets["layouts"], width_frac=0.97, caption="图 12  并行 VTS 布局 A（.pvts）与布局 B（.pvd 多 part）示意", max_height_frac=0.40)
    if assets.get("extent"):
        report.image(assets["extent"], width_frac=0.97, caption="图 13  规整切分的 Extent 拼接规则与常见错误", max_height_frac=0.34)

    report.ensure(0.50)
    report.h2("7.2 实现要点")
    report.bullet("mesh_io.py：新增 PVTS_EXTENSION / is_pvts_file() / read_pvts_descriptor()，解析 WholeExtent 与各 Piece 的 Extent/Source。")
    report.bullet("DatasetFrame 新增 parts 字段；read_pvd_frames() 按 timestep 分组，同一 timestep 多 part 生成 parts 元组并按 part 排序；单条记录保持单帧。")
    report.bullet("merge_aligned_structured_pieces()：校验每块 extent 点数匹配、拒绝非零 ghost 数组、按 cell 空间校验覆盖恰好一次（共享 1 层边界点合法）、校验各块 PointData 数组名/分量一致、校验共享边界坐标与场值一致性（1e-9 容差），按 (k,j,i) 顺序写入全局数组并重建 vtkStructuredGrid。")
    report.bullet("_load_pvts_dataset() / _load_parallel_parts()：加载 .pvts 或同帧多 piece 并合并；load_frame() 在 parts > 1 时调用合并；load_dataset() / resolve_dataset_path() / read_series_frames() 支持 .pvts。")
    report.bullet("data_loader.py：新增 _scan_pvts_files()、[PVTS] 前缀 (帧数) 系列候选与 _load_pvts_series()；_collect_embedded_piece_paths() 从普通 .vts 系列候选中排除属于多 part .pvd 分组或 .pvts 的 piece，避免出现大量杂乱前缀。")
    report.bullet("file_browser_widget.py：允许显示并加载 .pvts；i18n 新增 vts.candidate.pvts，filter.vts_files 加入 *.pvts。")
    report.para(
        "验证（合成并行数据）：布局 A（.pvd → .pvts → 2 个 .vts）与布局 B（.pvd 2 个 part → 2 个 .vts）均合并得到 Extent (0,4,0,2,0,0)、15 点、8 cell，"
        "数值范围与输入一致；两块中间留空的错误切分与共享边界值不一致均被拒绝（返回 None）。"
    )
    report.note(
        "输出端格式约定文档：docs/parallel-vts-output-format.md。包含总原则（全局 extent、按 cell 无空洞/无重叠、共享边界点、全局坐标、无 ghost、数组一致）、"
        "布局 A/B 的 XML 示例与要求、MInDes-UI 打开方式、失败排查清单、参考实现建议与 64×64×1 示例。"
    )

    # ---------------------------------------------------------------- 8
    report.h1("8. 多语言适配（i18n）")
    report.para(
        "所有新增界面文字均在 zh_cn、en、zh_tw、de、fr、es、ru、ko、ja 共 9 个语言目录中同步补齐，"
        "并更新了结果文件过滤器字符串；test_i18n 的键集合一致性、占位符一致性、生成目录基线检查全部通过。"
    )
    report.table(
        ["i18n 键", "用途", "占位符"],
        [
            ["vts.warp_by_vector", "Warp by Vector 下拉框标签", "—"],
            ["vts.warp_none", "Warp 下拉框“无”选项", "—"],
            ["vts.select_dataset.title", "文件夹候选选择对话框标题", "—"],
            ["vts.select_dataset.body", "对话框提示文字", "—"],
            ["vts.candidate.pvd", "PVD 候选项标签", "{name}"],
            ["vts.candidate.series", "VTS 系列候选项标签", "{name} {count}"],
            ["vts.candidate.pvts", "PVTS 系列候选项标签", "{name} {count}"],
            ["vts.dialog.pvd_empty", "PVD 无可加载数据集提示", "—"],
            ["filter.vts_files", "结果文件选择过滤器（加入 *.pvd/*.pvts）", "—"],
        ],
        col_fracs=[0.38, 0.42, 0.20],
        font_size=8.8,
    )
    report.bullet("语言代码：zh_cn（简体中文）、en、zh_tw、de、fr、es、ru、ko、ja，共 9 个语言目录。")
    report.bullet("目录通过 complete_catalog() 校验键集合与占位符；test_i18n 自动对比 9 个语言与 zh_cn 基准目录的键和格式化占位符。")
    report.bullet("filter.vts_files 同步加入 *.pvd / *.pvts，文件选择器可直接选中新的结果文件类型。")

    # ---------------------------------------------------------------- 9
    report.ensure(0.84)
    report.h1("9. 输出端格式文档与测试验证")
    report.h2("9.1 交付文档")
    report.bullet("docs/parallel-vts-output-format.md：面向求解器输出端开发者的完整格式约定（布局 A/B、extent 规则、XML 示例、失败排查、参考实现）。")
    report.ensure(0.30)
    report.h2("9.2 测试统计")
    report.table(
        ["测试类 / 范围", "新增/数量", "结果"],
        [
            ["VTSFieldTypeAndWarpTests（[T]/Warp/候选）", "5", "全部通过"],
            ["VTSScrollPositionTests（滚动条保持）", "2", "全部通过"],
            ["PvdCollectionTests（.pvd 解析与候选选择）", "7", "全部通过"],
            ["ParallelPvdTests（布局 A/B 合并与校验）", "7", "全部通过"],
            ["test_i18n（9 个语言目录一致性）", "9", "全部通过"],
            ["全量测试套件", "100", "98 通过；2 个既有过时用例失败*"],
        ],
        col_fracs=[0.58, 0.16, 0.26],
        font_size=8.4,
    )
    report.para(
        "* 两个既有失败用例 test_playback_advances_past_an_all_nan_frame 与 test_auto_update_accepts_an_all_nan_latest_frame "
        "使用旧版 SimpleNamespace 属性（vts_file_list / _update_time_controls），与本次改动无关。",
        size=8.6,
        color=color_muted,
    )
    report.ensure(0.30)
    report.h2("9.3 文件修改清单")
    report.table(
        ["文件", "本次改动"],
        [
            ["src/mindes_ui/mesh_io.py", "PVD/PVTS 解析、并行 piece 校验与合并、DatasetFrame.parts、load_frame 合并"],
            ["src/mindes_ui/vts_viewer/data_loader.py", "字段 [T] 识别、Warp 候选、滚动保持、PVD/PVTS 候选与加载、边界默认"],
            ["src/mindes_ui/vts_viewer/visualization.py", "张量 magnitude、Warp 变形渲染"],
            ["src/mindes_ui/vts_viewer/ui_control_panel.py", "Warp 下拉框、滚动条保存恢复、显示边界默认未勾选"],
            ["src/mindes_ui/vts_viewer/_types.py", "跨 Mixin 属性与回调类型声明"],
            ["src/mindes_ui/vts_viewer_widget.py", "_warp_filter 状态初始化"],
            ["src/mindes_ui/file_browser_widget.py", "项目树支持 .pvd/.pvts、右键加载数据文件"],
            ["src/mindes_ui/i18n/*（9 个语言）.py", "新增 9 个键、更新 filter.vts_files"],
            ["tests/test_vts_viewer_regressions.py", "新增 21 个回归测试"],
            ["docs/parallel-vts-output-format.md", "并行 VTS 输出端格式约定新增"],
        ],
        col_fracs=[0.47, 0.53],
        font_size=8.0,
    )

    report.close()


def main():
    print("Preparing assets...")
    ASSET_DIR.mkdir(parents=True, exist_ok=True)
    assets: dict[str, str | None] = {}
    assets["architecture"] = make_architecture_figure()
    assets["field_types"] = make_field_type_figure()
    data = None
    try:
        data = _load_b74()
    except Exception as exc:  # pragma: no cover - data may not exist
        print(f"B74 data unavailable: {exc}")
    assets["tensor"] = make_tensor_figure(data)
    assets["warp"] = make_warp_figure(data)
    assets["pvd_flow"] = make_pvd_flow_figure()
    assets["layouts"] = make_layouts_figure()
    assets["extent"] = make_extent_figure()
    assets["scroll_fix"] = make_scroll_figure()

    print("Building PDF...")
    build_report(assets)
    print(f"PDF written to: {PDF_PATH}")


if __name__ == "__main__":
    main()
