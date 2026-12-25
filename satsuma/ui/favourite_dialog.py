"""Make or change a favourite: a name, and up to five steps that run one after another."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSpinBox, QVBoxLayout, QWidget)

from .. import favourites
from .controls import stylesheet
from .glass import glass_window
from .prompts import SPEEDS

STARTERS = {"image": ("img-resize", "img-jpg", "img-clean"), "video": ("vid-compress", "vid-mp4"),
            "audio": ("aud-level", "aud-mp3"), "pdf": ("pdf-numbers", "pdf-compress")}


class _Step(QWidget):
    """One row: which action, and its value if it needs one."""

    def __init__(self, category: str, action: str, params: dict, dialog: "FavouriteDialog"):
        super().__init__()
        self.value: QWidget | None = None
        self._dialog = dialog
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.number = QLabel()
        self.number.setFixedWidth(18)
        self.choice = QComboBox()
        for action_id, known in favourites.step_actions(category).items():
            name = f"Convert to {known.label}" if known.group == "convert" else known.label
            self.choice.addItem(name, action_id)
        self.choice.setCurrentIndex(max(0, self.choice.findData(action)))
        self.remove = QPushButton("Remove")
        self.remove.clicked.connect(lambda: dialog.remove_step(self))
        self.row.addWidget(self.number)
        self.row.addWidget(self.choice, 1)
        self.row.addWidget(self.remove)
        self._show_value(params)
        self.choice.currentIndexChanged.connect(lambda _i: (self._show_value({}), dialog.refresh()))

    def _show_value(self, params: dict) -> None:
        if self.value is not None:
            self.row.removeWidget(self.value)
            self.value.deleteLater()
            self.value = None
        spec = favourites.VALUES.get(self.choice.currentData())
        if spec is None:
            return
        key, low, high, suggested = spec
        now = params.get(key, suggested)
        if key == "factor":
            self.value = QComboBox()
            for factor, label in SPEEDS:
                self.value.addItem(label, factor)
            self.value.setCurrentIndex(max(0, self.value.findData(now)))
            self.value.currentIndexChanged.connect(lambda _i: self._dialog.refresh())
        else:
            percent = key == "ratio"
            self.value = QSpinBox()
            self.value.setRange(round(low * 100) if percent else low, round(high * 100) if percent else high)
            self.value.setPrefix("to " if percent else "longest side ")
            self.value.setSuffix(" %" if percent else " px")
            self.value.setValue(round(now * 100) if percent else now)
            self.value.valueChanged.connect(lambda _v: self._dialog.refresh())
        self.row.insertWidget(2, self.value)

    def step(self) -> dict:
        action = self.choice.currentData()
        params = {}
        if action in favourites.VALUES:
            key = favourites.VALUES[action][0]
            params[key] = (self.value.currentData() if key == "factor"
                           else self.value.value() / 100 if key == "ratio" else self.value.value())
        return {"action": action, "params": params}


class FavouriteDialog(QDialog):
    def __init__(self, parent=None, entry: dict | None = None, category: str = "image"):
        super().__init__(parent)
        self.entry = entry
        self.result_entry: dict | None = None
        self.setWindowTitle("Edit favourite" if entry else "New favourite")
        self.setWindowFlags(Qt.Dialog | Qt.WindowCloseButtonHint)
        self.setMinimumWidth(500)
        glass_window(self)
        self.setStyleSheet(stylesheet())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)
        heading = QLabel("Several steps, one wedge")
        heading.setObjectName("promptTitle")
        layout.addWidget(heading)

        top = QHBoxLayout()
        self.name = QLineEdit(entry["name"] if entry else "")
        self.name.setMaxLength(favourites.NAME_LENGTH)
        self.name.setPlaceholderText("Name, e.g. WhatsApp")
        self.name.textChanged.connect(lambda _t: self.refresh())
        self.kind = QComboBox()
        for key, label in favourites.KINDS:
            self.kind.addItem(f"For {label}", key)
        self.kind.setCurrentIndex(max(0, self.kind.findData(entry["category"] if entry else category)))
        self.kind.currentIndexChanged.connect(lambda _i: self._start_over())
        top.addWidget(self.name, 1)
        top.addWidget(self.kind)
        layout.addLayout(top)

        self.steps: list[_Step] = []
        self.box = QVBoxLayout()
        self.box.setSpacing(8)
        layout.addLayout(self.box)
        self.add = QPushButton("Add a step")
        self.add.clicked.connect(lambda: self.add_step())
        layout.addWidget(self.add, alignment=Qt.AlignLeft)
        self.summary = QLabel()
        self.summary.setObjectName("example")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.error = QLabel()
        self.error.setObjectName("error")
        self.error.setWordWrap(True)
        layout.addWidget(self.error)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.save_button = buttons.button(QDialogButtonBox.Save)
        self.save_button.setObjectName("primary")
        self.save_button.setDefault(True)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        if entry:
            for step in entry["steps"]:
                self.add_step(step["action"], step["params"])
        else:
            self._start_over()
        self.name.setFocus()

    @property
    def category(self) -> str:
        return self.kind.currentData()

    def _start_over(self) -> None:
        """A different kind of file has different actions: begin again with a useful example."""
        old, self.steps = self.steps, []       # all at once: they don't fit the new kind of file
        for step in old:
            self._discard(step)
        for action in STARTERS[self.category]:
            self.add_step(action)

    def add_step(self, action: str | None = None, params: dict | None = None) -> None:
        if len(self.steps) >= favourites.MAX_STEPS:
            return
        step = _Step(self.category, action or favourites.STEPS[self.category][0], params or {}, self)
        self.steps.append(step)
        self.box.addWidget(step)
        self.refresh()

    def remove_step(self, step: _Step) -> None:
        self.steps.remove(step)
        self._discard(step)
        self.refresh()

    def _discard(self, step: _Step) -> None:
        self.box.removeWidget(step)
        step.hide()
        step.deleteLater()

    def draft(self) -> dict:
        entry = {"name": self.name.text(), "category": self.category, "steps": [s.step() for s in self.steps]}
        if self.entry:
            entry["id"] = self.entry["id"]
        return entry

    def problem(self) -> str:
        actions = [s.choice.currentData() for s in self.steps]
        if not actions:
            return "Add at least one step."
        for step in self.steps[:-1]:
            if step.choice.currentData() in favourites.LAST_ONLY:
                return f"“{step.choice.currentText()}” has to be the last step."
        if not self.name.text().strip():
            return "Give it a name."
        return ""

    def refresh(self) -> None:
        for index, step in enumerate(self.steps):
            step.number.setText(f"{index + 1}.")
        self.add.setEnabled(len(self.steps) < favourites.MAX_STEPS)
        self.error.setText("")
        self.summary.setVisible(bool(self.steps))
        if self.steps:
            name = self.name.text().strip() or "name"
            sample = {"image": "photo", "video": "clip", "audio": "song", "pdf": "report"}[self.category]
            self.summary.setText(f"{favourites.describe(self.draft())}\n"
                                 f"{sample} becomes “{sample}-{name}”. Your original isn't changed.")

    def save(self) -> None:
        problem = self.problem()
        if not problem:
            try:
                self.result_entry = favourites.save(self.draft())
            except ValueError as exc:
                problem = str(exc)
        if problem:
            self.error.setText(problem)
            return
        self.accept()
