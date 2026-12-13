"""Check that a PyInstaller onedir bundle is self-contained.

Usage:
    python scripts/verify_portable_bundle.py dist/MInDes-UI

The check fails when
  * the launcher exe or the ``_internal`` folder is missing,
  * any ``.dll`` / ``.pyd`` file lives outside ``_internal`` (that would mean
    the app may fall back to DLLs installed on the build machine),
  * a required runtime library is missing from ``_internal``.
"""

from __future__ import annotations

import sys
from pathlib import Path

REQUIRED_IN_INTERNAL = [
    "python312.dll",
    "base_library.zip",
    "PySide6/Qt6Core.dll",
    "PySide6/Qt6Widgets.dll",
    "PySide6/Qt6OpenGLWidgets.dll",
    "PySide6/plugins/platforms/qwindows.dll",
    "shiboken6/Shiboken.pyd",
    "matplotlib/mpl-data/matplotlibrc",
    "vtkmodules/vtkCommonCore.cp312-win_amd64.pyd",
    "vtkmodules/vtkRenderingCore.cp312-win_amd64.pyd",
    "vtkmodules/vtkRenderingOpenGL2.cp312-win_amd64.pyd",
    "vtkmodules/vtkInteractionWidgets.cp312-win_amd64.pyd",
]

# Directories that must come from the bundle, never from the host.
REQUIRED_DIRS = ["vtk.libs", "vtkmodules"]

# Pure-Python packages live inside the PYZ archive; check the venv-side names
# only for documentation purposes would be misleading, so they are listed here
# as a reminder that ``vtkmodules.qt`` / ``vtkmodules.util`` are frozen, not
# shipped as folders.
PYZ_ONLY_MODULES = ["vtkmodules.qt.QVTKRenderWindowInteractor", "vtkmodules.util.numpy_support"]


def fail(message: str) -> int:
    print(f"FAIL: {message}")
    return 1


def main(argv: list[str]) -> int:
    bundle = Path(argv[1] if len(argv) > 1 else "dist/MInDes-UI").resolve()
    if not bundle.is_dir():
        return fail(f"bundle folder not found: {bundle}")

    exe = bundle / f"{bundle.name}.exe"
    if not exe.is_file():
        candidates = sorted(bundle.glob("*.exe"))
        if not candidates:
            return fail("no launcher .exe found")
        exe = candidates[0]

    internal = bundle / "_internal"
    if not internal.is_dir():
        return fail("missing _internal folder; the bundle would rely on system libraries")

    problems: list[str] = []

    # 1. Nothing loadable may live next to the exe.
    stray = [
        p.relative_to(bundle).as_posix()
        for p in bundle.iterdir()
        if p.is_file() and p.suffix.lower() in {".dll", ".pyd"}
    ]
    problems.extend(f"library outside _internal: {name}" for name in stray)

    # 2. Required runtime pieces must be bundled.
    for rel in REQUIRED_IN_INTERNAL:
        if not (internal / rel).exists():
            problems.append(f"missing required runtime file: _internal/{rel}")

    for rel in REQUIRED_DIRS:
        if not (internal / rel).is_dir():
            problems.append(f"missing required runtime folder: _internal/{rel}")

    # 3. The Python standard library must come from base_library.zip / _internal.
    for pattern in ("*.pyd", "python3*.dll"):
        if not list(internal.glob(pattern)):
            problems.append(f"no {pattern} inside _internal")

    if problems:
        for item in problems:
            print(f"FAIL: {item}")
        return 1

    total = sum(p.stat().st_size for p in bundle.rglob("*") if p.is_file())
    print(f"OK: {bundle}")
    print(f"    launcher : {exe.name}")
    print(f"    internal : {sum(1 for _ in internal.iterdir())} top-level entries")
    print(f"    size     : {total / (1024 * 1024):.1f} MiB")
    print("    The folder can be copied to another computer as-is.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
