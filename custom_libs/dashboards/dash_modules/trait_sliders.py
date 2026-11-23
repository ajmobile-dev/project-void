import json
import os
import sys
from PyQt6.QtCore import Qt, pyqtSignal as Signal
from PyQt6.QtWidgets import (
    QFrame,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QSlider,
    QScrollArea,
    QWidget,
    QSizePolicy,
)
from .theme import available_traits


class TraitSlidersModule(QFrame):
    traitChanged = Signal(str, int)
    traitsUpdated = Signal(dict)
    systemEventGenerated = Signal(str, dict)

    def __init__(
        self,
        json_path: str | dict | None = None,
        chat_history: list | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setProperty("class", "panel")
        self.setFixedHeight(468)

        self.json_path: str | None = (
            os.path.abspath(json_path) if isinstance(json_path, str) else None
        )
        self.chat_history: list | None = chat_history
        self.available_traits: list[str] = list(available_traits)
        self.json_data: dict | None = (
            json_path if isinstance(json_path, dict) else None
        )
        self.personality_data: dict[str, int] = {}
        self.traits_modified: bool = False

        self.slider_labels: dict[str, QLabel] = {}
        self.slider_widgets: dict[str, QSlider] = {}

        p_layout = QVBoxLayout(self)
        p_layout.setContentsMargins(12, 10, 12, 12)

        self.p_title = QLabel(
            "CORE PERSONA TRAIT EQUALIZATION MATRIX // MASTER CONSOLE"
        )
        self.p_title.setProperty("class", "panel-title")
        p_layout.addWidget(self.p_title)

        sliders_scroll = QScrollArea()
        sliders_scroll.setWidgetResizable(True)
        sliders_scroll.setStyleSheet("border: none; background: transparent;")
        sliders_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        sliders_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )

        self.sliders_container = QWidget()
        self.sliders_layout = QHBoxLayout(self.sliders_container)
        self.sliders_layout.setContentsMargins(20, 10, 20, 10)
        self.sliders_layout.setSpacing(24)
        self.sliders_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        sliders_scroll.setWidget(self.sliders_container)
        p_layout.addWidget(sliders_scroll, 1)

        self.load_data()
        self._build_trait_sliders()

    def load_data(self):
        if self.json_path and os.path.exists(self.json_path):
            try:
                with open(self.json_path, "r", encoding="utf-8") as f:
                    self.json_data = json.loads(f.read())
            except Exception as e:
                print(f"[TraitSlidersModule] Failed loading {self.json_path}: {e}", file=sys.stderr)

        if isinstance(self.json_data, dict):
            raw_traits = (
                self.json_data.get("personality", {})
                .get("adopt", {})
                .get("traits", None)
            )
            if raw_traits is None:
                # Fallback if flat dictionary was provided
                raw_traits = {
                    k: v for k, v in self.json_data.items()
                    if isinstance(v, (int, float))
                }

            self.personality_data = {}
            for trait in self.available_traits:
                raw_val = raw_traits.get(trait, 50)
                try:
                    self.personality_data[trait] = int(float(raw_val))
                except (ValueError, TypeError):
                    self.personality_data[trait] = 50

            for trait, raw_val in raw_traits.items():
                if trait not in self.personality_data:
                    if trait not in self.available_traits:
                        self.available_traits.append(trait)
                    try:
                        self.personality_data[trait] = int(float(raw_val))
                    except (ValueError, TypeError):
                        self.personality_data[trait] = 50
        else:
            self.personality_data = {
                trait: 50 for trait in self.available_traits
            }
            if self.json_path:
                self.save_data()

    def save_data(self):
        if self.json_data is None:
            self.json_data = {"personality": {"adopt": {}}}
        if "personality" not in self.json_data or not isinstance(self.json_data["personality"], dict):
            self.json_data["personality"] = {"adopt": {}}
        if "adopt" not in self.json_data["personality"] or not isinstance(self.json_data["personality"]["adopt"], dict):
            self.json_data["personality"]["adopt"] = {}

        self.json_data["personality"]["adopt"]["traits"] = self.personality_data
        if self.json_path:
            try:
                with open(self.json_path, "w", encoding="utf-8") as f:
                    json.dump(self.json_data, f, indent=4)
            except IOError as e:
                print(f"Failed to update file: {e}", file=sys.stderr)

    def add_trait(self, trait_name: str, default_val: int = 50):
        clean_trait = trait_name.strip().lower()
        if clean_trait and clean_trait not in self.personality_data:
            if clean_trait not in self.available_traits:
                self.available_traits.append(clean_trait)
            self.personality_data[clean_trait] = max(
                0, min(100, int(default_val))
            )
            self.save_data()
            self._build_trait_sliders()

    def _build_trait_sliders(self):
        while self.sliders_layout.count():
            item = self.sliders_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                while item.layout().count():
                    sub_item = item.layout().takeAt(0)
                    if sub_item.widget():
                        sub_item.widget().deleteLater()

        self.slider_labels.clear()
        self.slider_widgets.clear()

        for trait, val in self.personality_data.items():
            col = QVBoxLayout()
            col.setAlignment(Qt.AlignmentFlag.AlignCenter)
            col.setSpacing(10)

            tag = QLabel(trait.upper()[:4])
            tag.setStyleSheet(
                "color: #00e5ff; font-size: 11px; font-weight: bold;"
                " letter-spacing: 1px;"
            )
            tag.setToolTip(f"Persona Trait: {trait.upper()}")
            col.addWidget(tag, alignment=Qt.AlignmentFlag.AlignCenter)

            slider = QSlider(Qt.Orientation.Vertical)
            slider.setRange(0, 100)
            slider.setValue(val)
            slider.setSizePolicy(
                QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding
            )
            slider.setMinimumHeight(280)
            slider.valueChanged.connect(
                lambda v, t=trait: self._on_slider_changed(t, v)
            )
            slider.sliderReleased.connect(self._on_slider_released)
            col.addWidget(slider, alignment=Qt.AlignmentFlag.AlignCenter)

            val_lbl = QLabel(f"{val}%")
            val_lbl.setStyleSheet(
                "color: #ffffff; font-size: 11px; font-weight: bold;"
            )
            self.slider_labels[trait] = val_lbl
            self.slider_widgets[trait] = slider
            col.addWidget(val_lbl, alignment=Qt.AlignmentFlag.AlignCenter)

            self.sliders_layout.addLayout(col)

    def _on_slider_changed(self, trait: str, val: int):
        self.personality_data[trait] = val
        if trait in self.slider_labels:
            self.slider_labels[trait].setText(f"{val}%")
        self.save_data()
        self.traits_modified = True
        self.traitChanged.emit(trait, val)

    def _on_slider_released(self):
        notice = (
            "SYSTEM NOTICE: Your personality trait sliders were just adjusted to: "
            f"{json.dumps(self.personality_data)}. Reflect this shift naturally."
        )
        if isinstance(self.chat_history, list):
            self.chat_history.append({
                "role": "developer",
                "content": notice,
            })
        self.traitsUpdated.emit(dict(self.personality_data))
        self.systemEventGenerated.emit(notice, dict(self.personality_data))

    def consume_system_notice_payload(self) -> dict | None:
        """Returns the exact developer payload from v4_delores_ui.py if sliders were modified."""
        if self.traits_modified:
            self.traits_modified = False
            return {
                "role": "developer",
                "content": (
                    "SYSTEM NOTICE: Your personality trait sliders were just adjusted to: "
                    f"{json.dumps(self.personality_data)}. Reflect this shift naturally."
                ),
            }
        return None
