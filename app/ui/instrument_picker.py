"""The button that picks an instrument: a menu of types (Piano, Brass, Guitar…), each opening the
instruments of that type and their versions, such as Clean and Muted."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QMenu, QPushButton

# (type, ((name shown, instrument), ...))
FAMILIES = (
    ("Piano", (("Clean piano", "Piano: Clean"), ("Honky-tonk piano", "Piano: Honky-tonk"),
               ("Clean electric piano", "Electric piano: Clean"))),
    ("Brass", (("Clean trumpet", "Trumpet: Clean"), ("Muted trumpet", "Trumpet: Muted"),
               ("Clean trombone", "Trombone: Clean"), ("Clean French horn", "French horn: Clean"),
               ("Clean tuba", "Tuba: Clean"), ("Clean brass section", "Brass section: Clean"))),
    ("Saxophone", (("Clean alto sax", "Alto sax: Clean"), ("Clean tenor sax", "Tenor sax: Clean"),
                   ("Clean baritone sax", "Baritone sax: Clean"))),
    ("Woodwind", (("Clean flute", "Flute: Clean"), ("Clean clarinet", "Clarinet: Clean"), ("Clean oboe", "Oboe: Clean"))),
    ("Strings", (("Clean violin", "Violin: Clean"), ("Clean cello", "Cello: Clean"),
                 ("Clean string section", "String section: Clean"))),
    ("Guitar", (("Clean guitar", "Guitar: Clean"), ("Distorted guitar", "Guitar: Distorted"),
                ("Power chords", "Guitar: Power chords"))),
    ("Bass", (("Clean bass guitar", "Guitar: Plucked bass"), ("Clean double bass", "Double bass: Clean"))),
)
DRUM_KITS = (("Clean drums", "Drums: Acoustic-ish"), ("808 drums", "Drums: 808"), ("Electro drums", "Drums: Electro"))


class InstrumentPicker(QPushButton):
    """Works like a drop-down list, but sorted into types. A type without a name goes straight
    into the menu."""

    activated = Signal(str)      # the name shown, when the person picks one

    def __init__(self, groups):
        super().__init__(objectName="picker")
        self._sounds = {name: sound for _family, names in groups for name, sound in names}
        menu = QMenu(self)
        self.families = {}
        for family, names in groups:
            inside = menu.addMenu(family) if family else menu
            self.families[family] = inside
            for name, _sound in names:
                inside.addAction(name, lambda name=name: self._pick(name))
        self.setMenu(menu)
        self.setText(next(iter(self._sounds)))
        widest = max(self._sounds, key=self.fontMetrics().horizontalAdvance)
        self.setMinimumWidth(self.fontMetrics().horizontalAdvance(widest) + 44)

    def _pick(self, name):
        self.setText(name)
        self.activated.emit(name)

    def currentText(self):
        return self.text()

    def setCurrentText(self, name):
        if name in self._sounds:
            self.setText(name)

    @property
    def sound(self):
        """The instrument behind the name shown."""
        return self._sounds[self.text()]

    def show_sound(self, sound):
        self.setText(next(name for name, its in self._sounds.items() if its == sound))
