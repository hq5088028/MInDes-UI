"""Shared non-native file-open dialogs used by standalone tools."""

from __future__ import annotations

import os
from collections.abc import Callable

from PySide6.QtCore import QDir, QStandardPaths, QUrl
from PySide6.QtWidgets import QFileDialog, QWidget

DirectoryProvider = Callable[[], str]


def system_desktop_directory() -> str:
    return QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.DesktopLocation
    )


def _start_directory(directory_provider: DirectoryProvider | None) -> str:
    try:
        candidate = directory_provider() if directory_provider else ""
    except Exception:
        candidate = ""
    return candidate if candidate and os.path.isdir(candidate) else QDir.homePath()


def _append_desktop_sidebar(dialog: QFileDialog) -> None:
    desktop = system_desktop_directory()
    if not desktop or not os.path.isdir(desktop):
        return
    desktop_key = os.path.normcase(os.path.normpath(desktop))
    urls = dialog.sidebarUrls()
    existing = {
        os.path.normcase(os.path.normpath(url.toLocalFile()))
        for url in urls
        if url.isLocalFile()
    }
    if desktop_key not in existing:
        urls.append(QUrl.fromLocalFile(desktop))
        dialog.setSidebarUrls(urls)


def create_open_file_dialog(
    parent: QWidget | None,
    caption: str,
    name_filter: str,
    directory_provider: DirectoryProvider | None = None,
    *,
    multiple: bool = False,
) -> QFileDialog:
    dialog = QFileDialog(parent, caption, _start_directory(directory_provider))
    dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
    dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptOpen)
    dialog.setFileMode(
        QFileDialog.FileMode.ExistingFiles
        if multiple
        else QFileDialog.FileMode.ExistingFile
    )
    dialog.setNameFilter(name_filter)
    _append_desktop_sidebar(dialog)
    return dialog


def get_open_file_name(
    parent: QWidget | None,
    caption: str,
    name_filter: str,
    directory_provider: DirectoryProvider | None = None,
) -> tuple[str, str]:
    dialog = create_open_file_dialog(
        parent, caption, name_filter, directory_provider, multiple=False
    )
    if dialog.exec() != QFileDialog.DialogCode.Accepted:
        return "", ""
    files = dialog.selectedFiles()
    return (files[0] if files else ""), dialog.selectedNameFilter()


def get_open_file_names(
    parent: QWidget | None,
    caption: str,
    name_filter: str,
    directory_provider: DirectoryProvider | None = None,
) -> tuple[list[str], str]:
    dialog = create_open_file_dialog(
        parent, caption, name_filter, directory_provider, multiple=True
    )
    if dialog.exec() != QFileDialog.DialogCode.Accepted:
        return [], ""
    return dialog.selectedFiles(), dialog.selectedNameFilter()
