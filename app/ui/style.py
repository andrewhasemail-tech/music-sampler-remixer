"""Colours and the dark theme."""

class _Colors(dict):
    """A colour for each part. Parts split from the drums share warm shades; any other new
    part gets a light grey."""

    def __missing__(self, name):
        return "#fbbf77" if name in DRUM_PARTS else "#c8ced8"


DRUM_PARTS = ("kick", "snare", "toms", "hh", "ride", "crash")

STEM_COLORS = _Colors({
    "original": "#9aa4b2",
    "kick": "#f59e5b",
    "snare": "#fb923c",
    "hh": "#fcd34d",
    "drums": "#f59e5b",
    "bass": "#a78bfa",
    "vocals": "#4fd1b5",
    "guitar": "#f472b6",
    "piano": "#facc15",
    "other": "#60a5fa",
})

STYLESHEET = """
* { font-family: "Segoe UI"; font-size: 13px; color: #e6e8ec; }
QMainWindow, QDialog, QMessageBox { background: #14161b; }
QToolTip { background: #262a33; color: #e6e8ec; border: 1px solid #3a404c; }

#card { background: #1c1f26; border-radius: 10px; }
#card[selected="true"] { background: #232833; }
#title { font-size: 18px; font-weight: 600; }
#heading { font-size: 14px; font-weight: 600; }
#subheading { font-weight: 600; color: #c8ced8; padding-top: 4px; }
QPushButton#option { padding: 0 6px; }
QPushButton#option:checked { background: #3b82f6; }
QPushButton#record { color: #f87171; font-weight: 600; }
#hint { color: #8b93a1; }
#time { font-size: 15px; font-weight: 600; }
#toast { background: #2f855a; color: #ffffff; border-radius: 8px; padding: 10px 18px;
    font-size: 14px; font-weight: 600; }
#trackHeader { background: #1c1f26; border-bottom: 1px solid #262b35; }
#trackHeader[selected="true"] { background: #2a303c; }
QLineEdit#trackName { background: transparent; border: 1px solid transparent; font-weight: 600;
    padding: 2px 4px; }
QLineEdit#trackName:hover { border: 1px solid #333945; }
QLineEdit#trackName:focus { background: #14161b; border: 1px solid #60a5fa; }
QMenu { background: #262a33; border: 1px solid #3a404c; padding: 4px; }
QMenu::item { padding: 6px 18px; border-radius: 4px; }
QMenu::item:selected { background: #3b82f6; }

QPushButton { background: #2a2f3a; border: none; border-radius: 6px; padding: 7px 14px; }
QPushButton:hover { background: #363d4a; }
QPushButton:pressed { background: #20242d; }
QPushButton:disabled { color: #5c6472; background: #1f232b; }
QPushButton:focus { border: 1px solid #60a5fa; }
QPushButton#primary { background: #3b82f6; font-weight: 600; }
QPushButton#primary:hover { background: #5b98f8; }
QPushButton#primary:disabled { background: #1f232b; color: #5c6472; }
QPushButton#mute, QPushButton#solo { padding: 0; font-weight: 600; }
QPushButton#send { padding: 0 8px; background: #26543f; font-weight: 600; font-size: 12px; }
QPushButton#send:hover { background: #2f855a; }
QPushButton#send:disabled { background: #1f232b; }
QPushButton#tool { padding: 5px 10px; }
QPushButton#loop { padding: 5px 12px; }
QPushButton#loop:checked { background: #e0b03c; color: #14161b; }
QPushButton#delete { padding: 0; background: transparent; color: #8b93a1; }
QPushButton#delete:hover { background: #dc5a5a; color: #ffffff; }
QPushButton#tab { background: transparent; color: #8b93a1; font-size: 15px; font-weight: 600;
    padding: 7px 20px; }
QPushButton#tab:hover { color: #e6e8ec; }
QPushButton#tab:checked { background: #2a2f3a; color: #ffffff; }
QPushButton#mute:checked { background: #dc5a5a; }
QPushButton#solo:checked { background: #e0b03c; color: #14161b; }

QPushButton#chip { background: #262a33; border: 1px solid #333945; border-radius: 14px;
    text-align: left; padding: 6px 12px; }
QPushButton#chip:hover { background: #323846; }
#fromUser { background: #2b4a7a; border-radius: 8px; padding: 7px 10px; }
#fromAssistant { background: #262a33; border-radius: 8px; padding: 7px 10px; }
#error { color: #f0a0a0; }

QSlider::groove:horizontal { height: 4px; background: #333945; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #60a5fa; border-radius: 2px; }
QSlider::handle:horizontal { width: 14px; margin: -5px 0; border-radius: 7px; background: #e6e8ec; }
QSlider::sub-page:horizontal:disabled { background: #333945; }
QSlider::handle:horizontal:disabled { background: #4a5160; }

QProgressBar { background: #2a2f3a; border: none; border-radius: 4px; height: 8px; }
QProgressBar::chunk { background: #3b82f6; border-radius: 4px; }

QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox {
    background: #262a33; border: 1px solid #333945; border-radius: 6px; padding: 5px 8px; }
QLineEdit:disabled, QDoubleSpinBox:disabled, QSpinBox:disabled { color: #5c6472; }
QComboBox QAbstractItemView { background: #262a33; selection-background-color: #3b82f6; }
QCheckBox::indicator { width: 14px; height: 14px; border-radius: 4px; border: 1px solid #4a5160;
    background: #262a33; }
QCheckBox::indicator:checked { width: 10px; height: 10px; background: #3b82f6; border: 3px solid #262a33; }
QRadioButton::indicator { width: 14px; height: 14px; border-radius: 8px; border: 1px solid #6b7486;
    background: #262a33; }
QRadioButton::indicator:checked { width: 8px; height: 8px; background: #ffffff; border: 4px solid #3b82f6; }
QScrollArea, #plain { background: transparent; border: none; }
QScrollBar:vertical { background: transparent; width: 8px; }
QScrollBar::handle:vertical { background: #3a404c; border-radius: 4px; min-height: 30px; }
QScrollBar:horizontal { background: transparent; height: 10px; }
QScrollBar::handle:horizontal { background: #3a404c; border-radius: 5px; min-width: 30px; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {
    background: none; height: 0; width: 0; }
"""
