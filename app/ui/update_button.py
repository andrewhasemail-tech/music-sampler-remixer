"""The button that gets a newer version of the app and installs it."""

import logging
import os

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox, QPushButton

from app import updater
from app.ui.workers import Task


class UpdateButton(QPushButton):
    def __init__(self, window):
        super().__init__("Update")
        self._window = window
        self.setToolTip("Look for a newer version of the app, and install it if you say yes")
        self.clicked.connect(self.look)
        if os.environ.pop(updater.UPDATED, None):
            QTimer.singleShot(500, lambda: window._toast.say("The app is up to date with the new version"))

    def _show(self, text, more="", icon=QMessageBox.Icon.Information):
        box = QMessageBox(icon, "Update", text, QMessageBox.StandardButton.Ok, self._window)
        box.setInformativeText(more)
        box.exec()

    def look(self):
        self.setEnabled(False)
        self.setText("Checking…")

        def ask():
            # Not being able to update is an answer to show, not a crash.
            try:
                return updater.check(), None
            except updater.UpdateError as error:
                return None, str(error)

        def done(result):
            task.wait()  # it has answered, but may not have ended, and would count as unfinished work
            self._rest()
            update, problem = result
            if problem:
                self._show("The app can't be updated right now.", problem)
            elif update is None:
                self._show("You have the newest version.")
            else:
                self._offer(update)

        def failed(message):
            self._rest()
            self._show("The app can't be updated right now.", message, QMessageBox.Icon.Warning)

        task = Task(self._window, ask)
        task.succeeded.connect(done)
        task.failed.connect(failed)
        task.start()

    def _rest(self):
        self.setEnabled(True)
        self.setText("Update")

    def working_on(self):
        """What would be cut off by closing the app now, or None."""
        window = self._window
        if window.separating:
            return "splitting a song"
        if not window.idle:
            return "opening or exporting"
        if window.assistant.conversation.busy or window.assistant.talk.working:
            return "answering in the Assistant panel"
        if window.synth.player.recording or window.synth.hum.busy:
            return "recording"
        others = [task for task in window.findChildren(Task) if task.isRunning()]
        return "finishing some work" if others else None

    def _offer(self, update):
        news = "\n".join(f"•  {line}" for line in update.news[:8])
        if len(update.news) > 8:
            news += f"\n•  and {len(update.news) - 8} more changes"
        more = [news] if news else []
        more.append("The app will close, install it and open again. Your mix, projects, settings and "
                    "downloaded models are kept.")
        if self._window.stems:
            more.append("Changes in the Stem Lab that you haven't sent to the Mixer or exported will be lost.")
        if update.packages:
            more.append("This version needs new packages, so it can take a few minutes.")
        box = QMessageBox(QMessageBox.Icon.Question, "Update", "There is a newer version.", parent=self._window)
        box.setInformativeText("\n\n".join(more))
        install = box.addButton("Update and restart", QMessageBox.ButtonRole.AcceptRole)
        later = box.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(install)
        box.setEscapeButton(later)
        box.exec()
        if box.clickedButton() is install:
            self.install(update)

    def install(self, update):
        work = self.working_on()
        if work:
            self._show(f"The app is still {work}.", "Press Update again when it's done.")
            return
        logging.info("updating to %s", update.commit)
        updater.start_installer(update.commit)
        self._window.close()
