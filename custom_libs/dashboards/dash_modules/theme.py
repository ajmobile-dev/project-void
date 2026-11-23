available_traits: list[str] = [
    "verbosity",
    "openness",
    "concientiousness",
    "extraversion",
    "agreeableness",
    "neuroticism",
    "aggression",
]
avaliable_traits: list[str] = available_traits

EMOTION_PRESETS = {
    "neutral": {"temperature": 0.72, "speed": 1.00, "top_p": 0.85},
    "happy": {"temperature": 0.85, "speed": 1.08, "top_p": 0.90},
    "excited": {"temperature": 0.90, "speed": 1.14, "top_p": 0.92},
    "sad": {"temperature": 0.55, "speed": 0.88, "top_p": 0.75},
    "angry": {"temperature": 0.90, "speed": 1.16, "top_p": 0.85},
    "calm": {"temperature": 0.60, "speed": 0.92, "top_p": 0.80},
}

DARK_STYLESHEET = """
QWidget {
    background-color: #000000;
    color: #e5e5e5;
    font-family: "DejaVu Sans Mono", "Liberation Mono", "Noto Sans Mono", monospace;
    font-size: 13px;
}
QFrame.panel {
    background-color: #020202;
    border: 1px solid #202020;
    border-radius: 0px;
}
QLabel.panel-title {
    color: #00e5ff;
    font-size: 11px;
    font-weight: bold;
    letter-spacing: 1px;
    padding: 6px 10px;
}
QPlainTextEdit {
    background-color: transparent;
    color: #e5e5e5;
    border: 1px solid #202020;
    selection-background-color: #333333;
    selection-color: #ffffff;
    padding: 10px;
    font-size: 13px;
}
QSlider::groove:vertical {
    background: #0f0f0f;
    width: 6px;
    border: 1px solid #222222;
}
QSlider::sub-page:vertical {
    background: #0f0f0f;
}
QSlider::add-page:vertical {
    background: #00e5ff;
}
QSlider::handle:vertical {
    background: #111111;
    border: 1px solid #00e5ff;
    height: 14px;
    margin: 0 -8px;
}
QSlider::handle:vertical:hover {
    background: #00e5ff;
    border: 1px solid #ffffff;
}
QComboBox {
    background-color: #0a0a0a;
    color: #e5e5e5;
    border: 1px solid #252525;
    padding: 4px 8px;
    font-size: 11px;
}
QComboBox QAbstractItemView {
    background-color: #080808;
    color: #e5e5e5;
    selection-background-color: #252525;
    border: 1px solid #252525;
}
QPushButton {
    background-color: #0d0d0d;
    color: #e5e5e5;
    border: 1px solid #252525;
    padding: 4px 10px;
    font-size: 11px;
}
QPushButton:hover {
    background-color: #1a1a1a;
    border-color: #404040;
}
QScrollBar:vertical, QScrollBar:horizontal {
    background: #050505;
    border: 1px solid #1a1a1a;
}
QScrollBar:vertical {
    width: 10px;
}
QScrollBar:horizontal {
    height: 8px;
}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background: #252525;
}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {
    background: #404040;
}
"""
