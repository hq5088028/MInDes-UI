"""Shared CSV column mapping for thermodynamic calculation tools."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import pandas as pd
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..i18n import tr


MappingMode = Literal["binary", "ternary_fit", "phase_table"]


@dataclass(frozen=True)
class ThermoCsvMapping:
    mode: MappingMode
    role_columns: dict[str, str]
    composition_columns: tuple[str, ...] = ()
    derived_component_name: str | None = None


@dataclass(frozen=True)
class MappedThermoCsv:
    frame: pd.DataFrame
    component_names: tuple[str, ...] = ()
    source_columns: tuple[str, ...] = field(default_factory=tuple)
    derived_component_name: str | None = None
    energy_column: str = "G"


def _normalized_name(value: object) -> str:
    return str(value).strip().lstrip("\ufeff").casefold()


def _first_row_is_header(path: str | Path) -> bool:
    """Return the automatic header guess without letting pandas rewrite names."""
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        first_record = next(
            (record for record in csv.reader(stream) if any(value.strip() for value in record)),
            [],
        )

    def numeric_or_empty(value: str) -> bool:
        if not value.strip():
            return True
        try:
            float(value)
        except ValueError:
            return False
        return True

    return not (
        bool(first_record) and all(numeric_or_empty(value) for value in first_record)
    )


def read_csv_table(
    path: str | Path,
    *,
    first_row_is_header: bool | None = None,
) -> pd.DataFrame:
    """Read a CSV for mapping, preserving all columns and headerless rows."""
    if first_row_is_header is None:
        first_row_is_header = _first_row_is_header(path)
    if first_row_is_header:
        frame = pd.read_csv(path, encoding="utf-8-sig")
        frame.columns = [str(value) for value in frame.columns]
    else:
        frame = pd.read_csv(path, header=None, encoding="utf-8-sig")
        frame.columns = [
            tr("thermo_csv.unnamed_column", index=index + 1)
            for index in range(frame.shape[1])
        ]
    return frame


def _require_columns(frame: pd.DataFrame, names: list[str]) -> None:
    missing = [name for name in names if name not in frame.columns]
    if missing:
        raise ValueError(tr("thermo_csv.error.missing_columns", columns=", ".join(missing)))


def apply_mapping(frame: pd.DataFrame, mapping: ThermoCsvMapping) -> MappedThermoCsv:
    """Select columns and normalize their names without filtering source rows."""
    if mapping.mode not in {"binary", "ternary_fit", "phase_table"}:
        raise ValueError(tr("thermo_csv.error.unknown_mode", mode=mapping.mode))

    required_roles = (
        ("x1", "G") if mapping.mode == "binary" else
        ("x1", "x2", "G") if mapping.mode == "ternary_fit" else
        ("G",)
    )
    missing_roles = [role for role in required_roles if not mapping.role_columns.get(role)]
    if missing_roles:
        raise ValueError(
            tr("thermo_csv.error.missing_roles", roles=", ".join(missing_roles))
        )

    role_sources = [mapping.role_columns[role] for role in required_roles]
    composition_sources = list(mapping.composition_columns)
    all_sources = role_sources + composition_sources
    _require_columns(frame, all_sources)
    if len(set(all_sources)) != len(all_sources):
        raise ValueError(tr("thermo_csv.error.distinct_columns"))

    if mapping.mode in {"binary", "ternary_fit"}:
        output = pd.DataFrame(
            {
                role: frame[mapping.role_columns[role]].copy()
                for role in required_roles
            },
            index=frame.index,
        )
        return MappedThermoCsv(output, source_columns=tuple(role_sources))

    if len(composition_sources) < 2:
        raise ValueError(tr("thermo_csv.error.two_components"))
    output = frame.loc[:, composition_sources].copy()
    component_names = list(composition_sources)
    derived_name = None
    if len(composition_sources) == 2:
        derived_name = (mapping.derived_component_name or "").strip()
        if not derived_name or derived_name in component_names:
            raise ValueError(tr("thermo_csv.error.derived_component_name"))
        first = pd.to_numeric(output[composition_sources[0]], errors="coerce")
        second = pd.to_numeric(output[composition_sources[1]], errors="coerce")
        output[derived_name] = 1.0 - first - second
        component_names.append(derived_name)
    energy_column = "G"
    while energy_column in component_names:
        energy_column = f"_{energy_column}_energy"
    output[energy_column] = frame[mapping.role_columns["G"]].copy()
    return MappedThermoCsv(
        output,
        component_names=tuple(component_names),
        source_columns=tuple(all_sources),
        derived_component_name=derived_name,
        energy_column=energy_column,
    )


class ThermoCsvMappingDialog(QDialog):
    """Preview a CSV and map source columns to a thermodynamic schema."""

    def __init__(
        self,
        frame: pd.DataFrame,
        mode: MappingMode,
        parent=None,
        source_name: str = "",
        source_path: str | Path | None = None,
        first_row_is_header: bool | None = None,
    ):
        super().__init__(parent)
        self.frame = frame
        self.mode: MappingMode = mode
        self.source_path = Path(source_path) if source_path is not None else None
        self._mapped_result: MappedThermoCsv | None = None
        self.setWindowTitle(tr("thermo_csv.mapping_title", name=source_name))
        self.resize(760, 560)

        root = QVBoxLayout(self)
        self.first_row_header_check = QCheckBox(tr("thermo_csv.first_row_header"))
        self.first_row_header_check.setChecked(
            True if first_row_is_header is None else first_row_is_header
        )
        self.first_row_header_check.setVisible(self.source_path is not None)
        root.addWidget(self.first_row_header_check)
        root.addWidget(QLabel(tr("thermo_csv.preview")))
        self.preview = QTableWidget()
        self._populate_preview()
        root.addWidget(self.preview, 1)

        self.role_combos: dict[str, QComboBox] = {}
        self.composition_list: QListWidget | None = None
        self.derived_name_edit: QLineEdit | None = None
        form = QFormLayout()
        root.addLayout(form)
        if mode == "binary":
            self._add_role_combo(form, "x1")
            self._add_role_combo(form, "G")
        elif mode == "ternary_fit":
            self._add_role_combo(form, "x1")
            self._add_role_combo(form, "x2")
            self._add_role_combo(form, "G")
        elif mode == "phase_table":
            self._add_role_combo(form, "G")
            row = QHBoxLayout()
            self.composition_list = QListWidget()
            self._populate_composition_list()
            self.composition_list.itemChanged.connect(self._update_derived_visibility)
            row.addWidget(self.composition_list)
            form.addRow(tr("thermo_csv.composition_columns"), row)
            self.derived_name_edit = QLineEdit("x3")
            self.derived_name_label = QLabel(tr("thermo_csv.derived_component"))
            form.addRow(self.derived_name_label, self.derived_name_edit)
            self.role_combos["G"].currentTextChanged.connect(self._energy_changed)
            self._energy_changed(self.role_combos["G"].currentText())
            self._update_derived_visibility()
        else:
            raise ValueError(tr("thermo_csv.error.unknown_mode", mode=mode))

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept_mapping)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.first_row_header_check.toggled.connect(self._reload_source)

    def _populate_preview(self) -> None:
        self.preview.clear()
        self.preview.setRowCount(min(20, len(self.frame)))
        self.preview.setColumnCount(len(self.frame.columns))
        self.preview.setHorizontalHeaderLabels([str(value) for value in self.frame.columns])
        for row in range(self.preview.rowCount()):
            for column in range(self.preview.columnCount()):
                item = QTableWidgetItem(str(self.frame.iat[row, column]))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.preview.setItem(row, column, item)

    def _populate_role_combo(self, role: str, combo: QComboBox) -> None:
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("")
        combo.addItems([str(value) for value in self.frame.columns])
        aliases = {
            "x1": ("x1",),
            "x2": ("x2",),
            "G": ("g", "gibbs", "gibbs_energy", "fchem"),
        }[role]
        for index, column in enumerate(self.frame.columns, 1):
            normalized = _normalized_name(column)
            if normalized in aliases or (role == "G" and normalized.startswith("fchem")):
                combo.setCurrentIndex(index)
                break
        combo.blockSignals(False)

    def _populate_composition_list(self) -> None:
        if self.composition_list is None:
            return
        self.composition_list.blockSignals(True)
        self.composition_list.clear()
        for column in self.frame.columns:
            item = QListWidgetItem(str(column))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            normalized = _normalized_name(column)
            item.setCheckState(
                Qt.CheckState.Checked
                if normalized.startswith("x") and normalized[1:].isdigit()
                else Qt.CheckState.Unchecked
            )
            self.composition_list.addItem(item)
        self.composition_list.blockSignals(False)

    def _reload_source(self, first_row_is_header: bool) -> None:
        if self.source_path is None:
            return
        try:
            self.frame = read_csv_table(
                self.source_path, first_row_is_header=first_row_is_header
            )
        except Exception as exc:
            QMessageBox.warning(self, tr("thermo_csv.invalid_mapping"), str(exc))
            return
        self._populate_preview()
        for role, combo in self.role_combos.items():
            self._populate_role_combo(role, combo)
        self._populate_composition_list()
        if "G" in self.role_combos:
            self._energy_changed(self.role_combos["G"].currentText())
        self._update_derived_visibility()

    def _add_role_combo(self, form: QFormLayout, role: str) -> None:
        combo = QComboBox()
        self._populate_role_combo(role, combo)
        self.role_combos[role] = combo
        form.addRow(tr(f"thermo_csv.role.{role.lower()}"), combo)

    def _selected_components(self) -> tuple[str, ...]:
        if self.composition_list is None:
            return ()
        return tuple(
            self.composition_list.item(index).text()
            for index in range(self.composition_list.count())
            if self.composition_list.item(index).checkState() == Qt.CheckState.Checked
        )

    def _energy_changed(self, name: str) -> None:
        if self.composition_list is None:
            return
        for index in range(self.composition_list.count()):
            item = self.composition_list.item(index)
            if item.text() == name:
                item.setCheckState(Qt.CheckState.Unchecked)

    def _update_derived_visibility(self, *_args) -> None:
        if self.derived_name_edit is not None:
            visible = len(self._selected_components()) == 2
            self.derived_name_edit.setVisible(visible)
            self.derived_name_edit.setEnabled(visible)
            self.derived_name_label.setVisible(visible)

    def mapping(self) -> ThermoCsvMapping:
        roles = {role: combo.currentText() for role, combo in self.role_combos.items()}
        derived = self.derived_name_edit.text() if self.derived_name_edit is not None else None
        return ThermoCsvMapping(
            mode=self.mode,
            role_columns=roles,
            composition_columns=self._selected_components(),
            derived_component_name=derived,
        )

    def _accept_mapping(self) -> None:
        try:
            self._mapped_result = apply_mapping(self.frame, self.mapping())
        except ValueError as exc:
            QMessageBox.warning(self, tr("thermo_csv.invalid_mapping"), str(exc))
            return
        self.accept()

    @property
    def mapped_result(self) -> MappedThermoCsv | None:
        return self._mapped_result


def select_thermo_csv_columns(
    path: str | Path,
    mode: MappingMode,
    parent=None,
) -> MappedThermoCsv | None:
    first_row_is_header = _first_row_is_header(path)
    frame = read_csv_table(path, first_row_is_header=first_row_is_header)
    dialog = ThermoCsvMappingDialog(
        frame,
        mode,
        parent,
        Path(path).name,
        source_path=path,
        first_row_is_header=first_row_is_header,
    )
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return dialog.mapped_result
